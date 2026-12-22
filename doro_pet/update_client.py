# -*- coding: utf-8 -*-
"""联网更新客户端（v2.9.6）：纯逻辑，不依赖 PyQt。

v2.9.6 起支持多人发布：更新源可以是
  1) 单份清单（旧格式，完全兼容）；
  2) 跳板：合法清单 + "redirect": "<另一个更新源 URL>"（旧客户端忽略该字段）；
  3) 索引：{"index": ["<清单URL>", ...]}，取 version_code 最大的合法清单。
跳转最多 3 跳、索引最多 16 份清单，防成环；跳板目标不可用时回退到跳板自身清单。

设计原则（安全优先）：
- 更新源默认只允许 HTTPS；http 仅允许本机回环（现场/局域网演示用）。
- file:// 只在显式 allow_file=True 时允许，供离线自动化测试用，UI 永不开放。
- 只下载并校验 SHA256 的新版 exe，绝不执行下载内容；不装驱动、不改注册表。
- 下载落盘在 %APPDATA%\\DoroPet\\updates\\DoroPet.exe.new，
  下次启动时原子替换程序目录的 DoroPet.exe，并保留 .bak 供一键回滚。
- 任何失败都不影响桌宠原有功能：调用方只把 error 显示出来即可。

清单格式（UTF-8 JSON，示例见发布包 update_manifest.example.json）：
{
  "version": "2.8", "version_code": 280, "released": "2026-12-08",
  "notes": "新增联网更新",
  "exe_url": "https://example.com/DoroPet_v2.8.exe",
  "sha256": "64位十六进制", "size": 11469916,
  "min_version_code": 0
}
"""
import hashlib
import json
import os
import re as _re
import shutil
import sys
import tempfile
import time
import urllib.parse
import urllib.request

CURRENT_VERSION = '2.9.9'
CURRENT_CODE = 299
APP_EXE = 'DoroPet.exe'
MANIFEST_MAX = 1024 * 1024          # 清单最大 1 MB
EXE_MAX = 300 * 1024 * 1024         # 新版 exe 最大 300 MB
MAX_REDIRECTS = 3                   # redirect 跳板最多跟随 3 跳
MAX_MANIFESTS = 16                  # 索引里最多检查 16 份成员清单
UA = 'DoroPet-Updater/2.8 (+https://example.com/doropet)'
_SHA_RE = _re.compile(r'^[0-9a-fA-F]{64}$')


class UpdateError(Exception):
    """所有可预期失败都转成这个异常，调用方只负责展示。"""


def app_dir():
    return os.path.join(os.environ.get('APPDATA') or os.path.expanduser('~'), 'DoroPet')


def updates_dir():
    return os.path.join(app_dir(), 'updates')


def base_dir():
    """程序所在目录。源码运行时就是源码目录；打包后是 exe 所在目录。"""
    if getattr(sys, 'frozen', False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


def parse_version(text):
    """'v2.8.1' / '2.8' -> (2, 8, 1)，解析不了返回 (0,)。"""
    parts = _re.findall(r'\d+', str(text or ''))
    return tuple(int(x) for x in parts[:4]) if parts else (0,)


def check_url_allowed(url, allow_file=False):
    """URL 白名单：https 任意；http 仅本机；file 仅测试显式开启。"""
    u = urllib.parse.urlsplit(str(url or '').strip())
    scheme = u.scheme.lower()
    if scheme == 'https':
        return u.geturl()
    if scheme == 'http' and (u.hostname or '').lower() in ('127.0.0.1', 'localhost', '::1'):
        return u.geturl()
    if scheme == 'file' and allow_file:
        return u.geturl()
    raise UpdateError('更新源必须是 HTTPS 地址（本机测试可用 http://127.0.0.1）')


def hash_file(path, chunk=1024 * 1024):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        while True:
            b = f.read(chunk)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def validate_manifest(m):
    """校验清单结构，返回规范化后的字典；缺字段/字段类型不对直接报错。"""
    if not isinstance(m, dict):
        raise UpdateError('更新清单不是 JSON 对象')
    code = m.get('version_code')
    if isinstance(code, bool) or not isinstance(code, int) or code <= 0:
        raise UpdateError('更新清单缺少合法的 version_code')
    url = str(m.get('exe_url') or '').strip()
    if not url:
        raise UpdateError('更新清单缺少 exe_url')
    digest = str(m.get('sha256') or '').strip().lower()
    if not _SHA_RE.match(digest):
        raise UpdateError('更新清单的 sha256 不是 64 位十六进制')
    size = m.get('size', 0)
    if isinstance(size, bool) or not isinstance(size, int) or size < 0:
        raise UpdateError('更新清单的 size 非法')
    if size > EXE_MAX:
        raise UpdateError('更新包超过 %d MB 上限' % (EXE_MAX // 1024 // 1024))
    min_code = m.get('min_version_code', 0)
    if isinstance(min_code, bool) or not isinstance(min_code, int) or min_code < 0:
        raise UpdateError('更新清单的 min_version_code 非法')
    return {
        'version': str(m.get('version') or '').strip() or str(code),
        'version_code': code,
        'released': str(m.get('released') or '').strip(),
        'notes': str(m.get('notes') or '').strip(),
        'exe_url': url,
        'sha256': digest,
        'size': size,
        'min_version_code': min_code,
    }


def _open(url, timeout):
    req = urllib.request.Request(url, headers={'User-Agent': UA, 'Accept': 'application/json,*/*'})
    return urllib.request.urlopen(req, timeout=timeout)


def _fetch_json(url, timeout, allow_file):
    """拉一份 JSON 文档（普通清单 / 跳板 / 索引），返回 (文档, 最终 URL)。"""
    url = check_url_allowed(url, allow_file)
    try:
        with _open(url, timeout) as resp:
            check_url_allowed(resp.geturl(), allow_file)
            raw = resp.read(MANIFEST_MAX + 1)
    except UpdateError:
        raise
    except Exception as e:
        raise UpdateError('连接更新源失败：%s' % str(e)[:120])
    if len(raw) > MANIFEST_MAX:
        raise UpdateError('更新清单超过 1 MB，拒绝解析')
    try:
        return json.loads(raw.decode('utf-8-sig')), url
    except Exception:
        raise UpdateError('更新清单不是合法 UTF-8 JSON')


def _index_urls(doc):
    """从索引文档里取成员清单 URL，支持 {"index":[...]} / {"manifests":[...]}。"""
    if not isinstance(doc, dict):
        return []
    items = doc.get('index', doc.get('manifests'))
    if not isinstance(items, list):
        return []
    out = []
    for it in items:
        u = it if isinstance(it, str) else (it.get('url') if isinstance(it, dict) else None)
        if isinstance(u, str) and u.strip():
            out.append(u.strip())
    return out[:MAX_MANIFESTS]


def _fail(msg, meta):
    """把已收集的 warnings / mode 挂到异常上，避免失败时诊断信息丢失。"""
    e = UpdateError(msg)
    e.warnings = list(meta.get('warnings', []))
    e.mode = meta.get('mode', 'single')
    return e


def resolve_manifest(url, timeout=15, allow_file=False):
    """解析更新源，支持 redirect 跳板与 index 多清单择优，返回 (清单, 元信息)。

    完全兼容旧的单清单格式。跳板允许「合法清单 + redirect」并存：旧客户端忽略
    redirect 仍可升级，新客户端跟随跳转。跳转目标不可用时回退到跳板自身清单，
    保证任何失败都不影响原有功能。
    """
    meta = {'source_url': str(url or ''), 'redirects': 0,
            'candidates': [], 'warnings': [], 'mode': 'single'}
    seen = set()
    cur = str(url or '').strip()
    fallback = None
    for _ in range(MAX_REDIRECTS + 1):
        if not cur or cur in seen:
            meta['warnings'].append('更新源跳转成环，已停止')
            break
        seen.add(cur)
        try:
            doc, final_url = _fetch_json(cur, timeout, allow_file)
        except UpdateError as e:
            meta['warnings'].append('读取更新源失败：%s' % str(e)[:80])
            break

        red = doc.get('redirect') if isinstance(doc, dict) else None
        if isinstance(red, str) and red.strip():
            meta['mode'] = 'redirect'
            try:
                nxt = check_url_allowed(red.strip(), allow_file)
            except UpdateError:
                meta['warnings'].append('redirect 地址不合法，已忽略')
                meta['mode'] = 'redirect-ignored'
            else:
                try:
                    fallback = validate_manifest(doc)
                except UpdateError:
                    pass
                if meta['redirects'] >= MAX_REDIRECTS:
                    meta['warnings'].append('跳转次数超限，已停止')
                    break
                meta['redirects'] += 1
                cur = nxt
                continue

        urls = _index_urls(doc)
        if urls:
            meta['mode'] = 'index'
            found = []
            for u in urls:
                try:
                    sub, _ = _fetch_json(u, timeout, allow_file)
                    found.append(validate_manifest(sub))
                except Exception as e:
                    meta['warnings'].append('清单不可用：%s' % str(e)[:80])
            meta['candidates'] = [{'version_code': m['version_code'],
                                   'exe_url': m['exe_url']} for m in found]
            if found:
                best = max(found, key=lambda m: (m['version_code'], m['exe_url']))
                meta['selected_url'] = best['exe_url']
                return best, meta
            meta['warnings'].append('索引内没有可用清单')
            break

        m = validate_manifest(doc)
        meta.setdefault('manifest_url', final_url)
        return m, meta

    if fallback is not None:
        meta['warnings'].append('已回退到跳板清单')
        meta['mode'] = 'redirect-fallback'
        return fallback, meta
    msg = meta['warnings'][-1] if meta['warnings'] else '更新源没有可用的版本清单'
    raise _fail(msg, meta)


def fetch_manifest(url, timeout=15, allow_file=False, with_meta=False):
    """拉取并校验清单。网络/解析/校验失败统一抛 UpdateError。"""
    m, meta = resolve_manifest(url, timeout=timeout, allow_file=allow_file)
    return (m, meta) if with_meta else m


def check(url, current_code=CURRENT_CODE, timeout=15, allow_file=False):
    """检查是否有新版。永远不抛异常，结果里带 ok / available / error。"""
    out = {'ok': False, 'available': False, 'current_code': current_code,
           'current_version': CURRENT_VERSION, 'error': '',
           'source_url': str(url or ''), 'mode': 'single',
           'candidates': [], 'warnings': []}
    if not str(url or '').strip():
        out['error'] = '还没设置更新源地址'
        return out
    try:
        m, meta = resolve_manifest(url, timeout=timeout, allow_file=allow_file)
    except Exception as e:
        out['error'] = str(e)
        out['warnings'] = list(getattr(e, 'warnings', []))
        out['mode'] = getattr(e, 'mode', out['mode'])
        return out
    out.update(m)
    out['source_url'] = meta.get('source_url', '')
    out['mode'] = meta.get('mode', 'single')
    out['candidates'] = meta.get('candidates', [])
    out['warnings'] = meta.get('warnings', [])
    out['ok'] = True
    out['available'] = (m['version_code'] > current_code
                        and current_code >= m['min_version_code'])
    return out


def download(url, sha256, size=0, dest_dir=None, progress=None, cancel=None,
             timeout=60, allow_file=False):
    """下载新版 exe 并校验 SHA256，暂存为 DoroPet.exe.new。返回暂存路径。

    progress(下载字节数, 总字节数)；cancel() 返回 True 时中止并清理。
    """
    url = check_url_allowed(url, allow_file)
    digest = str(sha256 or '').strip().lower()
    if not _SHA_RE.match(digest):
        raise UpdateError('缺少合法的 sha256，拒绝下载')
    d = dest_dir or updates_dir()
    try:
        os.makedirs(d, exist_ok=True)
    except OSError as e:
        raise UpdateError('无法创建更新目录：%s' % str(e)[:100])
    fd, tmp = tempfile.mkstemp(prefix='doropet_dl_', suffix='.part', dir=d)
    os.close(fd)
    done = 0
    try:
        with _open(url, timeout) as resp:
            check_url_allowed(resp.geturl(), allow_file)
            total = int(resp.headers.get('Content-Length') or size or 0)
            if total > EXE_MAX:
                raise UpdateError('更新包超过 %d MB 上限' % (EXE_MAX // 1024 // 1024))
            h = hashlib.sha256()
            with open(tmp, 'wb') as f:
                while True:
                    if cancel and cancel():
                        raise UpdateError('下载已取消')
                    chunk = resp.read(256 * 1024)
                    if not chunk:
                        break
                    done += len(chunk)
                    if done > EXE_MAX:
                        raise UpdateError('更新包超过 %d MB 上限' % (EXE_MAX // 1024 // 1024))
                    h.update(chunk)
                    f.write(chunk)
                    if progress:
                        try:
                            progress(done, total)
                        except Exception:
                            pass
        if done == 0:
            raise UpdateError('下载内容为空')
        if size and done != size:
            raise UpdateError('更新包大小不符：期望 %d，实际 %d' % (size, done))
        if h.hexdigest() != digest:
            raise UpdateError('SHA256 校验失败，已丢弃下载内容')
        staged = os.path.join(d, APP_EXE + '.new')
        meta = os.path.join(d, APP_EXE + '.new.json')
        os.replace(tmp, staged)
        with open(meta, 'w', encoding='utf-8') as f:
            json.dump({'sha256': digest, 'size': done, 'staged_at': time.time()}, f)
        return staged
    except Exception:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def pending(base_dir=None, app_dir=None):
    """检查是否有已下载、校验通过的待安装更新。"""
    base = base_dir or globals()['base_dir']()
    d = app_dir or globals()['app_dir']()
    staged = os.path.join(d, 'updates', APP_EXE + '.new')
    meta = os.path.join(d, 'updates', APP_EXE + '.new.json')
    if not (os.path.isfile(staged) and os.path.isfile(meta)):
        return None
    try:
        info = json.load(open(meta, encoding='utf-8'))
        digest = str(info.get('sha256') or '').lower()
        if not _SHA_RE.match(digest) or hash_file(staged) != digest:
            return None
        return {'path': staged, 'sha256': digest, 'size': int(info.get('size') or 0),
                'target': os.path.join(base, APP_EXE)}
    except Exception:
        return None


def apply_pending(base_dir=None, app_dir=None):
    """下次启动时替换 exe。成功返回 {'ok': True, ...}，失败自动回滚。"""
    p = pending(base_dir=base_dir, app_dir=app_dir)
    if not p:
        return {'ok': False, 'msg': '没有待安装的更新'}
    base = base_dir or globals()['base_dir']()
    exe, staged = p['target'], p['path']
    if not os.path.isfile(exe):
        return {'ok': False, 'msg': '找不到当前程序，未替换'}
    backup = exe + '.bak'
    backup_meta = exe + '.bak.json'
    old_digest = hash_file(exe)
    try:
        os.replace(backup, backup + '.old') if os.path.exists(backup) else None
        os.rename(exe, backup)              # 运行中的 exe 可以改名，但覆盖不行
        shutil.copy2(staged, exe)
        if hash_file(exe) != p['sha256']:
            raise UpdateError('替换后校验失败')
        with open(backup_meta, 'w', encoding='utf-8') as f:
            json.dump({'sha256': old_digest,
                       'size': os.path.getsize(backup),
                       'backup_at': time.time()}, f)
        os.remove(staged)
        try:
            os.remove(os.path.join(app_dir or globals()['app_dir'](),
                                   'updates', APP_EXE + '.new.json'))
        except OSError:
            pass
        try:
            os.remove(backup + '.old')
        except OSError:
            pass
        return {'ok': True, 'msg': '新版已启用', 'backup': backup}
    except Exception as e:
        try:
            if not os.path.exists(exe) and os.path.exists(backup):
                os.rename(backup, exe)
        except OSError:
            pass
        return {'ok': False, 'msg': '安装失败，已保留旧版：%s' % str(e)[:120]}


def can_rollback(base_dir=None):
    base = base_dir or globals()['base_dir']()
    exe = os.path.join(base, APP_EXE)
    bak = exe + '.bak'
    meta = exe + '.bak.json'
    if not (os.path.isfile(bak) and os.path.isfile(meta)):
        return False
    try:
        info = json.load(open(meta, encoding='utf-8'))
        return hash_file(bak) == str(info.get('sha256') or '').lower()
    except Exception:
        return False


def rollback(base_dir=None):
    """把 .bak 换回来；只在备份哈希匹配时执行。"""
    base = base_dir or globals()['base_dir']()
    if not can_rollback(base):
        return {'ok': False, 'msg': '没有可用的备份'}
    exe, bak = os.path.join(base, APP_EXE), os.path.join(base, APP_EXE + '.bak')
    failed = exe + '.failed'
    try:
        if os.path.exists(failed):
            os.remove(failed)
        if os.path.exists(exe):
            os.rename(exe, failed)
        os.rename(bak, exe)
        return {'ok': True, 'msg': '已回滚到上一版本'}
    except Exception as e:
        try:
            if not os.path.exists(exe) and os.path.exists(failed):
                os.rename(failed, exe)
        except OSError:
            pass
        return {'ok': False, 'msg': '回滚失败：%s' % str(e)[:120]}


def format_size(n):
    n = int(n or 0)
    return '%.1f MB' % (n / 1024.0 / 1024.0) if n >= 1024 * 1024 else '%d KB' % (n // 1024)
