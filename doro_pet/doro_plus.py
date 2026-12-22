# -*- coding: utf-8 -*-
"""Doro 增强包（v2.9.9）：一批纯本地、可逆、可回滚的新能力。

设计红线：
- 不依赖 PyQt5，方便脚本化回归；UI 在 doro_plus_ui.py。
- 不读 config 的 api_key、不碰用户 DPAPI Key；需要大模型时由调用方传回调。
- 所有状态落 DOROPET_CONFIG_DIR（跟随 config_manager.APP_DIR），原子写。
- 删除一律走「Doro 暂存区」或回收站，绝不 os.remove 用户文件。
- 远程数据只做展示/版本比较，不执行远程地址。
"""
import ctypes
import hashlib
import json
import os
import re
import shutil
import subprocess
import time
import uuid
from ctypes import wintypes

import config_manager as cm
import file_assistant as fa

GB = 1024 ** 3
MB = 1024 ** 2


# ---------------------------------------------------------------- 状态落盘
def _path(name):
    try:
        os.makedirs(cm.APP_DIR, exist_ok=True)
    except Exception:
        pass
    return os.path.join(cm.APP_DIR, name)


def _load(name, default):
    try:
        with open(_path(name), 'r', encoding='utf-8') as fp:
            return json.load(fp)
    except Exception:
        return json.loads(json.dumps(default)) if not isinstance(default, (str, int, float, bool)) else default


def _save(name, obj):
    p = _path(name)
    tmp = p + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as fp:
        json.dump(obj, fp, ensure_ascii=False, indent=2)
    os.replace(tmp, p)


def _now():
    return time.time()


def _ts():
    return time.strftime('%Y-%m-%d %H:%M:%S')


# ---------------------------------------------------------------- 1 行为信号分档
# Windows 上「最近是否打开过」用三类信号：最近访问的 .lnk 跳转记录、
# 文件是否被别的进程独占打开、以及是否出现在最近改动的项目目录里。
# 单个信号都可能不准（NTFS 可能关闭 atime 更新），所以只用它们做加减分，
# 不做硬性判定；拿不到信号就退回原来的「按体积 + 时间」。
def _lnk_paths(data):
    """从 .lnk 二进制里提路径字符串，零外部进程。

    不用 WScript.Shell COM：本机 COM 被安全策略拦，而且每个 .lnk 起一个
    PowerShell 会让「行为信号」慢到不可用。ANSI 与 UTF-16LE 两种编码都找。
    """
    found = []
    try:
        for m in re.finditer(rb'[A-Za-z]:\\[\x20-\x7e]{2,240}', data):
            found.append(m.group(0).decode('ascii', 'ignore'))
        wide = data.decode('utf-16-le', 'ignore')
        for m in re.finditer(r'[A-Za-z]:\\[\x20-\x7e]{2,240}', wide):
            found.append(m.group(0))
    except Exception:
        pass
    return found


def recent_targets(limit=400):
    """%APPDATA%\\Microsoft\\Windows\\Recent 里 .lnk 指向的目标集合。"""
    root = os.path.join(os.environ.get('APPDATA') or '', 'Microsoft', 'Windows', 'Recent')
    out = set()
    try:
        names = [n for n in os.listdir(root) if n.lower().endswith('.lnk')][:limit]
    except Exception:
        return out
    for n in names:
        try:
            with open(os.path.join(root, n), 'rb') as fp:
                data = fp.read(64 * 1024)
            for t in _lnk_paths(data):
                out.add(os.path.normcase(os.path.abspath(t)))
        except Exception:
            continue
    return out


def is_locked(path):
    """尝试以不共享方式打开；被别的程序占用会返回 INVALID_HANDLE_VALUE。"""
    if os.name != 'nt' or not os.path.isfile(path):
        return False
    try:
        k = ctypes.windll.kernel32
        k.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                 wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD,
                                 wintypes.HANDLE]
        k.CreateFileW.restype = wintypes.HANDLE
        h = k.CreateFileW(os.path.abspath(path), 0, 0, None, 3, 0x80, None)
        if h == wintypes.HANDLE(-1).value or h in (0, -1):
            return True
        k.CloseHandle(h)
        return False
    except Exception:
        return False


def behavior_signals(path, recent=None, now=None):
    """返回一个文件的行为信号，供清理建议加减分。"""
    now = now or _now()
    if recent is None:
        recent = recent_targets()
    key = os.path.normcase(os.path.abspath(path))
    sig = {'recent_lnk': key in recent, 'locked': False,
           'atime_days': None, 'in_project': False, 'tag_important': False}
    try:
        st = os.stat(path)
        sig['atime_days'] = max(0, int((now - st.st_atime) / 86400))
        sig['mtime_days'] = max(0, int((now - st.st_mtime) / 86400))
        sig['size'] = st.st_size
    except Exception:
        sig['mtime_days'] = 0
        sig['size'] = 0
    sig['locked'] = is_locked(path)
    try:
        tags = fa.get_tag(path) or {}
        tags = tags.get('tags') or [] if isinstance(tags, dict) else tags
        sig['tag_important'] = '重要' in tags or '已备份' in tags
    except Exception:
        pass
    # 最近 7 天里被改动过的「项目味」目录（含 .git / .sln / package.json 等）
    parent = os.path.dirname(os.path.abspath(path))
    try:
        marks = ('.git', 'package.json', 'pom.xml', '*.sln', 'Cargo.toml',
                 'requirements.txt', '.workbuddy')
        names = os.listdir(parent)
        sig['in_project'] = any(
            (m.startswith('*') and any(n.endswith(m[1:]) for n in names)) or m in names
            for m in marks)
    except Exception:
        pass
    return sig


def advise_cleanup(scan, now=None):
    """给 scan_cleanup 的清单加一层行为信号，重排成三档。

    返回 {'buckets': [{'level','title','items','total'}], 'total'}
    level: safe=基本可以删 / review=建议留着 / careful=删之前想一想
    """
    now = now or _now()
    recent = recent_targets()
    buckets = [
        {'level': 'safe', 'title': '基本可以删', 'items': [], 'total': 0},
        {'level': 'review', 'title': '建议留着', 'items': [], 'total': 0},
        {'level': 'careful', 'title': '删之前想一想', 'items': [], 'total': 0},
    ]
    by_level = {b['level']: b for b in buckets}
    for cat in (scan or {}).get('categories') or []:
        base = cat.get('level', 'review')
        for it in cat.get('items') or []:
            p = it.get('path', '')
            if not p or not os.path.exists(p):
                continue
            s = behavior_signals(p, recent=recent, now=now)
            score = {'safe': 2, 'review': 0, 'careful': -2}[base] if base in ('safe', 'review', 'careful') else 0
            reasons = []
            if s['locked']:
                score -= 4
                reasons.append('正被别的程序占用')
            if s['tag_important']:
                score -= 6
                reasons.append('被标记成重要/已备份')
            if s['recent_lnk']:
                score -= 3
                reasons.append('最近打开过')
            if s['in_project']:
                score -= 3
                reasons.append('在项目目录里')
            if s['atime_days'] is not None and s['atime_days'] <= 7:
                score -= 2
                reasons.append('最近 7 天内访问过')
            if s['mtime_days'] >= 180:
                score += 2
                reasons.append('半年以上没动过')
            if s['size'] >= 500 * MB:
                score += 1
            level = 'careful' if score <= -3 else ('safe' if score >= 2 else 'review')
            row = dict(it)
            row['signals'] = s
            row['advice'] = level
            row['advice_text'] = {
                'safe': '基本可以删', 'review': '建议留着',
                'careful': '删之前想一想'}[level]
            row['reasons'] = reasons or [cat.get('title', '按体积与修改时间判断')]
            row['from'] = cat.get('title', '')
            by_level[level]['items'].append(row)
            by_level[level]['total'] += row.get('size', 0)
    for b in buckets:
        b['items'].sort(key=lambda x: -x.get('size', 0))
    return {'buckets': buckets, 'total': sum(b['total'] for b in buckets)}


# ---------------------------------------------------------------- 2/3 整理与撤销
CATEGORY_RULES = (
    ('安装包', ('.exe', '.msi', '.msix', '.appx', '.apk', '.dmg', '.pkg')),
    ('压缩包', ('.zip', '.7z', '.rar', '.tar', '.gz', '.bz2', '.xz', '.iso')),
    ('文档', ('.pdf', '.doc', '.docx', '.xls', '.xlsx', '.ppt', '.pptx',
             '.txt', '.md', '.csv', '.rtf', '.odt')),
    ('图片', ('.png', '.jpg', '.jpeg', '.gif', '.bmp', '.webp', '.svg', '.ico', '.heic')),
    ('音视频', ('.mp3', '.wav', '.flac', '.mp4', '.mkv', '.avi', '.mov', '.m4a')),
    ('代码与脚本', ('.py', '.js', '.ts', '.java', '.c', '.cpp', '.h', '.go',
                '.rs', '.json', '.yml', '.yaml', '.sh', '.ps1', '.bat', '.html', '.css')),
)
UNDO_FILE = 'doro_plus_undo.json'
CLEANUP_FILE = 'doro_plus_cleanups.json'
MAX_UNDO = 20


def category_of(name):
    low = name.lower()
    for title, exts in CATEGORY_RULES:
        if low.endswith(exts):
            return title
    return '其他'


def organize_plan(root=None, target_root=None, max_files=2000):
    """只生成计划，不动文件。移动是可逆的，比删除安全。"""
    root = os.path.abspath(root or os.path.join(os.path.expanduser('~'), 'Downloads'))
    target_root = os.path.abspath(target_root or os.path.join(root, 'Doro整理'))
    moves, groups, seen = [], {}, set()
    if not os.path.isdir(root):
        return {'root': root, 'target_root': target_root, 'moves': [], 'groups': [],
                'total': 0, 'error': '下载目录不存在'}
    try:
        names = os.listdir(root)
    except Exception as e:
        return {'root': root, 'target_root': target_root, 'moves': [], 'groups': [],
                'total': 0, 'error': str(e)}
    for n in names[:max_files]:
        src = os.path.join(root, n)
        if not os.path.isfile(src) or n.startswith('.'):
            continue
        cat = category_of(n)
        if cat == '其他':
            continue
        dst_dir = os.path.join(target_root, cat)
        dst = os.path.join(dst_dir, n)
        # 同名不覆盖：加短哈希后缀
        if os.path.exists(dst) or os.path.normcase(dst) in seen:
            stem, ext = os.path.splitext(n)
            dst = os.path.join(dst_dir, '%s_%s%s' % (stem, uuid.uuid4().hex[:6], ext))
        seen.add(os.path.normcase(dst))
        try:
            size = os.path.getsize(src)
        except Exception:
            size = 0
        row = {'src': src, 'dst': dst, 'category': cat, 'size': size}
        moves.append(row)
        g = groups.setdefault(cat, {'category': cat, 'items': [], 'total': 0})
        g['items'].append(row)
        g['total'] += size
    return {'root': root, 'target_root': target_root, 'moves': moves,
            'groups': [groups[k] for k in sorted(groups)], 'total': sum(m['size'] for m in moves),
            'error': ''}


def multi_step_plan(root=None):
    """17 多步任务：扫描 → 分类 → 预览 → 确认 → 执行 → 记撤销点。

    只返回计划，不动任何文件；preview 里逐个给出「文件将去哪儿」。
    """
    plan = organize_plan(root)
    cats = '、'.join('%s %d 个' % (g['category'], len(g['items'])) for g in plan['groups']) or '无可归类文件'
    steps = [
        {'id': 'scan', 'title': '① 扫描下载目录',
         'detail': '只读列出 %s 下的文件，共发现 %d 个可归类文件' %
                   (plan['root'], len(plan['moves']))},
        {'id': 'classify', 'title': '② 按类型分堆', 'detail': cats},
        {'id': 'preview', 'title': '③ 预览每个文件将去哪儿',
         'detail': '共 %d 条移动，合计 %s' % (len(plan['moves']), fa.human_size(plan['total'])),
         'rows': [{'src': m['src'], 'dst': m['dst'], 'category': m['category']}
                  for m in plan['moves'][:200]]},
        {'id': 'confirm', 'title': '④ 等你确认',
         'detail': '在你点确认前，一个文件都不会动'},
        {'id': 'execute', 'title': '⑤ 执行移动',
         'detail': '移到 %s 下，不做删除' % plan['target_root']},
        {'id': 'undo', 'title': '⑥ 记撤销点',
         'detail': '执行后自动记录，随时「撤销上次整理」还原到原位置'},
    ]
    return {'steps': steps, 'plan': plan, 'current': 0,
            'headline': '整理计划：%d 个文件 / %d 类 / %s' %
                        (len(plan['moves']), len(plan['groups']), fa.human_size(plan['total']))}


def _push_undo(entry):
    data = _load(UNDO_FILE, [])
    if not isinstance(data, list):
        data = []
    data.append(entry)
    _save(UNDO_FILE, data[-MAX_UNDO:])


def organize_apply(plan):
    """执行整理，并记一个撤销点。返回 {'ok':[src], 'fail':[(src,why)], 'undo_id'}"""
    ok, fail = [], []
    undo_id = uuid.uuid4().hex
    done = []
    for m in (plan or {}).get('moves') or []:
        src, dst = m.get('src'), m.get('dst')
        if not src or not dst or not os.path.isfile(src):
            fail.append((src, '源文件已不存在'))
            continue
        if os.path.normcase(os.path.dirname(os.path.abspath(src))) == \
           os.path.normcase(os.path.dirname(os.path.abspath(dst))):
            continue
        try:
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.move(src, dst)
            done.append({'src': src, 'dst': dst})
            ok.append(src)
        except Exception as e:
            fail.append((src, str(e)))
    if done:
        _push_undo({'id': undo_id, 'kind': 'organize', 'time': _ts(),
                    'title': '整理下载目录', 'moves': done})
    return {'ok': ok, 'fail': fail, 'undo_id': undo_id, 'moved': len(done)}


def undo_last(kind=None):
    """把最近一次「整理」或「清理」还原回去。"""
    data = _load(UNDO_FILE, [])
    if not isinstance(data, list) or not data:
        return False, '没有可撤销的操作'
    idx = None
    for i in range(len(data) - 1, -1, -1):
        if kind is None or data[i].get('kind') == kind:
            idx = i
            break
    if idx is None:
        return False, '没有这一类的撤销点'
    e = data.pop(idx)
    restored, fail = [], []
    for m in e.get('moves') or []:
        src, dst = m.get('src'), m.get('dst')
        if not dst or not os.path.exists(dst):
            fail.append((dst, '文件已不在 Doro 暂存/整理目录'))
            continue
        try:
            os.makedirs(os.path.dirname(src), exist_ok=True)
            if os.path.exists(src):
                stem, ext = os.path.splitext(src)
                src = '%s_还原_%s%s' % (stem, uuid.uuid4().hex[:6], ext)
            shutil.move(dst, src)
            restored.append(src)
        except Exception as ex:
            fail.append((dst, str(ex)))
    _save(UNDO_FILE, data)
    return True, {'title': e.get('title', ''), 'restored': restored, 'fail': fail,
                  'count': len(restored)}


def cleanup_trash_dir(op_id):
    return os.path.join(cm.APP_DIR, 'cleanup_trash', op_id)


def cleanup_move(paths):
    """清理的可逆版本：先移到 Doro 暂存区，不直接进回收站，撤销 100% 可靠。"""
    op_id = uuid.uuid4().hex
    dest = cleanup_trash_dir(op_id)
    done, fail = [], []
    for p in paths or ():
        good, why = fa.is_deletable(p)
        if not good:
            fail.append((p, why))
            continue
        try:
            os.makedirs(dest, exist_ok=True)
            dst = os.path.join(dest, str(len(done)) + '_' + os.path.basename(p))
            shutil.move(p, dst)
            done.append({'src': os.path.abspath(p), 'dst': dst})
        except Exception as e:
            fail.append((p, str(e)))
    if done:
        _push_undo({'id': op_id, 'kind': 'cleanup', 'time': _ts(),
                    'title': '清理 %d 个文件' % len(done), 'moves': done})
        log = _load(CLEANUP_FILE, [])
        if not isinstance(log, list):
            log = []
        log.append({'id': op_id, 'time': _ts(), 'count': len(done),
                    'bytes': sum(_safe_size(m['dst']) for m in done)})
        _save(CLEANUP_FILE, log[-50:])
    return {'ok': len(done), 'fail': fail, 'undo_id': op_id,
            'bytes': sum(_safe_size(m['dst']) for m in done)}


def _safe_size(p):
    try:
        return os.path.getsize(p)
    except Exception:
        return 0


def cleanup_history():
    d = _load(CLEANUP_FILE, [])
    return d if isinstance(d, list) else []


# ---------------------------------------------------------------- 4/5 批量体检
def batch_summary(infos):
    """多文件/整目录拖入时先给一张汇总表，再点进去看单个。"""
    rows, counts = [], {'clean': 0, 'suspicious': 0, 'danger': 0, 'unknown': 0}
    for i in infos or []:
        v = (i or {}).get('verdict', 'unknown')
        if v not in counts:
            v = 'unknown'
        counts[v] += 1
        highs = [f for f in (i.get('findings') or []) if f.get('level') == 'high']
        rows.append({'name': i.get('name', os.path.basename(i.get('path', '') or '')),
                     'path': i.get('path', ''), 'verdict': v,
                     'verdict_text': i.get('verdict_text', ''),
                     'size': i.get('size', 0), 'size_human': i.get('size_human', ''),
                     'high': len(highs), 'score': len(highs) * 3})
    rows.sort(key=lambda r: (-r['score'], -r['size']))
    return {'total': len(rows), 'counts': counts, 'rows': rows,
            'headline': '共 %d 个：%d 安全 / %d 可疑 / %d 高危' %
                        (len(rows), counts['clean'], counts['suspicious'], counts['danger'])}


def plain_words(info, llm=None):
    """规则负责不漏判，模型负责说人话。没配模型时用本地模板，不读 api_key。"""
    v = (info or {}).get('verdict', 'unknown')
    name = info.get('name', '这个文件')
    findings = [f for f in (info.get('findings') or []) if f.get('level') in ('high', 'medium')]
    hint = findings[0].get('title', '') if findings else '没有明显异常特征'
    fallback = {
        'danger': '这是个%s，%s，来源不明，建议别双击。\n真要用，先放进沙箱或杀毒软件扫一遍。' % (name, hint),
        'suspicious': '%s 有点不对劲：%s。\n先别急着打开，确认是谁发给你的再说。' % (name, hint),
        'clean': '%s 本地规则没查出问题。\n规则只认已知套路，来路不明的文件还是留个心眼。' % name,
        'unknown': '%s 暂时没法判断。\n可以拖去 Defender 全盘扫描，或把结论追问我。' % name,
    }[v if v in ('danger', 'suspicious', 'clean', 'unknown') else 'unknown']
    if not callable(llm):
        return fallback, 'local'
    prompt = ('把下面这份本地文件体检结果用两句中文大白话讲清楚，不要加规则里没有的事实，'
              '不要编造来源，语气像同桌提醒：\n文件：%s\n结论：%s\n发现：%s' %
              (name, info.get('verdict_text', ''), '；'.join(
                  '%s(%s)' % (f.get('title', ''), f.get('detail', '')) for f in findings[:5])))
    try:
        out = llm(prompt)
        if isinstance(out, str) and out.strip():
            return out.strip()[:400], 'llm'
    except Exception:
        pass
    return fallback, 'local'


def answer_about(info, question, llm=None):
    """追问「它是干什么的」「我该删吗」，无模型时用本地问答兜底。"""
    q = str(question or '')
    v = (info or {}).get('verdict', 'unknown')
    if re.search(r'删|清理|回收|留', q):
        return ('高危/可疑文件建议在确认来源后移到回收站，别直接彻底删除；'
                'Doro 的清理是可撤销的，删错了能还原。') if v in ('danger', 'suspicious') else \
               ('本地规则没查出问题，删不删看你还用不用得上；'
                '拿不准就用「清理」而不是「彻底删除」，留个后悔药。')
    if re.search(r'干什么的|是什么|用途|干嘛', q):
        t = (info.get('explain') or [])[:3]
        return ('从类型和结构看：%s。结论：%s' %
                ('；'.join(t) or '信息不足', info.get('verdict_text', '')))
    if callable(llm):
        try:
            out = llm('文件体检结论：%s。用户追问：%s。用两句中文回答，不要编造。' %
                      (info.get('verdict_text', ''), q))
            if isinstance(out, str) and out.strip():
                return out.strip()[:400]
        except Exception:
            pass
    return '先说清楚你想问什么：可以问「它是干什么的」「我该删吗」。'


# ---------------------------------------------------------------- 6 磁盘预警
def disk_status(path=None, threshold_gb=10, cleanable=0):
    p = path or (os.path.splitdrive(os.path.abspath(cm.APP_DIR))[0] + os.sep)
    try:
        import shutil as _sh
        t, u, f = _sh.disk_usage(p)
    except Exception:
        try:
            t, u, f = shutil.disk_usage(p)
        except Exception as e:
            return {'ok': False, 'error': str(e), 'level': 'ok'}
    ratio = f / max(t, 1)
    level = 'danger' if f < threshold_gb * GB / 2 else \
            ('warn' if f < threshold_gb * GB or ratio < 0.1 else 'ok')
    msg = {'danger': '⛔ %s 盘快满了，只剩 %.1f GB' % (p[:2], f / GB),
           'warn': '⚠ %s 盘剩 %.1f GB，现在能清出约 %s' %
                   (p[:2], f / GB, fa.human_size(cleanable)),
           'ok': ''}[level]
    return {'ok': True, 'path': p, 'total': t, 'used': u, 'free': f,
            'free_gb': round(f / GB, 2), 'ratio': round(ratio, 3),
            'level': level, 'message': msg, 'cleanable': cleanable}


# ---------------------------------------------------------------- 7 重要文件保险箱
class _BLOB(ctypes.Structure):
    _fields_ = [('cbData', wintypes.DWORD), ('pbData', ctypes.POINTER(ctypes.c_ubyte))]


def _dpapi(data, protect=True, entropy=b'DoroPetVault-v1'):
    """只调用系统 DPAPI 加密/解密数据，不读不写用户已有的 DPAPI Key。"""
    if os.name != 'nt':
        raise OSError('DPAPI 只在 Windows 可用')
    c32 = ctypes.windll.crypt32
    k32 = ctypes.windll.kernel32
    raw = ctypes.create_string_buffer(data, len(data))
    ent = ctypes.create_string_buffer(entropy, len(entropy))
    eblob = _BLOB(len(entropy), ctypes.cast(ent, ctypes.POINTER(ctypes.c_ubyte)))
    inb = _BLOB(len(data), ctypes.cast(raw, ctypes.POINTER(ctypes.c_ubyte)))
    outb = _BLOB()
    if protect:
        c32.CryptProtectData.argtypes = [ctypes.POINTER(_BLOB), wintypes.LPCWSTR,
                                        ctypes.POINTER(_BLOB), wintypes.LPVOID,
                                        wintypes.LPVOID, wintypes.DWORD,
                                        ctypes.POINTER(_BLOB)]
        ok = c32.CryptProtectData(ctypes.byref(inb), None, ctypes.byref(eblob),
                                  None, None, 0, ctypes.byref(outb))
    else:
        c32.CryptUnprotectData.argtypes = [ctypes.POINTER(_BLOB), ctypes.POINTER(wintypes.LPWSTR),
                                          ctypes.POINTER(_BLOB), wintypes.LPVOID,
                                          wintypes.LPVOID, wintypes.DWORD,
                                          ctypes.POINTER(_BLOB)]
        ok = c32.CryptUnprotectData(ctypes.byref(inb), None, ctypes.byref(eblob),
                                    None, None, 0, ctypes.byref(outb))
    if not ok:
        raise OSError('DPAPI 调用失败 %d' % k32.GetLastError())
    try:
        return bytes(bytearray(outb.pbData[:outb.cbData]))
    finally:
        k32.LocalFree(ctypes.cast(outb.pbData, wintypes.LPVOID))


VAULT_MAX = 5 * MB
VAULT_FILE = 'doro_plus_vault.json'


def vault_add(path, max_size=VAULT_MAX):
    """把标记「重要」的文件用 DPAPI 加密备份一份到 Doro 目录（防误删/防勒索）。"""
    p = os.path.abspath(path)
    if not os.path.isfile(p):
        return False, '文件不存在'
    size = _safe_size(p)
    if size > max_size:
        return False, '超过 %s 上限，保险箱只放小文件' % fa.human_size(max_size)
    try:
        with open(p, 'rb') as fp:
            data = fp.read()
        enc = _dpapi(data, protect=True)
        vid = hashlib.sha256((p + str(_now())).encode('utf-8')).hexdigest()[:16]
        vdir = os.path.join(cm.APP_DIR, 'vault')
        os.makedirs(vdir, exist_ok=True)
        with open(os.path.join(vdir, vid + '.bin'), 'wb') as fp:
            fp.write(enc)
        idx = _load(VAULT_FILE, [])
        if not isinstance(idx, list):
            idx = []
        idx.append({'id': vid, 'path': p, 'name': os.path.basename(p),
                    'size': size, 'sha256': hashlib.sha256(data).hexdigest(),
                    'time': _ts()})
        _save(VAULT_FILE, idx[-100:])
        return True, {'id': vid, 'name': os.path.basename(p), 'size': size}
    except Exception as e:
        return False, str(e)


def vault_list():
    d = _load(VAULT_FILE, [])
    return d if isinstance(d, list) else []


def vault_restore(vid, dst=None):
    rows = [r for r in vault_list() if r.get('id') == vid]
    if not rows:
        return False, '保险箱里没有这条'
    r = rows[0]
    src = os.path.join(cm.APP_DIR, 'vault', vid + '.bin')
    try:
        with open(src, 'rb') as fp:
            data = _dpapi(fp.read(), protect=False)
        out = os.path.abspath(dst or r.get('path') or os.path.join(cm.APP_DIR, 'vault_restore', r['name']))
        os.makedirs(os.path.dirname(out), exist_ok=True)
        if os.path.exists(out):
            stem, ext = os.path.splitext(out)
            out = '%s_还原_%s%s' % (stem, uuid.uuid4().hex[:6], ext)
        with open(out, 'wb') as fp:
            fp.write(data)
        return True, out
    except Exception as e:
        return False, str(e)


# ---------------------------------------------------------------- 8 下载即体检
WATCH_FILE = 'doro_plus_downloads.json'


def poll_downloads(root=None):
    """对比上次快照，返回新出现的文件（只报路径，不自动执行任何东西）。"""
    root = os.path.abspath(root or os.path.join(os.path.expanduser('~'), 'Downloads'))
    try:
        cur = {}
        for n in os.listdir(root):
            p = os.path.join(root, n)
            if os.path.isfile(p) and not n.startswith('~$'):
                try:
                    cur[n] = os.path.getmtime(p)
                except Exception:
                    pass
    except Exception as e:
        return {'root': root, 'new': [], 'error': str(e)}
    prev = _load(WATCH_FILE, {})
    if not isinstance(prev, dict):
        prev = {}
    new = sorted([n for n in cur if n not in prev])
    _save(WATCH_FILE, cur)
    return {'root': root, 'new': new, 'count': len(new), 'error': ''}


# ---------------------------------------------------------------- 9 剪贴板危险命令
CLIP_PATTERNS = (
    (r'powershell[^\n]{0,200}(?:-enc|-encodedcommand|-e\s+[A-Za-z0-9+/=]{20,})',
     'high', 'PowerShell 编码命令（-enc）：把命令藏进 Base64，正常软件不会这么写'),
    (r'(?:certutil|bitsadmin)[^\n]{0,120}(?:-urlcache|-f\s+http|/transfer)',
     'high', '系统工具被拿来从网上拉文件，典型「就地取材」下载器'),
    (r'mshta\s+https?://', 'high', 'mshta 直接跑远程脚本'),
    (r'(?:rundll32|regsvr32)[^\n]{0,120}(?:javascript:|scrobj\.dll|/i:https?)',
     'high', '系统白程序加载远程脚本'),
    (r'(?:curl|wget)[^\n]{0,120}\|\s*(?:sh|bash|powershell|cmd)',
     'high', '下载后直接管道执行，看不到内容就已经跑起来了'),
    (r'(?:invoke-expression|iex\s*\(|frombase64string|\[convert\]::frombase64string)',
     'medium', '内存里拼命令再执行，常用于绕过查杀'),
    (r'(?:-nop\s|-w\s+hidden|-windowstyle\s+hidden|bypass\s+)',
     'medium', '隐藏窗口 / 绕过执行策略'),
    (r'(?:ssh|scp|token|api[_-]?key|password)\s*[:=]\s*\S{12,}',
     'medium', '剪贴板里像是凭证，别粘到聊天框或网页里'),
)


def clipboard_check(text):
    """纯本地规则，粘贴前给一句提醒。返回 {'hit','level','patterns','warning'}"""
    t = str(text or '')
    if len(t) > 200000:
        t = t[:200000]
    hits = []
    for pat, level, why in CLIP_PATTERNS:
        m = re.search(pat, t, re.I)
        if m:
            hits.append({'pattern': pat, 'level': level, 'why': why,
                         'sample': m.group(0)[:120]})
    if not hits:
        return {'hit': False, 'level': 'ok', 'patterns': [], 'warning': ''}
    level = 'high' if any(h['level'] == 'high' for h in hits) else 'medium'
    lead = '⛔ 这段剪贴板内容像攻击命令，别粘贴执行：' if level == 'high' else \
           '⚠ 剪贴板内容有点反常，粘之前看一眼：'
    return {'hit': True, 'level': level, 'patterns': hits,
            'warning': lead + '；'.join(h['why'] for h in hits[:3]),
            'fingerprint': hashlib.sha256(t.encode('utf-8', 'ignore')).hexdigest()[:16]}


# ---------------------------------------------------------------- 10 告警降噪 + 周报
ALERT_FILE = 'doro_plus_alerts.json'
FOLD_WINDOW = 600          # 10 分钟内同类告警合并


def note_alert(alert):
    """落盘一条告警（有上限），供周报与统计复用。"""
    rows = _load(ALERT_FILE, [])
    if not isinstance(rows, list):
        rows = []
    a = dict(alert or {})
    a.setdefault('time', _ts())
    a.setdefault('ts', _now())
    a.setdefault('key', '%s|%s' % (a.get('rule', ''), a.get('subject', '')))
    rows.append(a)
    _save(ALERT_FILE, rows[-2000:])
    return a


def fold_alerts(alerts, window_sec=FOLD_WINDOW):
    """同类告警合并、同一站点反复告警折叠。"""
    out, index = [], {}
    for a in alerts or []:
        try:
            ts = float(a.get('ts') or 0)
        except Exception:
            ts = 0
        key = a.get('key') or ('%s|%s' % (a.get('rule', ''), a.get('subject', '')))
        site = str(a.get('site') or a.get('subject') or '').lower()
        site = re.sub(r'^https?://(www\.)?', '', site).split('/')[0]
        k = (key, site)
        if k in index and ts - index[k]['_last'] <= window_sec:
            g = index[k]
            g['count'] = g.get('count', 1) + 1
            g['_last'] = max(g.get('_last', 0), ts)
            g['last_time'] = a.get('time', '')
        else:
            g = dict(a)
            g['count'] = 1
            g['site'] = site
            g['_last'] = ts
            out.append(g)
            index[k] = g
    return out


def weekly_report(now=None, days=7):
    """「这周挡了多少次、哪些站点最危险」的一张本地周报。"""
    now = now or _now()
    start = now - days * 86400
    rows = [a for a in _load(ALERT_FILE, []) if isinstance(a, dict)
            and float(a.get('ts') or 0) >= start]
    folded = fold_alerts(rows)
    sites, levels, days_map = {}, {}, {}
    for a in rows:
        s = (a.get('site') or re.sub(r'^https?://(www\.)?', '',
             str(a.get('subject') or '')).split('/')[0]) or '本机'
        sites[s] = sites.get(s, 0) + 1
        lv = a.get('level') or 'info'
        levels[lv] = levels.get(lv, 0) + 1
        d = (a.get('time') or '')[:10]
        days_map[d] = days_map.get(d, 0) + 1
    return {'days': days, 'total': len(rows), 'folded': len(folded),
            'sites': sorted([{'name': k, 'count': v} for k, v in sites.items()],
                            key=lambda x: -x['count'])[:10],
            'levels': levels,
            'by_day': [{'day': k, 'count': v} for k, v in sorted(days_map.items())],
            'headline': '最近 %d 天挡了 %d 次（合并后 %d 条），最常出现：%s' %
                        (days, len(rows), len(folded),
                         sites and max(sites, key=sites.get) or '无')}


# ---------------------------------------------------------------- 11 启动项 / 计划任务体检
def startup_audit():
    """一次性体检：开机自启项、计划任务、最近新装服务。"""
    out = {'startup': [], 'tasks': [], 'services': [], 'error': ''}
    ps = (r'Get-CimInstance Win32_StartupCommand | Select-Object -First 60 Name,Command,Location | '
          r'ConvertTo-Json -Compress')
    try:
        r = fa._run_powershell(ps, timeout=30)
        data = json.loads(r) if isinstance(r, str) and r.strip().startswith(('[', '{')) else []
        if isinstance(data, dict):
            data = [data]
        for d in data:
            out['startup'].append({'name': d.get('Name', ''), 'command': d.get('Command', ''),
                                   'location': d.get('Location', '')})
    except Exception as e:
        out['error'] = '启动项读取失败：%s' % e
    ps2 = (r'Get-ScheduledTask | Where-Object {$_.State -ne "Disabled"} | '
           r'Select-Object -First 60 TaskName,TaskPath,State | ConvertTo-Json -Compress')
    try:
        r = fa._run_powershell(ps2, timeout=30)
        data = json.loads(r) if isinstance(r, str) and r.strip().startswith(('[', '{')) else []
        if isinstance(data, dict):
            data = [data]
        for d in data:
            out['tasks'].append({'name': d.get('TaskName', ''),
                                 'path': d.get('TaskPath', ''), 'state': str(d.get('State', ''))})
    except Exception as e:
        out['error'] = (out['error'] + '；' if out['error'] else '') + '计划任务读取失败：%s' % e
    # 可疑项：命令里带临时目录、编码参数、远程地址
    bad = []
    for row in out['startup']:
        cmd = str(row.get('command') or '')
        if re.search(r'(appdata\\local\\temp|\\temp\\|-enc|encodedcommand|mshta\s+http|'
                     r'powershell\s+.*http|\\users\\public\\)', cmd, re.I):
            bad.append({'type': '启动项', 'name': row.get('name', ''), 'why': '命令指向临时目录/远程脚本/编码参数'})
    out['suspect'] = bad
    out['summary'] = '自启 %d 项 / 启用中的计划任务 %d 项，可疑 %d 项' % (
        len(out['startup']), len(out['tasks']), len(bad))
    return out


# ---------------------------------------------------------------- 12 长期记忆
MEMORY_FILE = 'doro_plus_memory.json'


def remember(key, value, kind='fact', source='user'):
    """记住偏好和事实；不落任何密钥、不读用户 DPAPI Key。"""
    k = str(key or '').strip()
    v = str(value or '').strip()
    if not k or not v:
        return False, '记忆内容不能为空'
    if re.search(r'(api[_-]?key|password|token|secret|密钥|密码)', k, re.I):
        return False, '不记密钥类内容'
    rows = _load(MEMORY_FILE, [])
    if not isinstance(rows, list):
        rows = []
    rows = [r for r in rows if r.get('key') != k]
    rows.append({'key': k, 'value': v, 'kind': kind, 'source': source,
                 'time': _ts(), 'hits': 0})
    _save(MEMORY_FILE, rows[-300:])
    return True, {'key': k, 'value': v}


def recall(query='', kind=None, limit=20):
    q = str(query or '').lower()
    rows = _load(MEMORY_FILE, [])
    if not isinstance(rows, list):
        rows = []
    out = []
    for r in rows:
        if kind and r.get('kind') != kind:
            continue
        blob = (r.get('key', '') + ' ' + r.get('value', '')).lower()
        if q and q not in blob:
            continue
        out.append(dict(r))
    return out[-limit:]


def forget(key):
    rows = _load(MEMORY_FILE, [])
    if not isinstance(rows, list):
        rows = []
    left = [r for r in rows if r.get('key') != str(key)]
    _save(MEMORY_FILE, left)
    return len(rows) - len(left)


def memory_context(query='', limit=8):
    """拼成给对话/指令用的上下文片段。"""
    return '\n'.join('- %s：%s' % (r['key'], r['value']) for r in recall(query, limit=limit))


# ---------------------------------------------------------------- 13 主动提醒
TIP_FILE = 'doro_plus_tips.json'


def proactive_tips(state=None, cfg=None):
    """基于行为的轻提醒：久坐、安装包堆积、备份。频率克制，靠 state 去重。"""
    state = state or {}
    now = _now()
    out = []
    last = _load(TIP_FILE, {})
    if not isinstance(last, dict):
        last = {}
    cooldown = 3600 * 4

    def allow(tag):
        return now - float(last.get(tag, 0)) > cooldown

    idle_min = float(state.get('idle_minutes', 0))
    if idle_min >= 90 and allow('sedentary'):
        out.append({'tag': 'sedentary', 'text': '坐了快 %.0f 分钟了，起来走两步再回来。' % idle_min})
    installers = int(state.get('installers', 0))
    if installers >= 5 and allow('installers'):
        out.append({'tag': 'installers', 'text': '下载目录堆了 %d 个安装包，要不要整理一下？' % installers})
    important = int(state.get('important', 0))
    vaulted = int(state.get('vaulted', 0))
    if important > vaulted and allow('backup'):
        out.append({'tag': 'backup', 'text': '有 %d 个重要文件还没进保险箱，防误删备份一下。' %
                    (important - vaulted)})
    for t in out:
        last[t['tag']] = now
    if out:
        _save(TIP_FILE, last)
    return out


# ---------------------------------------------------------------- 15 离线 TTS 兜底
def offline_tts(text, out_path=None, voice=None):
    """断网也能说话：Windows 自带 SAPI（System.Speech）合成 wav。

    借鉴 GitHub kuoleroy/desktop-tts 的「本地 SAPI 语音兜底」思路，
    不装新依赖、不联网。失败返回 (False, 原因)，由 Speaker 决定是否降级。
    """
    if os.name != 'nt':
        return False, '离线 TTS 仅支持 Windows'
    t = str(text or '').strip()
    if not t:
        return False, '没有要朗读的内容'
    t = t[:600].replace('"', "'").replace('\n', ' ')
    out_path = os.path.abspath(out_path or os.path.join(cm.APP_DIR, 'tts_offline.wav'))
    try:
        os.makedirs(os.path.dirname(out_path), exist_ok=True)
    except Exception:
        pass
    v = voice or 'Microsoft Huihui Desktop'
    script = (
        'Add-Type -AssemblyName System.Speech; '
        '$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; '
        '$s.SelectVoice("%s"); $s.Rate = 0; '
        '$s.SetOutputToWaveFile("%s"); $s.Speak("%s"); $s.Dispose()'
    ) % (v, out_path.replace('\\', '\\\\'), t.replace('\\', '\\\\'))
    try:
        r = subprocess.run(['powershell', '-NoProfile', '-NonInteractive',
                            '-Command', script], capture_output=True, timeout=30)
        if r.returncode == 0 and os.path.isfile(out_path) and _safe_size(out_path) > 1000:
            return True, out_path
        err = (r.stderr or b'').decode('utf-8', 'ignore')[:200]
        return False, err or 'SAPI 未返回音频'
    except Exception as e:
        return False, str(e)


# ---------------------------------------------------------------- 18 定时任务
SCHEDULE_FILE = 'doro_plus_schedule.json'


def schedule_list():
    d = _load(SCHEDULE_FILE, [])
    return d if isinstance(d, list) else []


def schedule_add(kind, hour=9, minute=0, days='daily', enabled=True):
    """kind: daily_security / weekly_cleanup / custom；days 可为 daily / weekly:1,3,5。"""
    if kind not in ('daily_security', 'weekly_cleanup', 'custom'):
        return False, '未知任务类型'
    rows = schedule_list()
    item = {'id': uuid.uuid4().hex[:10], 'kind': kind, 'hour': int(hour),
            'minute': int(minute), 'days': days, 'enabled': bool(enabled),
            'created': _ts()}
    rows.append(item)
    _save(SCHEDULE_FILE, rows[-50:])
    return True, item


def schedule_remove(sid):
    rows = schedule_list()
    left = [r for r in rows if r.get('id') != sid]
    _save(SCHEDULE_FILE, left)
    return len(rows) - len(left)


def schedule_due(now=None, last_run=None, tolerance_sec=120):
    """返回此刻该跑的任务 id 列表；last_run 由调用方持久化。"""
    now = now or time.localtime()
    last_run = last_run or {}
    if isinstance(now, (int, float)):
        now = time.localtime(now)
    due = []
    wd = now.tm_wday + 1        # 1=周一
    for r in schedule_list():
        if not r.get('enabled'):
            continue
        if now.tm_hour != int(r.get('hour', 9)) or now.tm_min < int(r.get('minute', 0)):
            continue
        if now.tm_min - int(r.get('minute', 0)) > 2:
            continue
        days = str(r.get('days', 'daily'))
        if days.startswith('weekly:'):
            try:
                allowed = [int(x) for x in days.split(':', 1)[1].split(',')]
            except Exception:
                allowed = [1]
            if wd not in allowed:
                continue
        key = r['id']
        if _now() - float(last_run.get(key, 0)) < tolerance_sec:
            continue
        due.append(key)
    return due


# ---------------------------------------------------------------- 19 插件更新检查
def plugin_version_check(local, remote):
    """只比较版本、只决定展示，不下载也不执行远程地址。"""
    def vt(s):
        try:
            return tuple(int(x) for x in str(s or '0').split('.'))
        except Exception:
            return (0,)
    items = {}
    for p in (remote or {}).get('plugins') or (remote or {}).get('items') or []:
        if isinstance(p, dict) and p.get('id'):
            items[p['id']] = p
    rows = []
    for p in (local or {}).get('plugins') or (local or {}).get('items') or []:
        if not isinstance(p, dict) or not p.get('id'):
            continue
        r = items.get(p['id'], {})
        lv, rv = vt(p.get('version')), vt(r.get('version'))
        rows.append({'id': p['id'], 'name': p.get('name', p['id']),
                     'local': p.get('version', ''), 'remote': r.get('version', ''),
                     'update': bool(r) and rv > lv})
    return {'rows': rows, 'updates': [r['id'] for r in rows if r['update']],
            'headline': '%d 个插件有新版' % sum(1 for r in rows if r['update'])}


# ---------------------------------------------------------------- 14 截图问 Doro
import base64


def screenshot_grab(out_path=None):
    """截一块屏幕（默认全屏）。本机 PIL ImageGrab 可用，不模拟键鼠。"""
    try:
        from PIL import ImageGrab
        img = ImageGrab.grab()
        out = os.path.abspath(out_path or os.path.join(cm.APP_DIR, 'doro_shot.png'))
        os.makedirs(os.path.dirname(out), exist_ok=True)
        img.save(out)
        return True, out
    except Exception as e:
        return False, str(e)


def vision_messages(image_path, question):
    """OpenAI 兼容的图文消息体；只做构造，不联网、不上传。"""
    try:
        with open(image_path, 'rb') as fp:
            b64 = base64.b64encode(fp.read()).decode('ascii')
    except Exception:
        return []
    q = str(question or '这是一张截图，请解释里面的报错或判断是不是钓鱼页面，用两句中文说清楚。')
    return [{'role': 'user', 'content': [
        {'type': 'text', 'text': q},
        {'type': 'image_url', 'image_url': {'url': 'data:image/png;base64,' + b64}},
    ]}]


def screenshot_answer(image_path, question, llm=None):
    """llm 回调接受 vision_messages 返回的消息体；没模型就给本地兜底说明。"""
    msgs = vision_messages(image_path, question)
    if not msgs:
        return '截图读不到，重新截一张试试。', 'local'
    if callable(llm):
        try:
            out = llm(msgs)
            if isinstance(out, str) and out.strip() and not out.startswith('（'):
                return out.strip()[:800], 'llm'
        except Exception:
            pass
    return ('截图已截好，但本机还没配支持看图的大模型。'
            '本地规则看不了图片内容；配好视觉模型后我可以解释报错、识别钓鱼页面。'), 'local'


# ---------------------------------------------------------------- 20 统计看板
def stats_snapshot():
    """「挡了多少次、清理了多少空间、体检了多少文件」一页看完。"""
    alerts = [a for a in _load(ALERT_FILE, []) if isinstance(a, dict)]
    clean = cleanup_history()
    undo = _load(UNDO_FILE, [])
    undo = undo if isinstance(undo, list) else []
    files = sum(c.get('count', 0) for c in clean)
    return {
        'blocked': len(alerts),
        'folded': len(fold_alerts(alerts)),
        'cleaned_bytes': sum(c.get('bytes', 0) for c in clean),
        'cleaned_bytes_human': fa.human_size(sum(c.get('bytes', 0) for c in clean)),
        'cleaned_files': files,
        'cleanups': len(clean),
        'undo_points': len(undo),
        'vault_files': len(vault_list()),
        'memories': len(recall()),
        'schedules': len(schedule_list()),
        'weekly': weekly_report(),
        'series': weekly_report()['by_day'],
    }
