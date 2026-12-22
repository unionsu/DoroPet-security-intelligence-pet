# -*- coding: utf-8 -*-
"""主机安全监控（sys_guard）：进程 / CPU / 网络流量异常检测与告警。

老师中期反馈：「把桌宠本身开发得更完善、功能更丰富，让桌宠具备与安全相关的
能力，例如监控进程、CPU 占用率或流量异常并报警」。本模块实现桌宠本机的
系统级安全监控，与浏览器插件的 Web 注入防护是两条独立数据源。

设计要点
- 纯逻辑：不 import PyQt5，可在命令行直接跑单元测试。
- 只采集系统指标与进程元数据，不读取文件内容、不抓包、不上传任何数据。
- 基线 + 阈值 + 持续次数三重判定，避免开机瞬间、编译、下载等正常峰值刷屏。
- 可疑进程特征偏向安全语义（临时目录执行、编码命令、下载器、系统进程仿冒），
  而不是「CPU 高就是病毒」这种粗糙结论；每条告警都给出依据与处置建议。
- 冷却去重：同一 (规则, 对象) 在冷却期内只报一次。
- psutil 缺失时优雅降级：available() 返回 False，桌宠照常运行，只是不监控。
- 不做任何自动处置（不结束进程、不阻断网络），只报警，处置权留给用户。
"""
import os
import re
import time

class _LazyPsutil:
    """按需导入 psutil：只有真的开始监控时才 import（启动省约 0.3 秒）。"""

    def __init__(self):
        self._mod = None
        self._tried = False

    def _load(self):
        if not self._tried:
            self._tried = True
            try:
                import psutil as _p
                self._mod = _p
            except Exception:          # 便携版未带 psutil 时不能拖垮桌宠
                self._mod = None
        return self._mod

    def __getattr__(self, item):
        m = self._load()
        if m is None:
            raise ImportError('psutil 不可用')
        return getattr(m, item)


psutil = _LazyPsutil()


# ---------------------------------------------------------------- 规则与文案
KINDS = ('suspect_proc', 'proc_cpu', 'cpu_high', 'net_spike', 'new_proc')

KIND_META = {
    'suspect_proc': ('发现可疑进程', 80, 'high'),
    'proc_cpu':     ('单进程 CPU 占用异常', 55, 'medium'),
    'cpu_high':     ('整机 CPU 持续过高', 50, 'medium'),
    'net_spike':    ('网络流量突增', 55, 'medium'),
    'new_proc':     ('新进程启动', 20, 'low'),
}

# 系统关键目录：正常系统进程不该从这些位置启动
_SYS_DIRS = ('system32', 'syswow64', 'winsxs', '\\windows\\', 'program files')
# 编码执行 / 下载器 / 无文件落地常见手法
_CMD_FLAGS = (
    '-encodedcommand', '-enc ', 'frombase64string', 'invoke-expression',
    'iex(', 'downloadstring', 'downloadfile', 'certutil', 'bitsadmin',
    'mshta ', 'regsvr32 /s', 'rundll32 javascript', 'wscript.shell',
    'powershell -w hidden', 'powershell -windowstyle hidden',
)
# 常见的系统进程仿冒（数字/字母替换），命中且路径不在系统目录才算可疑
_FAKE_SYS = re.compile(
    r'^(svch0st|svchostt|expl0rer|explorer\.exe\.|lsasss|csrsss|taskmgrr|'
    r'winlog0n|services32|conhostt)\.exe$', re.I)
# 明显是下载器 / 脚本宿主的进程名（配合命令行特征一起判）
_LOADER_NAMES = ('certutil.exe', 'bitsadmin.exe', 'mshta.exe', 'wscript.exe',
                 'cscript.exe', 'regsvr32.exe', 'rundll32.exe')

_TEMP_MARK = ('\\temp\\', '\\appdata\\local\\temp\\', '\\$recycle.bin\\',
              '\\users\\public\\', '\\programdata\\')

# 最近告警（内存环形列表，不落盘）。设置中心的「主机监控」页从这里读取展示，
# 避免设置页依赖桌宠实例；重启程序自动清空。
RECENT_ALERTS = []


def note_alert(a):
    RECENT_ALERTS.append({
        'time': a.get('time', ''), 'rule': a.get('rule', ''),
        'title': a.get('title', ''), 'subject': a.get('subject', ''),
        'level': a.get('level', ''), 'score': a.get('score', 0),
    })
    if len(RECENT_ALERTS) > 50:
        del RECENT_ALERTS[:-50]


# ---------------------------------------------------------------- 误报静默
# 「他自己解释了是误报还搁那报」的根因：之前只有冷却时间，冷却一过同样条件
# 又被当成新异常报一遍。现在用户/对话可以说一句「这是误报」，按规则+对象
# 静默；配置里只存规则名与进程名，不存任何文件内容或用户数据。
def normalize_target(kind, target):
    """同一对象在不同告警里带/不带 PID，统一成一个键。"""
    s = str(target or '').strip()
    if kind in ('proc_cpu', 'suspect_proc', 'new_proc'):
        s = re.sub(r'\s*\(?\s*pid\s*\d+\s*\)?\s*$', '', s, flags=re.I)
    if kind in ('cpu_high', 'net_spike'):
        return '整机' if kind == 'cpu_high' else '网络'
    return s.lower() or '未知对象'


def _entry_key(e):
    return (str(e.get('kind', '')), normalize_target(e.get('kind', ''), e.get('target', '')))


def alert_target(last_alert, text=''):
    """从「这是误报」+ 最近一条告警，推断该静默哪个 (规则, 对象)。"""
    t = str(text or '').lower()
    a = last_alert or {}
    kind = ''
    if re.search(r'cpu|整机', t):
        kind = 'cpu_high'
    elif re.search(r'流量|网络|上传|下载', t):
        kind = 'net_spike'
    elif re.search(r'进程|程序', t):
        kind = a.get('rule') if a.get('rule') in ('proc_cpu', 'suspect_proc', 'new_proc') \
            else 'proc_cpu'
    kind = kind or a.get('rule') or 'cpu_high'
    if kind not in KIND_META:
        kind = 'cpu_high'
    target = a.get('subject') or ''
    if kind == 'proc_cpu':
        m = re.search(r'([\w.-]+\.exe)', t, re.I)
        if m:
            target = m.group(1)
    label = KIND_META[kind][0]
    return kind, normalize_target(kind, target), label


def suppress(cfg, kind, target, reason='你标记这是误报', duration_sec=0):
    """加入/更新一条静默；duration_sec=0 表示长期，直到用户恢复。"""
    cfg = cfg if cfg is not None else {}
    kind = kind if kind in KIND_META else 'cpu_high'
    key = (kind, normalize_target(kind, target))
    now = time.time()
    rows = cfg.get('sys_suppressions')
    if not isinstance(rows, list):
        rows = []
    rows = [e for e in rows if isinstance(e, dict) and _entry_key(e) != key]
    until = now + duration_sec if duration_sec and duration_sec > 0 else 0
    entry = {
        'kind': kind, 'target': key[1], 'label': KIND_META[kind][0],
        'reason': str(reason)[:60], 'ts': now, 'until': until,
    }
    rows.append(entry)
    cfg['sys_suppressions'] = rows[-50:]
    return entry


def is_suppressed(cfg, kind, target, now=None):
    now = time.time() if now is None else float(now)
    key = (kind, normalize_target(kind, target))
    for e in (cfg or {}).get('sys_suppressions') or []:
        if not isinstance(e, dict) or _entry_key(e) != key:
            continue
        until = float(e.get('until') or 0)
        if not until or now < until:
            return True
    return False


def unsuppress(cfg, kind=None, target=None):
    """不传参数 = 清空全部；传规则/对象 = 只清这一条。返回清除条数。"""
    cfg = cfg if cfg is not None else {}
    rows = cfg.get('sys_suppressions') or []
    if kind is None:
        n = len(rows)
        cfg['sys_suppressions'] = []
        return n
    key = (kind, normalize_target(kind, target)) if target is not None else None
    keep = []
    n = 0
    for e in rows:
        if (key is not None and isinstance(e, dict) and _entry_key(e) == key) or \
           (key is None and isinstance(e, dict) and e.get('kind') == kind):
            n += 1
        else:
            keep.append(e)
    cfg['sys_suppressions'] = keep
    return n


def suppression_rows(cfg):
    """给对话 / 设置页展示的简化清单。"""
    out = []
    now = time.time()
    for e in (cfg or {}).get('sys_suppressions') or []:
        if not isinstance(e, dict):
            continue
        until = float(e.get('until') or 0)
        if until and now >= until:
            continue
        out.append({
            'kind': e.get('kind', ''), 'target': e.get('target', ''),
            'label': e.get('label') or KIND_META.get(e.get('kind'), ('未知告警',))[0],
            'reason': e.get('reason', ''),
            'until': '长期有效' if not until else '至 ' + time.strftime(
                '%H:%M', time.localtime(until)),
        })
    return out


def available():
    """psutil 是否可用（打包缺依赖时返回 False，桌宠不崩）"""
    p = psutil
    if p is None:                      # 测试会把模块全局直接置 None 来模拟缺依赖
        return False
    load = getattr(p, '_load', None)   # 懒加载代理：真要用时才 import
    if load is not None:
        return load() is not None
    return True


def _name_key(name):
    return (name or '').lower()


# Windows 的 PID 0/4 是内核伪进程：psutil 算出的 cpu_percent 会按核心数累加，
# 「System Idle Process 1442.9%」就是这种伪值，既不是真实进程也不该报警。
_PSEUDO_NAMES = {'system idle process', 'system', 'registry'}


def _is_pseudo_proc(p):
    try:
        pid = int(p.get('pid', -1))
    except (TypeError, ValueError):
        pid = -1
    return (0 <= pid < 5) or _name_key(p.get('name')) in _PSEUDO_NAMES


def _is_allowlisted(name, allow):
    n = _name_key(name)
    return any(n == _name_key(a) for a in (allow or []))


def default_rules(cfg=None):
    """从配置读阈值，全部给保守默认值，避免缺键或类型错误。"""
    cfg = cfg or {}
    def _num(k, d, lo, hi, cast=float):
        try:
            v = cast(cfg.get(k, d))
        except (TypeError, ValueError):
            v = d
        return max(lo, min(hi, v))
    return {
        'interval':      _num('sys_interval_sec', 5, 2, 60, int),
        'cpu_pct':       _num('sys_cpu_pct', 90, 30, 100),
        'cpu_hold':      _num('sys_cpu_hold', 3, 1, 10, int),
        'proc_cpu_pct':  _num('sys_proc_cpu_pct', 70, 20, 100),
        'net_kbps':      _num('sys_net_kbps', 5120, 128, 102400),
        'cooldown':      _num('sys_cooldown_sec', 120, 10, 3600, int),
        'watch_cpu':     bool(cfg.get('sys_watch_cpu', True)),
        'watch_proc':    bool(cfg.get('sys_watch_proc', True)),
        'watch_net':     bool(cfg.get('sys_watch_net', True)),
        'alert_new':     bool(cfg.get('sys_alert_new_proc', False)),
        'allow':         list(cfg.get('sys_allowlist') or []),
    }


# ---------------------------------------------------------------- 采集
class Guard:
    """持有跨次采样的状态（基线、进程句柄、冷却表、CPU 连续计数）。

    桌宠主线程每 interval 秒调一次 poll()，返回本轮需要弹出的告警列表。
    """

    def __init__(self, cfg=None):
        self.cfg = cfg or {}
        self.rules = default_rules(self.cfg)
        self.warmup = 0                 # 前 2 次采样只建基线，不报警
        self.prev_net = None
        self.prev_ts = 0.0
        self.prev_pids = set()
        self.handles = {}               # pid -> psutil.Process（复用才能算 CPU）
        self.cpu_streak = 0
        self.last_alert = {}            # (kind, target) -> ts
        self.history = []               # 最近告警（内存里，不落盘）
        self.last_error = ''
        self.last_snap = None          # 最近一次快照，供「主动搭话」复用（避免重复遍历进程表）

    def reload(self, cfg):
        self.cfg = cfg or {}
        self.rules = default_rules(self.cfg)

    def collect(self):
        """采集一次系统快照；不抛异常，失败返回 {'ok': False, 'error': ...}"""
        if not available():
            return {'ok': False, 'error': 'psutil 未安装，主机监控不可用'}
        try:
            cpu = float(psutil.cpu_percent(interval=None))
            mem = float(getattr(psutil.virtual_memory(), 'percent', 0) or 0)
            net = psutil.net_io_counters()
            procs = {}
            live_handles = {}
            for p in psutil.process_iter(['pid', 'name', 'exe', 'cmdline',
                                          'create_time', 'username']):
                try:
                    info = p.info
                    pid = int(info['pid'])
                    h = self.handles.get(pid) or p
                    live_handles[pid] = h
                    try:
                        pc = float(h.cpu_percent(interval=None)) if pid in self.handles else 0.0
                    except Exception:
                        pc = 0.0
                    procs[pid] = {
                        'pid': pid,
                        'name': info.get('name') or '',
                        'exe': info.get('exe') or '',
                        'cmdline': ' '.join(info.get('cmdline') or [])[:600],
                        'create_time': info.get('create_time') or 0,
                        'username': info.get('username') or '',
                        'cpu': pc,
                    }
                except (psutil.NoSuchProcess, psutil.AccessDenied, OSError,
                        TypeError, ValueError):
                    continue
            self.handles = live_handles
            self.last_snap = {
                'ok': True,
                'ts': time.time(),
                'cpu': cpu,
                'mem': mem,
                'sent': int(getattr(net, 'bytes_sent', 0) or 0),
                'recv': int(getattr(net, 'bytes_recv', 0) or 0),
                'procs': procs,
            }
            return self.last_snap
        except Exception as e:
            self.last_error = str(e)
            return {'ok': False, 'error': str(e)}

    # ------------------------------------------------------------ 判定
    def _suspect_reasons(self, p):
        """返回 (命中原因列表, 权重)。空列表 = 不可疑。"""
        reasons = []
        name = _name_key(p.get('name'))
        exe = _name_key(p.get('exe'))
        cmd = _name_key(p.get('cmdline'))
        in_sys = any(d in exe for d in _SYS_DIRS) if exe else False

        if exe and not in_sys and any(m in exe for m in _TEMP_MARK):
            reasons.append(('从临时 / 公共目录启动：' + (p.get('exe') or '')[-70:], 35))
        for flag in _CMD_FLAGS:
            if flag in cmd:
                reasons.append((f'命令行含可疑手法「{flag.strip()}」', 30))
                break
        if name in _LOADER_NAMES and cmd:
            reasons.append((f'系统工具 {p.get("name")} 被调用', 15))
        if _FAKE_SYS.match(name or '') and not in_sys:
            reasons.append((f'进程名仿冒系统进程：{p.get("name")}', 40))
        return reasons

    def _cooldown_ok(self, kind, target, now):
        key = (kind, target)
        last = self.last_alert.get(key, 0)
        if now - last < self.rules['cooldown']:
            return False
        self.last_alert[key] = now
        return True

    def _mk(self, kind, target, detail_lines, ts, advice):
        title, score, level = KIND_META[kind]
        findings = [{'detail': t, 'weight': w} for t, w in detail_lines]
        return {
            'kind': 'sys',
            'rule': kind,
            'title': title,
            'subject': target,
            'score': score,
            'level': level,
            'findings': findings,
            'time': time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(ts)),
            'advice': advice,
        }

    def evaluate(self, snap):
        """把一次快照转成告警列表；纯逻辑，可在测试里直接喂假数据。"""
        if not snap.get('ok'):
            return []
        r = self.rules
        now = snap['ts']
        out = []
        current_pids = set(snap['procs'].keys())

        # 预热：前两次只建立进程基线 / 网络基线 / 进程 CPU 基准。
        # 基线必须是「当前这一刻」的进程集合，不能累积历史 pid，
        # 否则之后所有新进程都会被算成老进程，永远不再报警。
        if self.warmup < 2:
            self.warmup += 1
            self.prev_pids = current_pids
            self.prev_net = (snap['sent'], snap['recv'])
            self.prev_ts = now
            return []
        dt = max(0.5, now - self.prev_ts) if self.prev_ts else 1.0
        self.prev_ts = now

        # ---- 1) 整机 CPU 持续过高
        if r['watch_cpu']:
            if snap['cpu'] >= r['cpu_pct']:
                self.cpu_streak += 1
            else:
                self.cpu_streak = 0
            if (self.cpu_streak >= r['cpu_hold']
                    and not is_suppressed(self.cfg, 'cpu_high', '整机', now)
                    and self._cooldown_ok('cpu_high', '整机', now)):
                out.append(self._mk(
                    'cpu_high', '整机 CPU',
                    [(f'当前 {snap["cpu"]:.1f}%，连续 {self.cpu_streak} 次采样 ≥ {r["cpu_pct"]:.0f}%', 50),
                     ('常见原因：编译、解压、游戏、后台更新；也可能是异常进程持续占满', 0)],
                    now, '可在任务管理器按 CPU 排序确认占用来源；若来源不明，用托盘「立即体检」复查。'))
        else:
            self.cpu_streak = 0

        # ---- 2) 单进程 CPU 异常（只取最高者，避免一次弹一堆）
        if r['watch_proc']:
            cand = [p for p in snap['procs'].values()
                    if p['cpu'] >= r['proc_cpu_pct']
                    and not _is_pseudo_proc(p)
                    and not _is_allowlisted(p['name'], r['allow'])]
            if cand:
                top = max(cand, key=lambda x: x['cpu'])
                target = f'{top["name"]} (PID {top["pid"]})'
                if (not is_suppressed(self.cfg, 'proc_cpu', top['name'], now)
                        and self._cooldown_ok('proc_cpu', _name_key(top['name']), now)):
                    out.append(self._mk(
                        'proc_cpu', target,
                        [(f'单进程 CPU {top["cpu"]:.1f}%（阈值 {r["proc_cpu_pct"]:.0f}%）', 55),
                         (f'路径：{(top["exe"] or "无法读取")[-70:]}', 0)],
                        now, '确认是否为你主动运行的程序；不认识的进程先别结束，可用「立即体检」看详情。'))

        # ---- 3) 网络流量突增（上行 + 下行分别判，取较大者）
        if r['watch_net'] and self.prev_net:
            ds = max(0, snap['sent'] - self.prev_net[0]) / dt / 1024.0
            dr = max(0, snap['recv'] - self.prev_net[1]) / dt / 1024.0
            self.prev_net = (snap['sent'], snap['recv'])
            rate = max(ds, dr)
            if (rate >= r['net_kbps']
                    and not is_suppressed(self.cfg, 'net_spike', '网络', now)
                    and self._cooldown_ok('net_spike', '网络', now)):
                direction = '上传' if ds >= dr else '下载'
                out.append(self._mk(
                    'net_spike', f'网络{direction}流量',
                    [(f'{direction}速率 {rate:.0f} KB/s（阈值 {r["net_kbps"]:.0f} KB/s）', 55),
                     (f'上行 {ds:.0f} KB/s · 下行 {dr:.0f} KB/s · 采样间隔 {dt:.1f}s', 0)],
                    now, '云盘同步、系统更新、视频会议都会造成流量突增；若持续时间异常长，检查是否有未知进程在外传数据。'))
        elif r['watch_net']:
            self.prev_net = (snap['sent'], snap['recv'])

        # ---- 4) 新进程 / 可疑进程
        new_pids = current_pids - self.prev_pids
        for pid in sorted(new_pids):
            p = snap['procs'][pid]
            if _is_pseudo_proc(p) or _is_allowlisted(p['name'], r['allow']):
                continue
            reasons = self._suspect_reasons(p) if r['watch_proc'] else []
            target = f'{p["name"]} (PID {pid})'
            if (reasons and not is_suppressed(self.cfg, 'suspect_proc', p['name'], now)
                    and self._cooldown_ok('suspect_proc', _name_key(p['name']), now)):
                out.append(self._mk(
                    'suspect_proc', target, reasons, now,
                    '这类特征常见于脚本落地 / 下载器执行。先核实是不是你自己运行的安装或运维脚本，'
                    '不认识的进程建议断网后进一步排查，Doro 不会自动结束它。'))
            elif (r['alert_new'] and not reasons
                  and not is_suppressed(self.cfg, 'new_proc', p['name'], now)
                  and self._cooldown_ok('new_proc', _name_key(p['name']), now)):
                out.append(self._mk(
                    'new_proc', target,
                    [(f'新启动进程：{(p["exe"] or p["name"])[-70:]}', 20)],
                    now, '若不是你主动打开的，可在设置里把它加入白名单或关闭「新进程提醒」。'))

        self.prev_pids = set(snap['procs'].keys())
        return out

    # ------------------------------------------------------------ 对外入口
    def poll(self):
        """采集 + 判定 + 记入历史；返回本轮告警列表（已按级别排序）。"""
        out = self.evaluate(self.collect())
        for a in out:
            note_alert(a)
            self.history.append({
                'time': a['time'], 'rule': a['rule'], 'title': a['title'],
                'subject': a['subject'], 'level': a['level'], 'score': a['score'],
            })
        if len(self.history) > 50:
            self.history = self.history[-50:]
        out.sort(key=lambda a: -a['score'])
        return out

    def status(self):
        """给设置页「立即体检」用：返回当前快照摘要，不产生告警。"""
        s = self.collect()
        if not s.get('ok'):
            return {'ok': False, 'error': s.get('error', '采集失败')}
        r = self.rules
        top = sorted((p for p in s['procs'].values() if not _is_pseudo_proc(p)),
                     key=lambda p: -p['cpu'])[:5]
        return {
            'ok': True,
            'time': time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(s['ts'])),
            'cpu': round(s['cpu'], 1),
            'cpu_limit': r['cpu_pct'],
            'proc_count': len(s['procs']),
            'top': [(p['name'], round(p['cpu'], 1), p['pid']) for p in top],
            'sent_mb': round(s['sent'] / 1048576.0, 1),
            'recv_mb': round(s['recv'] / 1048576.0, 1),
            'watch': [k for k in ('watch_cpu', 'watch_proc', 'watch_net') if r[k]],
        }

    def demo_alert(self):
        """演示用：构造一条与真实告警同结构的样例，供课堂现场演示。"""
        now = time.time()
        return self._mk(
            'suspect_proc', 'demo_update.exe (PID 99999)',
            [('从临时目录启动：C:\\Users\\Public\\demo_update.exe', 35),
             ('命令行含可疑手法「-EncodedCommand」', 30),
             ('这是演示数据，不会真的结束任何进程', 0)],
            now, '演示告警：核实进程来源即可，Doro 只报警、不做自动处置。')


def format_brief(a):
    """托盘气泡 / 语音播报用的一句话"""
    return f"{a['title']}：{a['subject']}（风险 {a['score']}）"


# ---------------------------------------------------------------- 主动搭话
# 参考 live2dpet 的「硬件阈值触发主动对话」：桌宠不只是被动等指令，
# 系统指标持续吃紧时由 Doro 主动开口。这里是纯判定，不碰 UI、不发声。
def proactive_check(snap, cfg=None, state=None):
    """根据一次快照判断是否该主动搭话；返回 {text, level, cpu, mem} 或 None。

    state 由调用方持有（dict），记录连续次数与上次搭话时间，避免每次都刷屏。
    只有在监控进程本身也在跑、且指标连续多次越线时才说，瞬时峰值不吵。
    """
    cfg = cfg or {}
    state = state if state is not None else {}
    if not cfg.get('proactive_enabled', True):
        return None
    if not snap or not snap.get('ok'):
        state['streak'] = 0
        return None
    try:
        cpu_lim = float(cfg.get('proactive_cpu_pct', 85) or 85)
        mem_lim = float(cfg.get('proactive_mem_pct', 90) or 90)
    except (TypeError, ValueError):
        cpu_lim, mem_lim = 85.0, 90.0
    cpu = float(snap.get('cpu', 0) or 0)
    mem = float(snap.get('mem', 0) or 0)
    now = float(snap.get('ts') or time.time())
    # 用户说过「CPU 是误报」之后，主动搭话也不再拿 CPU 说事；内存照常提醒。
    cpu_off = is_suppressed(cfg, 'cpu_high', '整机', now)
    cpu_hot = cpu >= cpu_lim and not cpu_off
    mem_hot = mem >= mem_lim
    hot = cpu_hot or mem_hot
    streak = int(state.get('streak', 0) or 0) + 1 if hot else 0
    state['streak'] = streak
    if not hot or streak < 2:
        return None
    try:
        cooldown = max(30, int(cfg.get('proactive_cooldown_sec', 600) or 600))
    except (TypeError, ValueError):
        cooldown = 600
    if now - float(state.get('last_ts', 0) or 0) < cooldown:
        return None
    state['last_ts'] = now
    state['streak'] = 0

    if cpu_hot and mem_hot:
        text = (f'主人，电脑有点吃力啦～ CPU {cpu:.0f}%、内存 {mem:.0f}% 都持续偏高，'
                '要不要让我看看是哪个进程在占资源？')
        level = 'warn'
    elif cpu_hot:
        text = (f'主人，CPU 已经连续几次到 {cpu:.0f}% 了 (｡•́︿•̀｡) '
                '想让我查一下占用最高的进程吗？')
        level = 'warn'
    else:
        text = (f'主人，内存用到 {mem:.0f}% 了，可能有点卡。'
                '要不要我列一下占内存的进程？')
        level = 'info'
    return {'text': text, 'level': level, 'cpu': cpu, 'mem': mem}
