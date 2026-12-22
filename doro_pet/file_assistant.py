# -*- coding: utf-8 -*-
r"""文件管家（file_assistant）：找文件 / 清理候选 / 文件标注 / 备忘录 / 文件体检查毒。

纯逻辑，不 import PyQt5，命令行可直接单测。

安全边界（写死在代码里，UI 和大模型都改不了）：
- 只读扫描用户自己的目录（桌面 / 下载 / 文档 / 图片 / 音乐 / 视频 / 临时目录），
  系统目录只统计不处理；跟随不了的重解析点（junction / symlink）一律跳过。
- 「清理」永远只产出候选清单；真正执行必须由用户在界面上逐项勾选确认，
  并且只进回收站（可恢复），不做永久删除，不碰系统目录和 Doro 自己的数据。
- 「查毒」= 本地静态规则 + Windows Defender 扫描（可选）+ VirusTotal 哈希查询（可选）。
  VirusTotal 只发 SHA256 哈希，**绝不上传文件本体**。
- 标注 / 备忘录只写 Doro 自己的数据目录（%APPDATA%\DoroPet），不改动用户文件。
"""
import ctypes
import hashlib
import json
import os
import re
import struct
import subprocess
import time
import zipfile
from ctypes import wintypes

import config_manager as cm


# ---------------------------------------------------------------- 数据文件
def _data_path(name):
    """标注 / 备忘录的落盘位置：跟随 DOROPET_CONFIG_DIR，测试天然隔离。"""
    try:
        os.makedirs(cm.APP_DIR, exist_ok=True)
    except Exception:
        pass
    return os.path.join(cm.APP_DIR, name)


def _read_json(path, default):
    try:
        with open(path, 'r', encoding='utf-8') as fp:
            return json.load(fp)
    except Exception:
        return default


def _write_json(path, obj):
    """原子写入：先写临时文件再替换，避免写一半损坏。"""
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as fp:
        json.dump(obj, fp, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


# ---------------------------------------------------------------- 目录约定
USER_DIRS = ('Desktop', 'Downloads', 'Documents', 'Pictures', 'Music', 'Videos')
SKIP_DIRS = frozenset((
    'AppData', '$Recycle.Bin', 'System Volume Information', 'node_modules',
    '.git', '.svn', 'Windows', 'Program Files', 'Program Files (x86)',
    'ProgramData', '__pycache__', '.venv', 'venv', 'site-packages',
))
PROTECTED_ROOTS = frozenset((
    'windows', 'program files', 'program files (x86)', 'programdata',
    '$recycle.bin', 'system volume information', 'boot', 'recovery',
))


def user_roots():
    """用户常放文件的目录（存在才返回）。OneDrive 重定向的同名目录也算。"""
    home = os.path.expanduser('~')
    bases = [home]
    for extra in ('OneDrive', 'OneDrive - Personal'):
        p = os.path.join(home, extra)
        if os.path.isdir(p):
            bases.append(p)
    out, seen = [], set()
    for base in bases:
        for name in USER_DIRS:
            p = os.path.join(base, name)
            key = os.path.normcase(os.path.abspath(p))
            if key in seen or not os.path.isdir(p):
                continue
            seen.add(key)
            out.append(p)
    return out


def temp_roots():
    out = []
    for env in ('TEMP', 'TMP'):
        p = os.environ.get(env)
        if p and os.path.isdir(p):
            out.append(p)
    local = os.environ.get('LOCALAPPDATA')
    if local:
        p = os.path.join(local, 'Temp')
        if os.path.isdir(p):
            out.append(p)
    win = os.environ.get('SystemRoot', r'C:\Windows')
    p = os.path.join(win, 'Temp')
    if os.path.isdir(p):
        out.append(p)
    uniq, seen = [], set()
    for p in out:
        k = os.path.normcase(os.path.abspath(p))
        if k not in seen:
            seen.add(k)
            uniq.append(p)
    return uniq


def _is_reparse(path):
    """junction / 符号链接：跟着走会绕圈，一律跳过。"""
    try:
        st = os.lstat(path)
        return bool(getattr(st, 'st_file_attributes', 0) & 0x400) or os.path.islink(path)
    except Exception:
        return True


def _walk(root, max_files=60000, cancel=None, on_file=None):
    """安全的目录遍历：跳过系统目录、重解析点；返回 (文件数, 是否被截断)。"""
    n = 0
    for base, dirs, files in os.walk(root):
        if cancel is not None and cancel():
            return n, True
        dirs[:] = [d for d in dirs
                   if d not in SKIP_DIRS and not _is_reparse(os.path.join(base, d))]
        for f in files:
            p = os.path.join(base, f)
            if _is_reparse(p):
                continue
            n += 1
            if on_file is not None:
                try:
                    on_file(p)
                except Exception:
                    pass
            if n >= max_files:
                return n, True
    return n, False


def human_size(n):
    try:
        n = float(n)
    except Exception:
        return '?'
    for unit in ('B', 'KB', 'MB', 'GB', 'TB'):
        if n < 1024 or unit == 'TB':
            return ('%d %s' % (int(n), unit)) if unit == 'B' else ('%.1f %s' % (n, unit))
        n /= 1024.0
    return '%.1f TB' % n


# ---------------------------------------------------------------- 找文件
def _parse_size(text):
    m = re.search(r'(\d+(?:\.\d+)?)\s*(gb|mb|kb|g|m|k|字节|b)(?![a-z0-9])', text, re.I)
    if not m:
        return 0
    v = float(m.group(1))
    u = m.group(2).lower()
    mult = {'gb': 1 << 30, 'g': 1 << 30, 'mb': 1 << 20, 'm': 1 << 20,
            'kb': 1 << 10, 'k': 1 << 10, 'b': 1, '字节': 1}.get(u, 1)
    return int(v * mult)


def search(keyword='', roots=None, exts=None, min_size=0, max_size=None,
           days=None, limit=300, cancel=None, progress=None):
    """按名称关键字 / 扩展名 / 大小 / 修改时间找文件。

    返回 [{'path','name','size','mtime','ext'}]，按修改时间从新到旧。
    只读，不打开文件内容。
    """
    roots = roots or user_roots()
    kw = (keyword or '').strip().lower()
    exts = tuple(e.lower().lstrip('.') for e in (exts or ()) if e)
    now = time.time()
    out = []
    scanned = 0

    def on_file(p):
        nonlocal scanned
        scanned += 1
        if progress is not None and scanned % 200 == 0:
            try:
                progress(scanned, p)
            except Exception:
                pass
        name = os.path.basename(p)
        if kw and kw not in name.lower():
            return
        if exts and os.path.splitext(name)[1].lower().lstrip('.') not in exts:
            return
        try:
            st = os.stat(p)
        except Exception:
            return
        if min_size and st.st_size < min_size:
            return
        if max_size and st.st_size > max_size:
            return
        if days and (now - st.st_mtime) > days * 86400:
            return
        out.append({'path': p, 'name': name, 'size': st.st_size,
                    'mtime': st.st_mtime,
                    'ext': os.path.splitext(name)[1].lower().lstrip('.')})

    for r in roots:
        _walk(r, cancel=cancel, on_file=on_file)
    out.sort(key=lambda x: x['mtime'], reverse=True)
    return out[:limit]


# ---------------------------------------------------------------- 清理候选
INSTALLER_EXT = ('.exe', '.msi', '.zip', '.7z', '.rar', '.iso', '.dmg', '.apk')


def _recycle_bin_info():
    """回收站占用（字节）。失败返回 None。"""
    class _SHQUERYRBINFO(ctypes.Structure):
        _fields_ = [('cbSize', wintypes.DWORD),
                    ('i64Size', ctypes.c_int64),
                    ('i64NumItems', ctypes.c_int64)]
    try:
        info = _SHQUERYRBINFO()
        info.cbSize = ctypes.sizeof(_SHQUERYRBINFO)
        hr = ctypes.windll.shell32.SHQueryRecycleBinW(None, ctypes.byref(info))
        if hr != 0:
            return None
        return {'size': int(info.i64Size), 'count': int(info.i64NumItems)}
    except Exception:
        return None


def scan_cleanup(roots=None, cancel=None, progress=None):
    """扫描「可以清理的东西」，只出清单，不动任何文件。

    返回 {'categories': [{'id','title','desc','level','items','total'}], 'total': 字节}
    level: safe=基本无风险 / review=看一眼再删 / careful=删之前想清楚
    """
    roots = roots or user_roots()
    now = time.time()
    cats = []

    # 1) 临时目录里的旧文件
    items = []
    win_root = os.path.normcase(os.environ.get('SystemRoot', r'C:\Windows'))
    for t in temp_roots():
        is_win_temp = os.path.normcase(t).startswith(win_root)

        def on_file(p, _win=is_win_temp):
            try:
                st = os.stat(p)
            except Exception:
                return
            if now - st.st_mtime < 3 * 86400:      # 3 天内的临时文件不动
                return
            reason = '临时文件，已 %d 天没动' % int((now - st.st_mtime) / 86400)
            if _win:
                reason += '（系统临时目录，可能需要管理员权限）'
            items.append({'path': p, 'size': st.st_size, 'mtime': st.st_mtime,
                          'reason': reason, 'action': 'recycle'})
        _walk(t, max_files=8000, cancel=cancel, on_file=on_file)
    items.sort(key=lambda x: x['size'], reverse=True)
    items = items[:400]
    cats.append({'id': 'temp', 'title': '临时文件',
                 'desc': '程序运行时产生的缓存，关掉程序后通常可以删；3 天内的不动。',
                 'level': 'safe', 'items': items,
                 'total': sum(i['size'] for i in items)})

    # 2) 下载目录里的安装包
    items = []
    for r in roots:
        if os.path.basename(r).lower() != 'downloads':
            continue

        def on_file(p):
            if not p.lower().endswith(INSTALLER_EXT):
                return
            try:
                st = os.stat(p)
            except Exception:
                return
            if now - st.st_mtime < 30 * 86400 or st.st_size < 20 << 20:
                return
            items.append({'path': p, 'size': st.st_size, 'mtime': st.st_mtime,
                          'reason': '下载的安装包 / 压缩包，%d 天没动' %
                                    int((now - st.st_mtime) / 86400),
                          'action': 'recycle'})
        _walk(r, max_files=8000, cancel=cancel, on_file=on_file)
    items.sort(key=lambda x: x['size'], reverse=True)
    cats.append({'id': 'installers', 'title': '下载目录里的安装包',
                 'desc': '装过就没用的安装包。确认不需要重装再删。',
                 'level': 'review', 'items': items,
                 'total': sum(i['size'] for i in items)})

    # 3) 又大又老的文件
    items = []
    for r in roots:
        def on_file(p):
            try:
                st = os.stat(p)
            except Exception:
                return
            if st.st_size < 200 << 20 or now - st.st_mtime < 180 * 86400:
                return
            items.append({'path': p, 'size': st.st_size, 'mtime': st.st_mtime,
                          'reason': '超过 200 MB，且 %d 天没改过' %
                                    int((now - st.st_mtime) / 86400),
                          'action': 'recycle'})
        _walk(r, max_files=20000, cancel=cancel, on_file=on_file)
    items.sort(key=lambda x: x['size'], reverse=True)
    items = items[:200]
    cats.append({'id': 'big_old', 'title': '又大又老的文件',
                 'desc': '占地方但很久没碰过。删之前确认有没有备份。',
                 'level': 'careful', 'items': items,
                 'total': sum(i['size'] for i in items)})

    # 4) 重复文件（先比大小，再比哈希）
    by_size = {}
    for r in roots:
        def on_file(p):
            try:
                st = os.stat(p)
            except Exception:
                return
            if st.st_size < 1 << 20 or st.st_size > 400 << 20:
                return
            by_size.setdefault(st.st_size, []).append(p)
        _walk(r, max_files=20000, cancel=cancel, on_file=on_file)
    items, total, groups = [], 0, 0
    for size, paths in by_size.items():
        if len(paths) < 2 or groups >= 60:
            continue
        digests = {}
        for p in paths:
            if cancel is not None and cancel():
                break
            try:
                h = file_sha256(p)
            except Exception:
                continue
            digests.setdefault(h, []).append(p)
        for h, group in digests.items():
            if len(group) < 2:
                continue
            groups += 1
            group.sort(key=lambda x: os.path.getmtime(x))     # 保留最老的那份
            for p in group[1:]:
                items.append({'path': p, 'size': size,
                              'mtime': os.path.getmtime(p),
                              'reason': '与「%s」内容完全相同' % os.path.basename(group[0]),
                              'keep': group[0], 'action': 'recycle'})
                total += size
    items.sort(key=lambda x: x['size'], reverse=True)
    cats.append({'id': 'duplicates', 'title': '重复文件',
                 'desc': '内容一模一样的副本，默认保留最早的那份。',
                 'level': 'review', 'items': items[:200], 'total': total})

    # 5) 回收站
    rb = _recycle_bin_info() or {}
    cats.append({'id': 'recycle_bin', 'title': '回收站',
                 'desc': '清空后文件无法恢复，确认里面没有误删的东西。',
                 'level': 'careful', 'items': [], 'total': rb.get('size', 0),
                 'count': rb.get('count', 0), 'action': 'empty_bin'})

    for c in cats:
        c['count'] = c.get('count', len(c['items']))
    return {'categories': cats, 'total': sum(c['total'] for c in cats),
            'roots': roots, 'ts': now}


def is_deletable(path):
    """只允许删「用户自己的文件」：系统目录、Doro 数据目录、盘符根目录一律拒绝。"""
    try:
        p = os.path.abspath(path)
    except Exception:
        return False, '路径无效'
    if not os.path.exists(p):
        return False, '文件已不存在'
    low = os.path.normcase(p)
    drive, rest = os.path.splitdrive(low)
    if rest in ('\\', '/', ''):
        return False, '盘符根目录不能删'
    for part in low.split(os.sep):
        if part in PROTECTED_ROOTS:
            return False, '系统目录受保护，不处理'
    try:
        app = os.path.normcase(os.path.abspath(cm.APP_DIR))
        if low == app or low.startswith(app + os.sep):
            return False, 'Doro 自己的数据不处理'
    except Exception:
        pass
    if os.path.isdir(p) and _is_reparse(p):
        return False, '链接目录不处理'
    return True, ''


def recycle(paths):
    """把文件移进回收站（可恢复）。返回 [(path, ok, message)]。"""
    out = []
    for p in paths or ():
        ok, why = is_deletable(p)
        if not ok:
            out.append((p, False, why))
            continue
        try:
            from send2trash import send2trash
            send2trash(p)
            out.append((p, True, '已移入回收站'))
            continue
        except Exception:
            pass
        try:
            _shell_recycle(p)
            out.append((p, True, '已移入回收站'))
        except Exception as e:
            out.append((p, False, '删除失败：%s' % e))
    return out


def _shell_recycle(path):
    """没有 send2trash 时的兜底：SHFileOperation + FOF_ALLOWUNDO。"""
    class _SHFILEOPSTRUCT(ctypes.Structure):
        _fields_ = [('hwnd', wintypes.HWND), ('wFunc', wintypes.UINT),
                    ('pFrom', wintypes.LPCWSTR), ('pTo', wintypes.LPCWSTR),
                    ('fFlags', ctypes.c_uint16),
                    ('fAnyOperationsAborted', wintypes.BOOL),
                    ('hNameMappings', ctypes.c_void_p),
                    ('lpszProgressTitle', wintypes.LPCWSTR)]
    op = _SHFILEOPSTRUCT()
    op.wFunc = 3                       # FO_DELETE
    op.pFrom = os.path.abspath(path) + '\0\0'
    op.fFlags = 0x0040 | 0x0010 | 0x0400   # ALLOWUNDO | NOCONFIRMATION | NOERRORUI
    if ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op)) != 0:
        raise OSError('系统拒绝删除')


def empty_recycle_bin():
    """清空回收站（不可恢复，UI 必须先确认）。"""
    try:
        # 0x01 静默 | 0x02 不显示进度 | 0x04 不弹确认
        hr = ctypes.windll.shell32.SHEmptyRecycleBinW(None, None, 0x01 | 0x02 | 0x04)
        return hr == 0, '' if hr == 0 else ('系统返回 0x%X' % (hr & 0xFFFFFFFF))
    except Exception as e:
        return False, str(e)


# ---------------------------------------------------------------- 文件体检
MAGIC = (
    (b'MZ', 'pe', 'Windows 可执行文件（EXE / DLL）'),
    (b'\x7fELF', 'elf', 'Linux 可执行文件'),
    (b'PK\x03\x04', 'zip', 'ZIP 压缩包（也可能是 Office 文档）'),
    (b'PK\x05\x06', 'zip', '空的 ZIP 压缩包'),
    (b'%PDF', 'pdf', 'PDF 文档'),
    (b'\x89PNG', 'image', 'PNG 图片'),
    (b'\xff\xd8\xff', 'image', 'JPEG 图片'),
    (b'GIF8', 'image', 'GIF 图片'),
    (b'BM', 'image', 'BMP 图片'),
    (b'\x00\x00\x01\xba', 'video', 'MPEG 视频'),
    (b'\x1a\x45\xdf\xa3', 'video', 'MKV / WebM 视频'),
    (b'Rar!', 'archive', 'RAR 压缩包'),
    (b'7z\xbc\xaf\x27\x1c', 'archive', '7-Zip 压缩包'),
    (b'\x1f\x8b', 'archive', 'GZIP 压缩包'),
    (b'\xd0\xcf\x11\xe0', 'ole', 'OLE 复合文档（老版 Office / MSI 安装包）'),
    (b'RIFF', 'media', 'RIFF 媒体（AVI / WAV）'),
    (b'ID3', 'media', 'MP3 音频'),
    (b'\x4c\x00\x00\x00', 'lnk', 'Windows 快捷方式'),
)
TEXT_EXT = ('.txt', '.md', '.log', '.csv', '.json', '.ini', '.cfg', '.conf', '.xml',
            '.yml', '.yaml', '.py', '.js', '.ps1', '.bat', '.cmd', '.vbs', '.hta',
            '.html', '.htm', '.css', '.c', '.cpp', '.h', '.java', '.sql', '.reg',
            '.url', '.srt', '.tex')
EXEC_EXT = ('.exe', '.dll', '.sys', '.scr', '.com', '.pif', '.cpl', '.ocx', '.drv',
            '.msi', '.msp', '.jar', '.appx', '.msix')
SCRIPT_EXT = ('.ps1', '.bat', '.cmd', '.vbs', '.vbe', '.js', '.jse', '.wsf', '.hta',
              '.reg', '.sh', '.py')
MACRO_EXT = ('.docm', '.xlsm', '.pptm', '.dotm', '.xlam', '.xltm')
EICAR = (b'X5O!P%@AP[4\\PZX54(P^)7CC)7}$EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*')

# 导入表里出现这些 API，说明程序具备「注入 / 远程线程 / 联网下载执行」能力
SUSPECT_APIS = {
    'virtualallocex': '在别的进程里申请内存（进程注入常见步骤）',
    'writeprocessmemory': '往别的进程写内存（进程注入常见步骤）',
    'createremotethread': '在别的进程里起线程（进程注入常见步骤）',
    'ntunmapviewofsection': '卸载进程映像（进程镂空技术）',
    'setwindowshookex': '安装全局钩子（键盘记录常见手段）',
    'urldownloadtofile': '联网下载文件到本地',
    'winexec': '启动外部程序',
    'shellexecutea': '启动外部程序',
    'shellexecutew': '启动外部程序',
    'isdebuggerpresent': '检测是否被调试（反分析）',
    'regsetvalueex': '写注册表（可能用于开机自启）',
}
SUSPECT_SCRIPT_PATTERNS = (
    (r'invoke-expression|\biex\b', '用 Invoke-Expression 执行拼接出来的命令'),
    (r'downloadstring|downloadfile|invoke-webrequest|wget\s+http|curl\s+http',
     '脚本会联网下载内容'),
    (r'powershell.{0,40}-e(nc|ncodedcommand)?\b', '用编码参数隐藏 PowerShell 命令'),
    (r'certutil.{0,40}-urlcache', '用 certutil 下载文件（常见绕过手法）'),
    (r'mshta\s+https?://', '用 mshta 直接运行网页脚本'),
    (r'reg\s+add.{0,60}currentversion\\run', '写开机自启注册表项'),
    (r'shell:startup|\\startup\\', '涉及开机启动目录'),
    (r'vssadmin\s+delete\s+shadows|wmic\s+shadowcopy\s+delete',
     '删除系统还原点（勒索软件特征）'),
)


def file_sha256(path, limit=None):
    h = hashlib.sha256()
    with open(path, 'rb') as fp:
        while True:
            b = fp.read(1 << 20)
            if not b:
                break
            h.update(b)
            if limit and fp.tell() >= limit:
                break
    return h.hexdigest()


def detect_type(path):
    """看文件头判断真实类型，不信扩展名。返回 (kind, 中文说明)。"""
    try:
        with open(path, 'rb') as fp:
            head = fp.read(64)
    except Exception:
        return 'unknown', '读不到文件头'
    if not head:
        return 'empty', '空文件'
    for magic, kind, label in MAGIC:
        if head.startswith(magic):
            return kind, label
    if head[4:8] == b'ftyp':
        return 'video', 'MP4 视频'
    if b'\x00' not in head:
        try:
            head.decode('utf-8')
            return 'text', '纯文本文件'
        except Exception:
            pass
    if head[:2] in (b'\xff\xfe', b'\xfe\xff'):
        return 'text', '纯文本文件（UTF-16）'
    return 'binary', '未知二进制文件'


def _rva_to_off(rva, sections):
    for s in sections:
        if s['va'] <= rva < s['va'] + max(s['vsize'], s['rawsize']):
            return rva - s['va'] + s['rawptr']
    return None


def parse_pe(path, max_imports=400):
    """极简 PE 解析：节区 + 导入表。不依赖 pefile，解析失败只返回 None。"""
    try:
        with open(path, 'rb') as fp:
            data = fp.read(min(os.path.getsize(path), 24 << 20))
    except Exception:
        return None
    if len(data) < 0x40 or data[:2] != b'MZ':
        return None
    try:
        e_lfanew = struct.unpack_from('<I', data, 0x3C)[0]
        if data[e_lfanew:e_lfanew + 4] != b'PE\0\0':
            return None
        coff = e_lfanew + 4
        machine, nsec, _ts, _psym, _nsym, opt_size, chars = struct.unpack_from(
            '<HHIIIHH', data, coff)
        opt = coff + 20
        magic = struct.unpack_from('<H', data, opt)[0]
        plus = magic == 0x20B
        if magic not in (0x10B, 0x20B):
            return None
        subsystem = struct.unpack_from('<H', data, opt + (72 if plus else 68))[0]
        dd = opt + (112 if plus else 96)
        imp_rva = struct.unpack_from('<I', data, dd + 8)[0] if len(data) > dd + 12 else 0
        sec_off = opt + opt_size
        sections = []
        for i in range(min(nsec, 96)):
            off = sec_off + i * 40
            if off + 40 > len(data):
                break
            name = data[off:off + 8].rstrip(b'\x00').decode('latin-1', 'ignore')
            vsize, va, rawsize, rawptr = struct.unpack_from('<IIII', data, off + 8)
            sections.append({'name': name, 'vsize': vsize, 'va': va,
                             'rawsize': rawsize, 'rawptr': rawptr})
        dlls, apis = [], []
        if imp_rva:
            base = _rva_to_off(imp_rva, sections)
            while base is not None and base + 20 <= len(data) and len(dlls) < 64:
                oft, _t, _f, name_rva, ft = struct.unpack_from('<IIIII', data, base)
                if not (oft or ft or name_rva):
                    break
                noff = _rva_to_off(name_rva, sections)
                if noff is not None:
                    end = data.find(b'\x00', noff, noff + 260)
                    dlls.append(data[noff:end if end > 0 else noff + 64]
                                .decode('latin-1', 'ignore'))
                thunk = _rva_to_off(oft or ft, sections)
                step = 8 if plus else 4
                k = 0
                while thunk is not None and thunk + step <= len(data) and k < 400:
                    val = struct.unpack_from('<Q' if plus else '<I', data, thunk)[0]
                    if not val:
                        break
                    if not (val >> (63 if plus else 31)):
                        no = _rva_to_off(val & 0x7FFFFFFF, sections)
                        if no is not None and no + 2 < len(data):
                            end = data.find(b'\x00', no + 2, no + 200)
                            apis.append(data[no + 2:end if end > 0 else no + 64]
                                        .decode('latin-1', 'ignore'))
                    thunk += step
                    k += 1
                base += 20
                if len(apis) >= max_imports:
                    break
        return {'machine': machine, 'is_dll': bool(chars & 0x2000),
                'subsystem': subsystem, 'sections': [s['name'] for s in sections],
                'dlls': dlls, 'apis': apis[:max_imports], 'is_64': plus}
    except Exception:
        return None


def _run_powershell(script, timeout=25):
    try:
        r = subprocess.run(
            ['powershell', '-NoProfile', '-NonInteractive', '-Command', script],
            capture_output=True, timeout=timeout,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        return (r.stdout or b'').decode('utf-8', 'ignore').strip()
    except Exception:
        return ''


def authenticode_status(path):
    """数字签名状态：signed / unsigned / unknown。"""
    p = path.replace("'", "''")
    out = _run_powershell(
        "$s = Get-AuthenticodeSignature -LiteralPath '%s'; "
        "Write-Output ($s.Status.ToString() + '|' + "
        "$(if ($s.SignerCertificate) { $s.SignerCertificate.Subject } else { '' }))" % p)
    if not out or '|' not in out:
        return 'unknown', ''
    status, _, subject = out.partition('|')
    status = status.strip().lower()
    if status == 'valid':
        return 'signed', subject.strip()
    if status in ('notsigned', 'unknownerror', 'invalidsignature', 'hashmismatch'):
        return 'unsigned', ''
    return 'unknown', subject.strip()


def defender_path():
    cands = [os.path.join(os.environ.get('ProgramFiles', r'C:\Program Files'),
                          'Windows Defender', 'MpCmdRun.exe')]
    plat = os.path.join(os.environ.get('ProgramData', r'C:\ProgramData'),
                        'Microsoft', 'Windows Defender', 'Platform')
    try:
        for d in sorted(os.listdir(plat), reverse=True):
            cands.append(os.path.join(plat, d, 'MpCmdRun.exe'))
    except Exception:
        pass
    for c in cands:
        if os.path.exists(c):
            return c
    return ''


def _mpcmdrun(args, timeout):
    """跑一次 MpCmdRun，返回 (返回码, 输出文本)。单独拆出来方便单测打桩。"""
    r = subprocess.run(args, capture_output=True, timeout=timeout,
                       creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    return r.returncode, ((r.stdout or b'') + (r.stderr or b'')).decode('utf-8', 'ignore')


def _defender_verdict(code, out):
    """把 MpCmdRun 的返回码 + 输出翻译成结论。

    不能只看返回码：WinDefend 服务没开时它也返回 2（失败），不是「发现威胁」。
    """
    out = out or ''
    low = out.lower()
    if 'failed' in low or 'hr = 0x' in low:
        first = next((ln.strip() for ln in out.splitlines() if ln.strip()), '')
        return {'ok': False, 'verdict': 'error',
                'detail': 'Defender 没能完成扫描（%s）。常见原因：Windows 安全中心被关掉，'
                          '或 WinDefend 服务停了——先打开它再试。'
                          % (first[:120] or ('返回码 %d' % code))}
    if 'no threat' in low or '未发现威胁' in out:
        return {'ok': True, 'verdict': 'clean', 'detail': 'Defender 未发现威胁'}
    if 'threat' in low or '威胁' in out:
        return {'ok': True, 'verdict': 'threat',
                'detail': _defender_detail(out) or 'Defender 报告发现威胁'}
    if code == 0:
        return {'ok': True, 'verdict': 'clean', 'detail': 'Defender 未发现威胁'}
    return {'ok': False, 'verdict': 'error',
            'detail': 'Defender 返回码 %d：%s' % (code, out.strip()[:160])}


def defender_scan(path, timeout=180):
    """调用 Windows Defender 扫单个文件（只检测，不自动处置）。"""
    exe = defender_path()
    if not exe:
        return {'ok': False, 'verdict': 'unavailable',
                'detail': '这台电脑没找到 Windows Defender 命令行组件'}
    args = [exe, '-Scan', '-ScanType', '3', '-File', os.path.abspath(path),
            '-DisableRemediation']
    try:
        res = _defender_verdict(*_mpcmdrun(args, timeout))
        if res['verdict'] == 'error':
            # 老版本不支持 -DisableRemediation：去掉再试一次
            res = _defender_verdict(*_mpcmdrun(args[:-1], timeout))
        return res
    except Exception as e:
        return {'ok': False, 'verdict': 'error', 'detail': 'Defender 扫描失败：%s' % e}


def _defender_detail(out):
    for line in out.splitlines():
        line = line.strip()
        if line and ('threat' in line.lower() or '威胁' in line):
            return line[:200]
    return ''


def vt_lookup(sha256, api_key, timeout=15):
    """VirusTotal 哈希查询：只发 SHA256，不上传文件。"""
    if not api_key or not sha256:
        return {'ok': False, 'error': '没有配置 VirusTotal API Key'}
    try:
        import requests
        r = requests.get('https://www.virustotal.com/api/v3/files/%s' % sha256,
                         headers={'x-apikey': api_key}, timeout=timeout)
        if r.status_code == 404:
            return {'ok': True, 'found': False,
                    'detail': 'VirusTotal 上没有这个文件的记录（不代表安全）'}
        if r.status_code != 200:
            return {'ok': False, 'error': 'VirusTotal 返回 %d' % r.status_code}
        st = (r.json().get('data') or {}).get('attributes', {}).get(
            'last_analysis_stats', {})
        mal = int(st.get('malicious', 0))
        sus = int(st.get('suspicious', 0))
        harmless = int(st.get('harmless', 0))
        return {'ok': True, 'found': True, 'malicious': mal, 'suspicious': sus,
                'harmless': harmless,
                'detail': '%d 个引擎报毒 / %d 个可疑 / %d 个正常' % (mal, sus, harmless)}
    except Exception as e:
        return {'ok': False, 'error': 'VirusTotal 查询失败：%s' % e}


def _text_info(path, max_bytes=64 * 1024):
    try:
        with open(path, 'rb') as fp:
            raw = fp.read(max_bytes)
    except Exception:
        return None
    enc, text = None, None
    for cand in ('utf-8', 'utf-16', 'gbk', 'latin-1'):
        try:
            text = raw.decode(cand)
            enc = cand
            break
        except Exception:
            continue
    if text is None:
        return None
    lines = text.splitlines()
    urls = re.findall(r'https?://[^\s\'"<>)]+', text)[:8]
    return {'encoding': enc, 'lines': len(lines), 'urls': urls,
            'preview': '\n'.join(lines[:12])[:600], 'head_bytes': len(raw)}


def _image_size(path, head):
    try:
        if head.startswith(b'\x89PNG') and len(head) >= 24:
            return struct.unpack('>II', head[16:24])
        if head.startswith(b'GIF8') and len(head) >= 10:
            return struct.unpack('<HH', head[6:10])
        if head.startswith(b'\xff\xd8'):
            with open(path, 'rb') as fp:
                fp.read(2)
                while True:
                    b = fp.read(1)
                    if not b:
                        break
                    if b != b'\xff':
                        continue
                    m = fp.read(1)
                    if m in (b'\xc0', b'\xc1', b'\xc2'):
                        fp.read(3)
                        h, w = struct.unpack('>HH', fp.read(4))
                        return (w, h)
                    ln = struct.unpack('>H', fp.read(2))[0]
                    fp.read(ln - 2)
    except Exception:
        pass
    return None


def _zip_info(path):
    out = {'entries': [], 'total': 0, 'execs': [], 'traversal': [], 'macros': False,
           'count': 0}
    try:
        with zipfile.ZipFile(path) as z:
            infos = z.infolist()[:400]
            out['count'] = len(z.infolist())
            for i in infos:
                nm = i.filename
                out['total'] += i.file_size
                out['entries'].append({'name': nm, 'size': i.file_size})
                low = nm.lower()
                if low.endswith(EXEC_EXT) or low.endswith(SCRIPT_EXT):
                    out['execs'].append(nm)
                if nm.startswith('/') or '..' in nm.replace('\\', '/').split('/'):
                    out['traversal'].append(nm)
                if low.endswith('vbaproject.bin'):
                    out['macros'] = True
    except Exception as e:
        out['error'] = str(e)
    return out


def _lnk_target(path):
    p = path.replace("'", "''")
    out = _run_powershell(
        "$s = (New-Object -ComObject WScript.Shell).CreateShortcut('%s'); "
        "Write-Output ($s.TargetPath + '|' + $s.Arguments)" % p, timeout=20)
    if not out or '|' not in out:
        return None
    target, _, args = out.partition('|')
    return {'target': target.strip(), 'args': args.strip()}


def inspect_file(path, deep=True, cfg=None):
    """给一个文件做体检：是什么、里面有什么、有没有可疑点。

    返回 dict：path / name / size / kind / kind_label / sha256 / explain / findings /
    verdict / tags / note 等。只读，不修改文件。
    """
    cfg = cfg if cfg is not None else {}
    path = os.path.abspath(path)
    name = os.path.basename(path)
    ext = os.path.splitext(name)[1].lower()
    res = {'path': path, 'name': name, 'ext': ext, 'exists': os.path.exists(path),
           'findings': [], 'explain': [], 'verdict': 'unknown', 'score': 0,
           'tags': [], 'note': ''}
    if not res['exists']:
        res['findings'].append({'level': 'info', 'title': '文件不存在',
                                'detail': '路径可能已经被移动或删除'})
        res['verdict_text'] = '没法判断'
        return res
    try:
        st = os.stat(path)
    except Exception as e:
        res['findings'].append({'level': 'info', 'title': '读不到文件', 'detail': str(e)})
        res['verdict_text'] = '没法判断'
        return res
    res['size'] = st.st_size
    res['mtime'] = st.st_mtime
    res['is_dir'] = os.path.isdir(path)
    if res['is_dir']:
        n = 0
        for _b, _d, files in os.walk(path):
            n += len(files)
            if n > 5000:
                break
        res['explain'].append('这是一个文件夹，里面大约有 %d 个文件。' % n)
        res['verdict'] = 'clean'
        res['verdict_text'] = '本地规则没发现问题'
        return res

    try:
        with open(path, 'rb') as fp:
            head = fp.read(64)
    except Exception as e:
        res['findings'].append({'level': 'medium', 'title': '无法读取内容',
                                'detail': str(e)})
        res['verdict_text'] = '没法判断'
        return res
    kind, kind_label = detect_type(path)
    res['kind'], res['kind_label'] = kind, kind_label
    res['size_human'] = human_size(st.st_size)
    res['sha256'] = file_sha256(path) if st.st_size <= 2 << 30 else ''
    res['explain'].append('文件大小 %s，类型是%s。' % (res['size_human'], kind_label))

    # ---- 扩展名与真实类型是否一致 ----
    fake = False
    if kind in ('pe', 'elf') and ext not in EXEC_EXT and ext not in ('.bin', '.dat', ''):
        fake = True
    if kind in ('image', 'pdf', 'video', 'media') and ext in EXEC_EXT + SCRIPT_EXT:
        fake = True
    if fake:
        res['findings'].append({
            'level': 'high', 'title': '扩展名与真实类型不符',
            'detail': '扩展名是 %s，但文件头显示它是%s——这是伪装成普通文件的可执行程序。'
                      % (ext or '（无）', kind_label)})
    parts = name.lower().split('.')
    if len(parts) >= 3 and ('.' + parts[-1]) in EXEC_EXT and parts[-2] in (
            'pdf', 'jpg', 'jpeg', 'png', 'gif', 'doc', 'docx', 'xls', 'xlsx', 'ppt',
            'pptx', 'txt', 'zip', 'rar', 'mp3', 'mp4'):
        res['findings'].append({
            'level': 'high', 'title': '双扩展名伪装',
            'detail': '文件名以「.%s」结尾，但真正的后缀是「.%s」，常见于钓鱼附件。'
                      % (parts[-2], parts[-1])})
    try:
        with open(path, 'rb') as fp:
            if EICAR in fp.read(4096):
                res['findings'].append({
                    'level': 'high', 'title': 'EICAR 测试病毒样本',
                    'detail': '这是杀毒软件行业通用的测试文件，用来验证查毒功能是否生效，'
                              '本身没有危害。'})
    except Exception:
        pass
    try:
        if kind == 'pe' and (st.st_file_attributes & 0x2):
            res['findings'].append({'level': 'medium', 'title': '可执行文件被设成隐藏',
                                    'detail': '正常软件很少把自己藏起来。'})
    except Exception:
        pass
    low_path = os.path.normcase(path)
    if kind == 'pe' or ext in EXEC_EXT:
        if any(seg in low_path for seg in ('\\temp\\', '\\downloads\\', '\\startup\\')):
            res['findings'].append({
                'level': 'medium', 'title': '可执行文件放在敏感位置',
                'detail': '它位于临时 / 下载 / 开机启动目录，这类位置的程序更可能是被顺手带进来的。'})

    # ---- 分类型解释「里面有什么」 ----
    if kind == 'pe':
        pe = parse_pe(path) if deep else None
        if pe:
            res['pe'] = pe
            bits = '64 位' if pe['is_64'] else '32 位'
            kind_word = '动态链接库' if pe['is_dll'] else '可执行程序'
            res['explain'].append(
                '这是一个 %s Windows %s，%d 个节区（%s），导入 %d 个 DLL。' %
                (bits, kind_word, len(pe['sections']),
                 '、'.join(pe['sections'][:6]) or '无', len(pe['dlls'])))
            if pe['dlls']:
                res['explain'].append('依赖：%s。' % '、'.join(pe['dlls'][:8]))
            packed = [s for s in pe['sections']
                      if s.lower() in ('upx0', 'upx1', '.themida', '.vmp0', 'petite')]
            if packed:
                res['findings'].append({
                    'level': 'medium', 'title': '程序被加壳 / 压缩',
                    'detail': '节区名 %s 说明它被加壳，真实代码被隐藏，杀毒软件更难分析。'
                              % '、'.join(packed)})
            hits, seen = [], set()
            for api in pe['apis']:
                why = SUSPECT_APIS.get(api.lower())
                if why and api.lower() not in seen:
                    seen.add(api.lower())
                    hits.append((api, why))
            if hits:
                res['findings'].append({
                    'level': 'medium', 'title': '导入了敏感的系统接口',
                    'detail': '；'.join('%s（%s）' % h for h in hits[:4])})
        if deep:
            sig, subject = authenticode_status(path)
            res['signature'] = sig
            res['signer'] = subject
            if sig == 'unsigned':
                res['findings'].append({
                    'level': 'medium', 'title': '没有数字签名',
                    'detail': '正规软件一般会带厂商签名；没有签名的程序来源要自己确认。'})
            elif sig == 'signed':
                res['explain'].append('带数字签名：%s。' % (subject or '（签名有效）'))
    elif kind == 'zip':
        zi = _zip_info(path)
        res['zip'] = zi
        if ext in ('.docx', '.xlsx', '.pptx', '.docm', '.xlsm', '.pptm', '.odt'):
            res['explain'].append('这是一个 Office 文档，内部有 %d 个部件。' % zi['count'])
            if zi['macros'] or ext in MACRO_EXT:
                res['findings'].append({
                    'level': 'medium', 'title': '文档里带宏',
                    'detail': '宏可以执行任意代码，陌生人发来的带宏文档不要启用宏。'})
        else:
            res['explain'].append(
                '这是一个压缩包，里面有 %d 个文件，解压后共 %s。' %
                (zi['count'], human_size(zi['total'])))
            for e in zi['entries'][:8]:
                res['explain'].append('· %s（%s）' % (e['name'], human_size(e['size'])))
            if zi['count'] > 8:
                res['explain'].append('…… 还有 %d 个' % (zi['count'] - 8))
        if zi['execs']:
            res['findings'].append({
                'level': 'medium', 'title': '压缩包里有可执行文件',
                'detail': '包含：%s。解压后运行前先确认来源。' % '、'.join(zi['execs'][:5])})
        if zi['traversal']:
            res['findings'].append({
                'level': 'high', 'title': '压缩包试图写到上级目录',
                'detail': '条目 %s 含「..」或绝对路径，解压时可能覆盖系统文件。'
                          % '、'.join(zi['traversal'][:3])})
    elif kind == 'pdf':
        res['explain'].append('这是一个 PDF 文档。')
        try:
            with open(path, 'rb') as fp:
                blob = fp.read(4 << 20)
            if b'/JavaScript' in blob or b'/JS' in blob:
                res['findings'].append({
                    'level': 'medium', 'title': 'PDF 内嵌 JavaScript',
                    'detail': '部分恶意 PDF 用脚本弹窗或跳转，正常文档一般不需要脚本。'})
            if b'/Launch' in blob:
                res['findings'].append({
                    'level': 'medium', 'title': 'PDF 试图启动外部程序',
                    'detail': '含有 /Launch 动作，可能拉起本机程序。'})
        except Exception:
            pass
    elif kind == 'ole':
        if ext in ('.doc', '.xls', '.ppt'):
            res['explain'].append('这是老版 Office 文档（OLE 格式），可能带宏。')
            res['findings'].append({'level': 'medium', 'title': '老版 Office 文档',
                                    'detail': '这种格式可以藏宏，陌生人发来的不要启用宏。'})
        elif ext == '.msi':
            res['explain'].append('这是 Windows 安装包（MSI）。')
        else:
            res['explain'].append('这是 OLE 复合文档。')
    elif kind == 'image':
        dims = _image_size(path, head)
        if dims:
            res['explain'].append('图片尺寸 %d × %d 像素。' % dims)
    elif kind == 'lnk':
        ln = _lnk_target(path) if deep else None
        if ln:
            res['lnk'] = ln
            res['explain'].append('这是一个快捷方式，指向：%s%s' %
                                  (ln['target'] or '（未知）',
                                   ('，参数：' + ln['args']) if ln['args'] else ''))
            if re.search(r'powershell|cmd\.exe|mshta|rundll32|regsvr32',
                         ln['target'] + ' ' + ln['args'], re.I):
                res['findings'].append({
                    'level': 'high', 'title': '快捷方式指向脚本解释器',
                    'detail': '它不是打开文档，而是启动 %s，典型的诱导点击手法。' % ln['target']})
        else:
            res['explain'].append('这是一个快捷方式，目标没能解析出来。')
    elif kind == 'text' or ext in TEXT_EXT:
        ti = _text_info(path)
        if ti:
            res['text'] = ti
            res['explain'].append('文本文件，编码 %s，共 %d 行左右。' %
                                  (ti['encoding'].upper(), ti['lines']))
            if ti['urls']:
                res['explain'].append('里面的网址：%s' % '、'.join(ti['urls'][:4]))
            if ti['preview'].strip():
                res['explain'].append('开头内容：\n' + ti['preview'])
            if ext in SCRIPT_EXT:
                try:
                    with open(path, 'r', encoding='utf-8', errors='ignore') as fp:
                        body = fp.read(200000)
                except Exception:
                    body = ''
                for pat, why in SUSPECT_SCRIPT_PATTERNS:
                    if re.search(pat, body, re.I):
                        lvl = 'high' if ('下载' in why or '编码' in why) else 'medium'
                        res['findings'].append({'level': lvl, 'title': '脚本里有可疑行为',
                                                'detail': why})
    if st.st_size == 0:
        res['findings'].append({'level': 'info', 'title': '空文件',
                                'detail': '里面什么都没有。'})

    # ---- 标注信息 ----
    try:
        tag = get_tag(path)
        res['tags'] = list(tag.get('tags') or [])
        res['note'] = tag.get('note') or ''
    except Exception:
        pass

    # ---- 结论 ----
    levels = [f['level'] for f in res['findings']]
    res['score'] = (levels.count('high') * 60 + levels.count('medium') * 25 +
                    levels.count('low') * 5)
    if 'high' in levels:
        res['verdict'] = 'danger'
    elif 'medium' in levels:
        res['verdict'] = 'suspicious'
    else:
        res['verdict'] = 'clean'
    res['verdict_text'] = {'danger': '高风险，建议不要运行',
                           'suspicious': '有可疑点，谨慎处理',
                           'clean': '本地规则没发现问题',
                           'unknown': '没法判断'}[res['verdict']]
    return res


def explain_lines(info):
    """把体检结果变成几句人话，给聊天框 / 卡片直接显示。"""
    out = ['📄 %s（%s）' % (info.get('name'), info.get('size_human', '?'))]
    out += list(info.get('explain') or [])[:6]
    for f in info.get('findings') or []:
        if f['level'] in ('high', 'medium'):
            icon = '⛔' if f['level'] == 'high' else '⚠'
            out.append('%s %s：%s' % (icon, f['title'], f['detail']))
    out.append('结论：%s' % info.get('verdict_text', ''))
    return out


# ---------------------------------------------------------------- 文件标注
PRESET_TAGS = ('重要', '待清理', '工作', '个人', '已备份', '可疑', '待确认')
TAG_COLORS = {'重要': '#E74C3C', '待清理': '#E67E22', '工作': '#2980B9',
              '个人': '#16A085', '已备份': '#7F8C8D', '可疑': '#8E44AD',
              '待确认': '#C0392B'}


def _tag_key(path):
    return os.path.normcase(os.path.abspath(path))


def load_tags():
    data = _read_json(_data_path('file_tags.json'), {})
    return data if isinstance(data, dict) else {}


def _save_tags(data):
    _write_json(_data_path('file_tags.json'), data)


def get_tag(path):
    return load_tags().get(_tag_key(path), {'path': os.path.abspath(path),
                                            'tags': [], 'note': ''})


def set_tags(path, tags, note=None):
    """整体设置某文件的标签与备注（tags 为空列表表示只改备注）。"""
    data = load_tags()
    key = _tag_key(path)
    cur = data.get(key) or {'path': os.path.abspath(path), 'tags': [], 'note': ''}
    cur['tags'] = [t for t in dict.fromkeys(tags or []) if t]
    if note is not None:
        cur['note'] = note
    cur['path'] = os.path.abspath(path)
    cur['updated'] = time.time()
    data[key] = cur
    _save_tags(data)
    return cur


def add_tag(path, tag):
    cur = get_tag(path)
    return set_tags(path, list(cur.get('tags') or []) + [tag], cur.get('note'))


def remove_tag(path, tag):
    cur = get_tag(path)
    return set_tags(path, [t for t in (cur.get('tags') or []) if t != tag],
                    cur.get('note'))


def set_note(path, note):
    cur = get_tag(path)
    return set_tags(path, cur.get('tags') or [], note)


def clear_tag(path):
    data = load_tags()
    data.pop(_tag_key(path), None)
    _save_tags(data)


def list_tagged(tag=None):
    """列出标过的文件；tag 为空则全部。"""
    out = []
    for key, v in load_tags().items():
        tags = v.get('tags') or []
        if tag and tag not in tags:
            continue
        if not tags and not (v.get('note') or '').strip():
            continue
        p = v.get('path') or key
        out.append({'path': p, 'name': os.path.basename(p), 'tags': tags,
                    'note': v.get('note') or '', 'updated': v.get('updated', 0),
                    'exists': os.path.exists(p)})
    out.sort(key=lambda x: x['updated'], reverse=True)
    return out


def prune_tags():
    """清掉已经不存在的文件的标注，返回清理条数。"""
    data = load_tags()
    gone = [k for k, v in data.items() if not os.path.exists(v.get('path') or k)]
    for k in gone:
        data.pop(k, None)
    if gone:
        _save_tags(data)
    return len(gone)


# ---------------------------------------------------------------- 备忘录
def load_memos():
    data = _read_json(_data_path('memos.json'), [])
    return data if isinstance(data, list) else []


def _save_memos(items):
    _write_json(_data_path('memos.json'), items)


def add_memo(text, remind_at=None, pinned=False):
    text = (text or '').strip()
    if not text:
        return None
    items = load_memos()
    m = {'id': '%d%04d' % (int(time.time() * 1000), len(items) % 10000),
         'text': text, 'created': time.time(), 'updated': time.time(),
         'pinned': bool(pinned), 'done': False, 'remind_at': remind_at,
         'reminded': False}
    items.insert(0, m)
    _save_memos(items)
    return m


def update_memo(memo_id, **fields):
    items = load_memos()
    for m in items:
        if m.get('id') == memo_id:
            m.update(fields)
            m['updated'] = time.time()
            _save_memos(items)
            return m
    return None


def delete_memo(memo_id):
    items = load_memos()
    left = [m for m in items if m.get('id') != memo_id]
    if len(left) != len(items):
        _save_memos(left)
        return True
    return False


def sorted_memos():
    items = load_memos()
    items.sort(key=lambda m: (not m.get('pinned'), not m.get('done'),
                              -(m.get('updated') or 0)))
    return items


def due_memos(now=None):
    """到点该提醒的备忘录。"""
    now = now or time.time()
    return [m for m in load_memos()
            if m.get('remind_at') and not m.get('reminded') and not m.get('done')
            and float(m['remind_at']) <= now]


# ---------------------------------------------------------------- 对话指令
def parse_command(text):
    """把一句中文变成文件管家的动作；听不懂返回 None。

    只解析「只读 / 打开面板 / 记一条备忘」这类安全动作；
    真正的删除必须回到界面上勾选确认，对话里不执行。
    """
    t = (text or '').strip()
    if not t:
        return None
    m = re.match(r'^(?:帮我)?(?:记一下|记一条|记下|备忘一下|备忘|留个备忘|'
                 r'提醒我|帮我记|记个)\s*[：:，,、]?\s*(.+)$', t)
    if m and m.group(1).strip():
        body = m.group(1).strip()
        remind = None
        mm = re.search(r'(\d+)\s*(分钟|小时|个小时)后', body)
        if mm:
            n = int(mm.group(1))
            remind = time.time() + n * (3600 if '时' in mm.group(2) else 60)
        return {'op': 'memo_add', 'text': body, 'remind_at': remind}
    if re.search(r'(看看|查看|列出|有哪些|打开|翻一下)\s*.{0,6}'
                 r'(备忘|备忘录|便签|笔记|待办)', t):
        return {'op': 'memo_list'}
    if re.search(r'(看看|查看|列出|有哪些|打开)\s*.{0,6}(标注|标签|标记)', t):
        return {'op': 'tag_list'}
    m = re.search(r'(?:帮我|请|麻烦)?(?:找一下|找找|找出|搜索|查找|搜一下|帮我找|帮忙找)'
                  r'\s*(?:文件)?\s*[：:]?\s*(.+)$', t)
    if m:
        body = m.group(1).strip()
        exts = re.findall(r'\b([a-z0-9]{2,5})\s*(?:文件|格式)\b', body, re.I)
        days = None
        dm = re.search(r'(最近|近|过去)\s*(\d+)\s*天', body)
        if dm:
            days = int(dm.group(2))
        min_size = _parse_size(body)
        kw = re.sub(r'^(一下|下|看看|有没有)\s*', '', body)
        kw = re.sub(r'(最近|近|过去)\s*\d+\s*天(的)?', '', kw)
        kw = re.sub(r'(大于|超过|不少于)\s*\d+(?:\.\d+)?\s*(gb|mb|kb|g|m|k|字节|b)'
                    r'(?![a-z0-9])(的)?', '', kw, flags=re.I)
        kw = re.sub(r'\b[a-z0-9]{2,5}\s*(?:文件|格式)\b', '', kw, flags=re.I)
        kw = re.sub(r'(的)?(文件|东西|资料|文档)$', '', kw)
        kw = kw.strip(' ，,。.的、')
        return {'op': 'find', 'keyword': kw, 'exts': exts, 'days': days,
                'min_size': min_size}
    if re.search(r'(清理|清一清|打扫|瘦个身|腾点空间|释放空间)', t):
        return {'op': 'clean'}
    if re.search(r'(查毒|杀毒|扫一下毒|扫描病毒)', t):
        pm = re.search(r'([a-z]:[\\/][^\s"\']+)', t, re.I)
        if pm and os.path.exists(pm.group(1)):
            return {'op': 'scan', 'path': pm.group(1)}
        return {'op': 'hub'}
    if re.search(r'(文件管家|文件管理|找文件|清理文件)', t):
        return {'op': 'hub'}
    return None

