# -*- coding: utf-8 -*-
"""竞品功能移植包（v2.9.10）：把同类桌宠项目里值得抄的能力，按本项目架构重写。

只借鉴功能思路，不复制任何代码（对方多为 Rust/Tauri/Electron/C#，无法直接复用）。
设计红线与 doro_plus 一致：纯标准库、不依赖 PyQt5、不读 api_key、只读不越界、
状态全部落 DOROPET_CONFIG_DIR、不执行远程地址、不模拟键鼠、不静默执行命令。

覆盖 8 项：
  1 agent_watch       AI 编码代理状态监视（对标 clawd-on-desk / CoPet / SlimePulse）
  2 secret_scrub      12 类密钥脱敏（对标 SlimePulse / Blip）
  3 command_guard     危险命令护栏（对标 SlimePulse，扩展已有剪贴板检测）
  4 ip_leak_guard     IP 防漏 / 代理 / 虚拟网卡体检（对标 NetPet）
  5 privacy_guard     密码输入闭眼 + 屏幕共享隐身（对标 KuroCat / SlimePulse）
  6 activity_diary    活动标题采样 + 夜间复盘（对标 Blip，克制版：不存图不 OCR）
  7 pet_care          喂食 / 心情 / 状态 / 皮肤（对标 KuroCat / DesktopPetByAi）
  8 status_json       --status --json / MCP 桥接就绪（对标 NetPet CLI）
"""
import glob
import hashlib
import ipaddress
import json
import os
import re
import time

import config_manager as cm
import doro_plus as dp

try:
    import psutil
except Exception:
    psutil = None
try:
    import winreg
except Exception:
    winreg = None
try:
    import ctypes
    from ctypes import wintypes
except Exception:
    ctypes = None

ACTIVITY_FILE = 'rivals_activity.json'
CARE_FILE = 'rivals_care.json'
RIVAL_STATE = 'rivals_state.json'
MAX_ACTIVITY = 500


# ---------------------------------------------------------------- 通用小工具
def _capped(seq, n=MAX_ACTIVITY):
    return list(seq)[-n:]


def _human_ago(ts):
    d = max(0, time.time() - float(ts or 0))
    if d < 60:
        return '刚刚'
    if d < 3600:
        return '%d 分钟前' % int(d / 60)
    if d < 86400:
        return '%d 小时前' % int(d / 3600)
    return '%d 天前' % int(d / 86400)


# ---------------------------------------------------------------- 1 AI 代理状态监视
AGENT_DIRS = (
    ('Claude Code', '~/.claude/projects'),
    ('Codex', '~/.codex/sessions'),
    ('Cursor', '~/.cursor'),
    ('Gemini CLI', '~/.gemini'),
    ('OpenCode', '~/.local/share/opencode'),
    ('WorkBuddy', '~/.workbuddy'),
    ('Copilot CLI', '~/.copilot'),
    ('Pi', '~/.pi/agent/sessions'),
)
AGENT_STATE_RANK = {'waiting_permission': 5, 'error': 4, 'tool_use': 3,
                    'thinking': 2, 'done': 1, 'idle': 0}
AGENT_STATE_TEXT = {
    'waiting_permission': '代理在等你点确认',
    'error': '代理报错了',
    'tool_use': '代理正在调工具',
    'thinking': '代理正在思考',
    'done': '代理刚干完活',
    'idle': '暂无代理活动',
}


def _agent_files(root, limit=120):
    """只读地找最近改动的会话日志，不递归太深、不读大文件。"""
    out = []
    try:
        for pat in ('*.jsonl', '*.json', '**/*.jsonl', '**/*.json'):
            for p in glob.glob(os.path.join(root, pat), recursive=True):
                try:
                    st = os.stat(p)
                except Exception:
                    continue
                if st.st_size > 8 * 1024 * 1024:
                    continue
                out.append((st.st_mtime, p, st.st_size))
            if len(out) >= limit:
                break
    except Exception:
        pass
    out.sort(reverse=True)
    return out[:limit]


def _agent_state_of(text):
    """从日志尾部文本猜状态，纯字符串规则，不解析私有格式。"""
    t = text[-60000:].lower()
    if re.search(r'permission|approval|awaiting.?confirm|需要确认|等待批准', t):
        return 'waiting_permission'
    if re.search(r'"is_error"\s*:\s*true|"type"\s*:\s*"error"|traceback|exception', t):
        return 'error'
    if re.search(r'tool_use|"name"\s*:\s*"(bash|edit|read|write)|function_call', t):
        return 'tool_use'
    if re.search(r'thinking|"type"\s*:\s*"assistant"|"role"\s*:\s*"assistant"', t):
        return 'thinking'
    if re.search(r'completed|finished|done|"stop_reason"\s*:\s*"end_turn"', t):
        return 'done'
    return 'idle'


def agent_watch(limit=120):
    """扫描本地 AI 编码代理会话目录 → 桌宠该显示什么状态。

    只读文件、不联网、不改代理配置。返回 {'found','state','state_text','agents',
    'sessions','last_active','last_ago','summary','alerts'}
    """
    agents, all_state, last_mtime, sessions = [], 'idle', 0, 0
    for name, d in AGENT_DIRS:
        root = os.path.expanduser(d)
        if not os.path.isdir(root):
            continue
        files = _agent_files(root, limit)
        if not files:
            continue
        mtime, path, size = files[0]
        text = ''
        try:
            with open(path, 'r', encoding='utf-8', errors='ignore') as fp:
                if size > 256 * 1024:
                    fp.seek(max(0, size - 128 * 1024))
                text = fp.read()
        except Exception:
            pass
        st = _agent_state_of(text)
        if AGENT_STATE_RANK[st] > AGENT_STATE_RANK[all_state]:
            all_state = st
        last_mtime = max(last_mtime, mtime)
        sessions += len(files)
        agents.append({'name': name, 'root': root, 'files': len(files),
                       'state': st, 'state_text': AGENT_STATE_TEXT[st],
                       'last_ago': _human_ago(mtime)})
    if last_mtime and time.time() - last_mtime > 3600:
        # 一小时没动静就别拿旧状态刷存在感
        all_state = 'idle'
    alerts = []
    if all_state == 'waiting_permission':
        alerts.append('有 AI 代理卡在等你确认，别让它干等着')
    elif all_state == 'error':
        alerts.append('有 AI 代理报错了，回去看一眼')
    return {
        'found': bool(agents), 'state': all_state,
        'state_text': AGENT_STATE_TEXT[all_state],
        'agents': agents, 'sessions': sessions,
        'last_active': time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(last_mtime)) if last_mtime else '',
        'last_ago': _human_ago(last_mtime) if last_mtime else '从未',
        'alerts': alerts,
        'summary': ('发现 %d 个代理、%d 个会话文件：%s（%s）' %
                    (len(agents), sessions, AGENT_STATE_TEXT[all_state],
                     _human_ago(last_mtime) if last_mtime else '无')) if agents
                   else '本机没找到 AI 编码代理的会话目录（不联网、只读本地）',
    }


# ---------------------------------------------------------------- 2 密钥脱敏
SCRUB_RULES = (
    ('私钥块', r'-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]{0,4000}?-----END [A-Z ]*PRIVATE KEY-----'),
    ('JWT', r'\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b'),
    ('OpenAI/常见 API Key', r'\b(?:sk|gsk|AIza|xox[baprs]|ghp|gho|github_pat)[-_][A-Za-z0-9_\-]{16,}\b'),
    ('AWS Access Key', r'\b(?:AKIA|ASIA)[A-Z0-9]{16}\b'),
    ('长十六进制凭证', r'\b[0-9a-fA-F]{40,}\b'),
    ('长 Base64 凭证', r'\b[A-Za-z0-9+/]{48,}={0,2}\b'),
    ('带凭证的 URL', r'\bhttps?://[^\s/:@]+:[^\s/@]+@[^\s]+'),
    ('URL 查询串', r'(?<=[?&])(?:token|key|secret|password|passwd|auth|sig|signature)=[^\s&]{4,}'),
    ('邮箱', r'\b[\w.+-]+@[\w-]+\.[\w.-]{2,}\b'),
    ('手机号', r'(?<!\d)1[3-9]\d{9}(?!\d)'),
    ('身份证号', r'(?<!\d)\d{17}[\dXx](?!\d)'),
    ('银行卡号', r'(?<!\d)\d{16,19}(?!\d)'),
)
SCRUB_LABEL = '[已脱敏:%s]'


def secret_scrub(text):
    """把文本里 12 类密钥/隐私替换成占位符，返回 {'text','hits','counts','clean'}。"""
    s = str(text or '')[:200000]
    counts = {}
    for label, pat in SCRUB_RULES:
        s, n = re.subn(pat, SCRUB_LABEL % label, s, flags=re.I)
        if n:
            counts[label] = counts.get(label, 0) + n
    return {'text': s, 'hits': sum(counts.values()), 'counts': counts,
            'clean': not counts}


# ---------------------------------------------------------------- 3 危险命令护栏
GUARD_RULES = (
    ('high', r'rm\s+-[rRfF]{1,3}\s+[/~\\]|(?:rmdir|del)\s+/[sSqQ]\s+[/~]',
     '递归强删根目录/家目录，删完不可逆'),
    ('high', r'git\s+push\s+(?:--force|-f)\b|git\s+reset\s+--hard',
     '强推或硬重置会覆盖别人/自己的提交'),
    ('high', r'\b(?:DROP|TRUNCATE)\s+(?:TABLE|DATABASE)\b|\bDELETE\s+FROM\b(?!\s+WHERE)',
     '没有 WHERE 的删库/删表语句'),
    ('high', r'\bmkfs\b|\bdd\s+if=|\bFormat-Volume\b|\bformat\s+[cC]:',
     '直接写磁盘/格式化，数据全没'),
    ('high', r'(?:certutil|bitsadmin|mshta|rundll32|regsvr32)[^\n]{0,160}(?:-urlcache|/transfer|https?://|javascript:|scrobj\.dll)',
     '系统白程序被拿来下载或执行远程载荷'),
    ('high', r':\(\)\s*\{\s*:\|:&\s*\}\s*;:|chmod\s+(-R\s+)?777\s+/',
     'Fork 炸弹 / 全盘放开权限'),
    ('medium', r'(?:curl|wget|iwr|Invoke-WebRequest)[^\n]{0,160}\|\s*(?:sh|bash|powershell|cmd|iex)',
     '下载后直接管道执行，看不到内容就跑起来了'),
    ('medium', r'-nop(?:rofile)?\s|-w(?:indowstyle)?\s+hidden|\bExecutionPolicy\s+Bypass\b',
     '隐藏窗口 / 绕过执行策略'),
)


def command_guard(text):
    """命令护栏：给「要执行的命令」或「剪贴板内容」打风险分。"""
    t = str(text or '')[:200000]
    hits = []
    for level, pat, why in GUARD_RULES:
        m = re.search(pat, t, re.I)
        if m:
            hits.append({'level': level, 'why': why, 'sample': m.group(0)[:120]})
    if not hits:
        return {'hit': False, 'level': 'ok', 'matches': [], 'warning': ''}
    level = 'high' if any(h['level'] == 'high' for h in hits) else 'medium'
    return {'hit': True, 'level': level, 'matches': hits,
            'warning': ('⛔ 高危命令，别执行：' if level == 'high' else '⚠ 命令有风险：') +
                       '；'.join(h['why'] for h in hits[:3]),
            'fingerprint': hashlib.sha256(t.encode('utf-8', 'ignore')).hexdigest()[:16]}


# ---------------------------------------------------------------- 4 IP 防漏 / 代理体检
def _proxy_settings():
    if winreg is None:
        return {'enabled': False, 'server': '', 'error': '非 Windows 或无 winreg'}
    try:
        k = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                           r'Software\Microsoft\Windows\CurrentVersion\Internet Settings')
        en, _ = winreg.QueryValueEx(k, 'ProxyEnable')
        sv, _ = winreg.QueryValueEx(k, 'ProxyServer')
        return {'enabled': bool(en), 'server': str(sv or ''), 'error': ''}
    except Exception as e:
        return {'enabled': False, 'server': '', 'error': str(e)[:120]}


def _adapters():
    out = []
    if psutil is None:
        return out
    try:
        for name, addrs in psutil.net_if_addrs().items():
            ips = [a.address for a in addrs if getattr(a, 'family', None) is not None
                   and str(getattr(a, 'family', '')) in ('AddressFamily.AF_INET', '2')]
            out.append({'name': name, 'ips': ips})
    except Exception:
        pass
    return out


VPN_HINT = re.compile(r'tun|tap|wireguard|openvpn|wintun|zerotier|veth|vpn|虚拟|加速器', re.I)


def _ip_kind(ip):
    try:
        a = ipaddress.ip_address(ip)
    except Exception:
        return '无效'
    if a.is_loopback:
        return '回环'
    if a.is_link_local:
        return '链路本地'
    if a.is_private:
        return '内网'
    if a.is_reserved or a.is_multicast:
        return '保留'
    return '公网'


def ip_leak_guard(geo_fence=None, probe=False, timeout=3):
    """只读体检：系统代理、TUN/虚拟网卡、本机 IP 分类、可选出口 IP 探测。

    probe 默认 False —— 不联网、不向外部发任何请求。geo_fence 仅用于展示预期国家。
    """
    proxy = _proxy_settings()
    adapters = _adapters()
    vpn = [a for a in adapters if VPN_HINT.search(a['name'])]
    local_ips = []
    for a in adapters:
        for ip in a['ips']:
            local_ips.append({'adapter': a['name'], 'ip': ip, 'kind': _ip_kind(ip)})
    risks = []
    if vpn and not proxy['enabled']:
        risks.append('检测到虚拟网卡但系统代理未开：分流/代理可能没生效，注意 IP 泄漏')
    if proxy['enabled'] and proxy['server']:
        risks.append('系统代理已开（%s）：敏感流量会经过该代理' % proxy['server'][:80])
    public = [x for x in local_ips if x['kind'] == '公网']
    if public and not vpn:
        risks.append('本机直接持有公网地址，没有虚拟网卡保护')
    public_ip = ''
    if probe:
        try:
            import urllib.request
            req = urllib.request.Request('https://api.ipify.org?format=json',
                                        headers={'User-Agent': 'DoroPet/1.0'})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                public_ip = str(json.loads(r.read(4096).decode('utf-8', 'ignore')).get('ip', ''))
        except Exception:
            public_ip = ''
    return {
        'proxy': proxy, 'adapters': adapters, 'vpn_adapters': vpn,
        'local_ips': local_ips, 'public_ip': public_ip,
        'geo_fence': geo_fence or ['CN'], 'probed': bool(probe),
        'risks': risks, 'level': 'danger' if any('泄漏' in r for r in risks) else
                                ('notice' if risks else 'ok'),
        'summary': ('代理%s；%d 张网卡（%d 张虚拟）；%d 个本机地址%s' %
                    ('开 ' + proxy['server'][:40] if proxy['enabled'] else '关',
                     len(adapters), len(vpn), len(local_ips),
                     '；出口 ' + public_ip if public_ip else '（未联网探测）')),
    }


# ---------------------------------------------------------------- 5 隐私守护（闭眼 / 隐身）
SHARE_PROCS = re.compile(r'^(?:zoom|obs\d*|ms-teams|teams|wemeet|tencentmeeting|'
                         r'dingtalk|skype|discord|screenrecorder|sharex)[^/\\]*\.exe$', re.I)
SENSITIVE_TITLE = re.compile(r'密码|口令|登录|登陆|解锁|凭据|凭证|pin|password|'
                             r'credential|sign.?in|unlock|verify.?identity', re.I)
ES_PASSWORD = 0x20


def _foreground():
    if ctypes is None or not hasattr(ctypes, 'windll'):
        return {}
    try:
        u = ctypes.windll.user32
        h = u.GetForegroundWindow()
        if not h:
            return {}
        title = ctypes.create_unicode_buffer(512)
        cls = ctypes.create_unicode_buffer(256)
        u.GetWindowTextW(h, title, 512)
        u.GetClassNameW(h, cls, 256)
        return {'hwnd': int(h), 'title': title.value, 'class': cls.value}
    except Exception:
        return {}


def _has_password_edit(hwnd):
    """枚举子窗口找带 ES_PASSWORD 样式的编辑框：只看样式，不读内容。"""
    if ctypes is None or not hwnd:
        return False
    try:
        u = ctypes.windll.user32
        found = [False]
        CB = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def cb(h, _):
            try:
                style = u.GetWindowLongW(h, -16)   # GWL_STYLE
                if style & ES_PASSWORD:
                    found[0] = True
                    return False
            except Exception:
                pass
            return True
        u.EnumChildWindows(wintypes.HWND(hwnd), CB(cb), 0)
        return found[0]
    except Exception:
        return False


def privacy_guard():
    """前台是不是密码框 / 是不是正在屏幕共享 → 桌宠该不该闭眼隐身。"""
    fg = _foreground()
    pwd = bool(fg and (_has_password_edit(fg['hwnd']) or SENSITIVE_TITLE.search(fg['title'] or '')))
    sharers = []
    if psutil is not None:
        try:
            for p in psutil.process_iter(['name']):
                n = (p.info.get('name') or '')
                if SHARE_PROCS.search(n):
                    sharers.append(n)
        except Exception:
            pass
    sharers = sorted(set(sharers))[:8]
    reasons = []
    if pwd:
        reasons.append('前台是密码输入窗口，Doro 该闭眼了（只判窗口样式，不读内容）')
    if sharers:
        reasons.append('正在运行屏幕共享/录制软件：%s，建议隐身' % '、'.join(sharers))
    return {'sensitive': pwd, 'sharing': bool(sharers), 'sharers': sharers,
            'hide': pwd or bool(sharers), 'foreground': fg.get('title', '')[:120],
            'reasons': reasons,
            'summary': '；'.join(reasons) if reasons else '当前无需隐身'}


# ---------------------------------------------------------------- 6 活动采样 + 夜间复盘
def activity_tick(note=''):
    """记录一次前台窗口标题（先脱敏），不截图、不 OCR、不存原始文本。"""
    fg = _foreground()
    raw = (fg.get('title') or '').strip()
    if not raw:
        return {'ok': False, 'reason': '读不到前台窗口标题'}
    clean = secret_scrub(raw)
    row = {'ts': time.time(), 'time': dp._ts(), 'app': clean['text'][:160],
           'scrubbed': clean['hits'], 'note': note}
    _prev = dp._load(ACTIVITY_FILE, [])
    data = _capped((_prev if isinstance(_prev, list) else []) + [row])
    dp._save(ACTIVITY_FILE, data)
    return {'ok': True, 'row': row, 'total': len(data)}


def daily_recap(now=None, llm=None):
    """一天的活动汇总：top 应用、活跃时段、被脱敏次数。可传模型回调润色成两句。"""
    t = now or time.time()
    start = t - 86400
    rows = [r for r in dp._load(ACTIVITY_FILE, []) if isinstance(r, dict)
            and float(r.get('ts', 0)) >= start]
    apps, hours, scrub = {}, {}, 0
    for r in rows:
        a = r.get('app', '')
        apps[a] = apps.get(a, 0) + 1
        h = time.strftime('%H', time.localtime(float(r.get('ts', 0))))
        hours[h] = hours.get(h, 0) + 1
        scrub += int(r.get('scrubbed', 0) or 0)
    top = sorted(apps.items(), key=lambda x: -x[1])[:5]
    peak = sorted(hours.items(), key=lambda x: -x[1])[:3]
    text = ('最近 24 小时采样 %d 次，最常用：%s；活跃时段：%s；自动脱敏 %d 处。' %
            (len(rows), '、'.join('%s(%d)' % x for x in top) or '无',
             '、'.join('%s点' % h for h, _ in peak) or '无', scrub))
    if llm:
        try:
            out = llm('把下面这句本地活动汇总说成两句人话，不要编造事实：' + text)
            if out:
                text = str(out).strip()
        except Exception:
            pass
    return {'samples': len(rows), 'top_apps': top, 'peak_hours': peak,
            'scrubbed': scrub, 'text': text}


# ---------------------------------------------------------------- 7 桌宠养成 / 皮肤
CARE_DEFAULT = {'hunger': 70, 'mood': 70, 'energy': 70, 'last': 0,
                'skin': 'default', 'fed': 0}


def care_state(now=None):
    """状态随时间自然衰减（每小时 -2），纯配置，不影响桌宠本体行为。"""
    t = now or time.time()
    s = dp._load(CARE_FILE, CARE_DEFAULT)
    if not isinstance(s, dict):
        s = dict(CARE_DEFAULT)
    last = float(s.get('last') or 0)
    if last:
        decay = max(0, min(60, int((t - last) / 3600 * 2)))
        for k in ('hunger', 'mood', 'energy'):
            s[k] = max(0, min(100, int(s.get(k, 70)) - decay))
    s['last'] = t
    dp._save(CARE_FILE, s)
    s['status_text'] = ('饿扁了' if s['hunger'] < 25 else
                        '心情低落' if s['mood'] < 25 else
                        '困了' if s['energy'] < 25 else '状态不错')
    return s


def care_feed(what='零食'):
    s = care_state()
    s['hunger'] = min(100, s['hunger'] + 20)
    s['mood'] = min(100, s['mood'] + 8)
    s['fed'] = int(s.get('fed', 0)) + 1
    dp._save(CARE_FILE, s)
    s['status_text'] = '吃饱了，心情 %d' % s['mood']
    s['what'] = what
    return s


def care_rest():
    s = care_state()
    s['energy'] = min(100, s['energy'] + 25)
    dp._save(CARE_FILE, s)
    return s


def care_skins():
    """列出可用的形象素材（表情图 + Live2D/语音模型目录），只读不改动。"""
    root = os.path.dirname(os.path.abspath(__file__))
    out = []
    try:
        base = os.path.join(root, 'assets')
        for n in sorted(os.listdir(base)):
            if n.lower().startswith('doro_') and n.lower().endswith(('.png', '.gif')):
                out.append({'name': n, 'kind': '表情', 'path': os.path.join(base, n)})
        mdir = os.path.join(root, 'models')
        for n in sorted(os.listdir(mdir)):
            p = os.path.join(mdir, n)
            if os.path.isdir(p):
                out.append({'name': n, 'kind': '模型', 'path': p})
    except Exception:
        pass
    return out


def care_set_skin(name):
    s = care_state()
    s['skin'] = str(name or 'default')[:80]
    dp._save(CARE_FILE, s)
    return s


# ---------------------------------------------------------------- 8 状态 JSON（CLI / MCP）
def status_json():
    """给 `--status --json` 与 MCP 桥接用的一页式快照，不联网。"""
    try:
        import update_client as upd
        ver = upd.CURRENT_VERSION
    except Exception:
        ver = ''
    try:
        st = dp.stats_snapshot()
    except Exception:
        st = {}
    ag, ipg, pv = agent_watch(), ip_leak_guard(), privacy_guard()
    return {
        'app': 'DoroPet', 'version': ver, 'time': dp._ts(),
        'port': 18777,
        'stats': {k: st.get(k) for k in ('blocked', 'cleaned_files', 'cleanups',
                                         'vault_files', 'memories', 'schedules')},
        'agent': {'state': ag['state'], 'state_text': ag['state_text'],
                  'found': ag['found'], 'sessions': ag['sessions']},
        'network': {'proxy': ipg['proxy']['enabled'], 'vpn_adapters': len(ipg['vpn_adapters']),
                    'level': ipg['level'], 'summary': ipg['summary']},
        'privacy': {'hide': pv['hide'], 'sensitive': pv['sensitive'],
                    'sharing': pv['sharing']},
        'care': care_state(),
        'recap': daily_recap()['text'],
    }


def rival_tick():
    """慢定时器一次轮询：返回需要弹出的提醒列表（同内容只记一次，由调用方去重）。"""
    out = []
    st = dp._load(RIVAL_STATE, {})
    for key, fn, field in (
        ('agent', lambda: agent_watch()['alerts'], None),
        ('network', lambda: ip_leak_guard()['risks'], None),
        ('privacy', lambda: privacy_guard()['reasons'], None),
    ):
        try:
            msgs = [str(x) for x in (fn() or []) if x]
        except Exception:
            msgs = []
        for m in msgs:
            fp = key + ':' + hashlib.sha256(m.encode('utf-8', 'ignore')).hexdigest()[:12]
            if st.get(fp):
                continue
            st[fp] = time.time()
            out.append({'key': key, 'text': m,
                        'level': 'warning' if key == 'privacy' else 'info'})
    # 活动采样（10 分钟一次，由调用方控制频率）
    try:
        activity_tick('rival_tick')
    except Exception:
        pass
    if len(st) > 300:
        st = dict(sorted(st.items(), key=lambda x: -float(x[1]))[:200])
    dp._save(RIVAL_STATE, st)
    return out
