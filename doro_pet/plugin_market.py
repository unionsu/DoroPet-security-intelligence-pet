# -*- coding: utf-8 -*-
"""Doro 插件市场（核心逻辑，不依赖 PyQt5，方便单测）

职责
----
- 读取插件目录：内置 ``market/index.json``，可选在线刷新最新目录
- 记录本机已装插件：``%APPDATA%\\DoroPet\\plugins_state.json``
- 安装 / 卸载 / 状态检查：按插件类型分发给对应的安装器
- 目录校验与版本比较

目前支持的插件类型
------------------
- ``edge_extension``：随主程序打包的浏览器扩展（如 浏览风险卫士 WebRiskGuard）
- ``builtin``：主程序内置功能，只做展示，不涉及安装

安全约定
--------
- ``edge_extension`` 只安装**随主程序打包**的插件源码，不执行远程目录给出的
  任意下载地址 / 命令——远程目录只能决定「展示哪些条目」，不能绕开安装器。
- 以后新增「下载型」插件类型时，必须校验目录里的 ``sha256`` 再落盘。
"""
import hashlib
import json
import os
import shutil
import time
import urllib.request

import config_manager as cm

SUPPORTED_TYPES = ('edge_extension', 'builtin')
DEFAULT_MARKET_URL = ('https://raw.githubusercontent.com/unionsu/'
                      'doropet-updates/main/market/index.json')
STATE_FILE = 'plugins_state.json'
CATALOG_FILE = 'index.json'


class MarketError(Exception):
    """插件目录读取 / 校验失败"""


# ------------------------------------------------------------------ 目录
def market_dir():
    return os.path.join(cm.RES, 'market')


def catalog_path():
    return os.path.join(market_dir(), CATALOG_FILE)


def state_path():
    return os.path.join(cm.APP_DIR, STATE_FILE)


def _norm_entry(raw):
    """把目录里的一条插件记录整理成统一结构；不合格返回 None。"""
    if not isinstance(raw, dict):
        return None
    pid = str(raw.get('id') or '').strip()
    name = str(raw.get('name') or '').strip()
    typ = str(raw.get('type') or '').strip()
    if not pid or not name or typ not in SUPPORTED_TYPES:
        return None
    tags = raw.get('tags')
    tags = [str(t) for t in tags if str(t).strip()] if isinstance(tags, list) else []
    changelog = raw.get('changelog')
    changelog = changelog if isinstance(changelog, list) else []
    try:
        size = int(raw.get('size') or 0)
    except Exception:
        size = 0
    return {
        'id': pid,
        'name': name,
        'type': typ,
        'icon': str(raw.get('icon') or '🧩'),
        'version': str(raw.get('version') or ''),
        'summary': str(raw.get('summary') or ''),
        'description': str(raw.get('description') or ''),
        'author': str(raw.get('author') or ''),
        'tags': tags,
        'risk': str(raw.get('risk') or ''),
        'permissions': raw.get('permissions') if isinstance(raw.get('permissions'), list) else [],
        'requirements': str(raw.get('requirements') or ''),
        'size': size,
        'changelog': changelog,
    }


def normalize_catalog(data):
    """校验目录 JSON，返回 (插件列表, 被跳过的无效条目数)。格式不对抛 MarketError。"""
    if not isinstance(data, dict):
        raise MarketError('插件目录格式不对（顶层必须是对象）')
    if int(data.get('schema') or 0) != 1:
        raise MarketError('不支持的插件目录版本：%r' % (data.get('schema'),))
    raw_list = data.get('plugins')
    if not isinstance(raw_list, list):
        raise MarketError('插件目录缺少 plugins 列表')
    out, seen, skipped = [], set(), 0
    for raw in raw_list:
        e = _norm_entry(raw)
        if e is None or e['id'] in seen:
            skipped += 1
            continue
        seen.add(e['id'])
        out.append(e)
    return out, skipped


def load_bundled_catalog():
    """读随程序打包的内置目录。"""
    path = catalog_path()
    try:
        with open(path, 'r', encoding='utf-8') as fp:
            data = json.load(fp)
    except FileNotFoundError:
        raise MarketError('缺少内置插件目录：%s' % path)
    except Exception as e:
        raise MarketError('内置插件目录读不出来：%s' % e)
    return normalize_catalog(data)[0]


def _check_url(url):
    low = (url or '').strip().lower()
    if low.startswith('https://'):
        return url.strip()
    # 只额外允许本机回环，方便测试 / 本地镜像
    for prefix in ('http://127.0.0.1', 'http://localhost'):
        if low.startswith(prefix):
            return url.strip()
    raise MarketError('插件目录地址必须是 HTTPS')


def fetch_catalog(url=None, timeout=6, max_bytes=512 * 1024):
    """从在线目录拉取并校验；失败抛 MarketError。"""
    url = _check_url(url or DEFAULT_MARKET_URL)
    req = urllib.request.Request(url, headers={
        'User-Agent': 'DoroPet-PluginMarket/1.0',
        'Accept': 'application/json'})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read(max_bytes + 1)
    except Exception as e:
        raise MarketError('下载插件目录失败：%s' % str(e)[:120])
    if len(raw) > max_bytes:
        raise MarketError('插件目录文件过大')
    try:
        data = json.loads(raw.decode('utf-8'))
    except Exception:
        raise MarketError('在线插件目录不是合法 JSON')
    return normalize_catalog(data)[0]


def catalog_url(cfg=None):
    env = (os.environ.get('DOROPET_MARKET_URL') or '').strip()
    if env:
        return env
    cfg = cfg or {}
    url = (cfg.get('market_url') or '').strip()
    return url or DEFAULT_MARKET_URL


# ------------------------------------------------------------------ 本机安装状态
def load_state():
    """返回 {'schema':1, 'installed': {plugin_id: {...}}}；坏文件按空处理。"""
    try:
        with open(state_path(), 'r', encoding='utf-8') as fp:
            data = json.load(fp)
        inst = data.get('installed') if isinstance(data, dict) else None
        if not isinstance(inst, dict):
            inst = {}
    except Exception:
        inst = {}
    return {'schema': 1, 'installed': inst}


def save_state(state):
    os.makedirs(cm.APP_DIR, exist_ok=True)
    path = state_path()
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as fp:
        json.dump(state, fp, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def mark_installed(pid, version=''):
    """记一笔「本机装过这个插件」。失败不抛异常，返回是否写成功。"""
    try:
        st = load_state()
        st['installed'][pid] = {'version': str(version or ''),
                                'installed_at': int(time.time())}
        save_state(st)
        return True
    except Exception:
        return False


def mark_uninstalled(pid):
    try:
        st = load_state()
        if pid in st['installed']:
            st['installed'].pop(pid, None)
            save_state(st)
        return True
    except Exception:
        return False


# ------------------------------------------------------------------ 状态 / 版本
def version_tuple(v):
    parts = []
    for seg in str(v or '').replace('-', '.').split('.'):
        num = ''
        for ch in seg:
            if ch.isdigit():
                num += ch
            else:
                break
        parts.append(int(num) if num else 0)
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts[:3])


def has_update(installed_version, catalog_version):
    try:
        return version_tuple(catalog_version) > version_tuple(installed_version)
    except Exception:
        return False


def size_text(n):
    try:
        n = int(n or 0)
    except Exception:
        return '-'
    if n <= 0:
        return '-'
    if n < 1024:
        return '%d B' % n
    if n < 1024 * 1024:
        return '%.0f KB' % (n / 1024.0)
    return '%.1f MB' % (n / 1024.0 / 1024.0)


def plugin_status(entry, port=18777, edge_state=None):
    """返回插件当前状态。

    state: builtin / not_installed / copied(已复制待浏览器加载) /
           disabled(已加载但停用) / no_link(已装但连不上桌宠) / ready / unknown
    """
    typ = entry.get('type')
    if typ == 'builtin':
        return {'state': 'builtin', 'installed': True, 'ready': True,
                'detail': '已内置在 Doro 主程序中，无需安装。'}
    if typ == 'edge_extension':
        st = edge_state
        if st is None:
            try:
                import edge_ext
                st = edge_ext.install_state(port=int(port or 18777))
            except Exception as e:                       # noqa: BLE001
                return {'state': 'unknown', 'installed': False, 'ready': False,
                        'detail': '检查失败：%s' % str(e)[:120]}
        copied = bool(st.get('copied'))
        if not copied:
            state = 'not_installed'
        elif not st.get('installed'):
            state = 'copied'
        elif not st.get('enabled'):
            state = 'disabled'
        elif not st.get('link_ok'):
            state = 'no_link'
        else:
            state = 'ready'
        return {'state': state, 'installed': copied, 'ready': state == 'ready',
                'loaded': bool(st.get('installed')),
                'enabled': bool(st.get('enabled')),
                'link_ok': bool(st.get('link_ok')),
                'dev_mode': bool(st.get('dev_mode')),
                'id': st.get('id', ''), 'version': st.get('version', ''),
                'profile': st.get('profile', ''),
                'edge_running': bool(st.get('edge_running')),
                'detail': st.get('hint', '')}
    return {'state': 'unknown', 'installed': False, 'ready': False,
            'detail': '不认识的插件类型：%s' % typ}


STATE_LABELS = {
    'builtin': '内置',
    'not_installed': '可安装',
    'copied': '待浏览器加载',
    'disabled': '已停用',
    'no_link': '已装 · 未连通',
    'ready': '已就绪',
    'unknown': '状态未知',
}


# ------------------------------------------------------------------ 安装 / 卸载
def _install_edge_extension(entry, target_dir=None, src_dir=None):
    src = src_dir or cm.EXTENSION_SRC
    dst = target_dir or cm.EXTENSION_DST
    if not os.path.exists(os.path.join(src, 'manifest.json')):
        return {'ok': False, 'message': '内置插件目录缺失，请检查安装包是否完整', 'path': ''}
    try:
        parent = os.path.dirname(os.path.abspath(dst))
        if parent:
            os.makedirs(parent, exist_ok=True)
        if os.path.isdir(dst):
            shutil.rmtree(dst, ignore_errors=True)
        shutil.copytree(src, dst)
        cm.sync_extension_token(dst)       # 把本机 HTTP 令牌写进插件副本
    except Exception as e:                 # noqa: BLE001
        return {'ok': False, 'message': '复制失败：%s' % e, 'path': dst}
    mark_installed(entry['id'], entry.get('version', ''))
    return {'ok': True, 'message': '插件已复制到本机', 'path': dst}


def install(entry, target_dir=None, src_dir=None):
    """安装一个插件。返回 {'ok', 'message', 'path'}。"""
    typ = entry.get('type')
    if typ == 'builtin':
        return {'ok': True, 'message': '内置功能随主程序提供，无需安装。', 'path': ''}
    if typ == 'edge_extension':
        return _install_edge_extension(entry, target_dir=target_dir, src_dir=src_dir)
    return {'ok': False, 'message': '暂不支持安装这种类型的插件：%s' % typ, 'path': ''}


def uninstall(entry, target_dir=None):
    """卸载：删本机插件副本 + 清状态。浏览器里已加载的需要用户在扩展页点移除。"""
    typ = entry.get('type')
    if typ == 'builtin':
        return {'ok': False, 'removed': False,
                'message': '内置功能随主程序提供，不能在插件市场卸载。'}
    if typ != 'edge_extension':
        return {'ok': False, 'removed': False,
                'message': '暂不支持卸载这种类型的插件：%s' % typ}
    dst = target_dir or cm.EXTENSION_DST
    removed = False
    try:
        if os.path.isdir(dst):
            # 只删确认是插件副本的目录，避免路径指错时误删别的东西
            if not os.path.exists(os.path.join(dst, 'manifest.json')):
                return {'ok': False, 'removed': False,
                        'message': '目标目录里没有插件清单，已取消删除：%s' % dst}
            shutil.rmtree(dst, ignore_errors=True)
            removed = not os.path.exists(dst)
    except Exception as e:                 # noqa: BLE001
        return {'ok': False, 'removed': False, 'message': '移除失败：%s' % e}
    mark_uninstalled(entry['id'])
    return {'ok': True, 'removed': removed,
            'message': '已移除本机的插件文件；浏览器里已加载的，'
                       '请到 edge://extensions 里点「移除」把它清掉。'}


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, 'rb') as fp:
        for chunk in iter(lambda: fp.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def verify_sha256(path, expected):
    """给以后「下载型」插件用：校验文件哈希，返回 bool。"""
    want = (expected or '').strip().lower()
    if not want or not os.path.isfile(path):
        return False
    return sha256_file(path).lower() == want
