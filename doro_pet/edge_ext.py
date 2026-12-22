# -*- coding: utf-8 -*-
"""Edge 插件安装助手（edge_ext）

Edge 的安全设计决定了：本地（未上架）插件没法真正静默安装，最后总要在
edge://extensions 点一次「加载解压缩的扩展」。这个模块把能自动的都自动掉：

- 查 Edge 的配置目录与所有用户配置（profile）
- Edge 关着时，替用户把「开发人员模式」开关写进配置（省掉一次点击）
- 校验插件到底装上没有（读 Secure Preferences 里的扩展列表）
- 校验插件能不能连上桌宠（GET http://127.0.0.1:18777/ping）

只读为主；唯一的写操作是 enable_dev_mode()，且会先备份原配置文件。
不 import PyQt5，命令行可直接单测。
"""
import json
import os
import shutil
import subprocess

import config_manager as cm

EXT_NAME = '浏览风险卫士 WebRiskGuard'
EDGE_UD = os.path.join(os.environ.get('LOCALAPPDATA') or os.path.expanduser('~'),
                       'Microsoft', 'Edge', 'User Data')


def edge_user_data():
    return EDGE_UD


def _read_json(path):
    try:
        with open(path, 'r', encoding='utf-8') as fp:
            return json.load(fp)
    except Exception:
        return None


def _write_json_atomic(path, data):
    tmp = path + '.doro_tmp'
    with open(tmp, 'w', encoding='utf-8') as fp:
        json.dump(data, fp, ensure_ascii=False, separators=(',', ':'))
    os.replace(tmp, path)


def profiles(ud=None):
    """Edge 的所有用户配置目录（Default / Profile 1 / ...）。"""
    ud = ud or EDGE_UD
    out = []
    if not os.path.isdir(ud):
        return out
    try:
        ls = _read_json(os.path.join(ud, 'Local State')) or {}
        for name in ((ls.get('profile') or {}).get('info_cache') or {}):
            p = os.path.join(ud, name)
            if os.path.isdir(p):
                out.append(p)
    except Exception:
        pass
    if not out:
        try:
            for name in sorted(os.listdir(ud)):
                p = os.path.join(ud, name)
                if os.path.isdir(p) and os.path.exists(os.path.join(p, 'Preferences')):
                    out.append(p)
        except Exception:
            pass
    return out


def edge_running():
    """Edge 是否正在运行（开着时改配置会被它退出时覆盖掉）。"""
    try:
        import psutil
        for proc in psutil.process_iter(['name']):
            if (proc.info.get('name') or '').lower() == 'msedge.exe':
                return True
        return False
    except Exception:
        pass
    try:
        r = subprocess.run(['tasklist', '/FI', 'IMAGENAME eq msedge.exe'],
                           capture_output=True, timeout=8,
                           creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        return b'msedge.exe' in (r.stdout or b'').lower()
    except Exception:
        return False


def dev_mode_on(ud=None):
    """各 profile 的「开发人员模式」是否已打开（返回已打开的 profile 列表）。"""
    on = []
    for p in profiles(ud):
        data = _read_json(os.path.join(p, 'Preferences')) or {}
        if ((data.get('extensions') or {}).get('ui') or {}).get('developer_mode') is True:
            on.append(p)
    return on


def enable_dev_mode(ud=None):
    """把各 profile 的「开发人员模式」打开。

    必须在 Edge 完全关闭时做，否则退出时会被浏览器覆盖回去。
    返回 ([(profile, 'on'|'already')], [(profile, 错误)])。
    """
    changed, errors = [], []
    for p in profiles(ud):
        pref = os.path.join(p, 'Preferences')
        try:
            data = _read_json(pref)
            if not isinstance(data, dict):
                raise ValueError('配置文件读不出来（可能 Edge 正在运行）')
            ui = data.setdefault('extensions', {}).setdefault('ui', {})
            if ui.get('developer_mode') is True:
                changed.append((p, 'already'))
                continue
            backup = pref + '.doro_bak'
            if not os.path.exists(backup):
                shutil.copy2(pref, backup)
            ui['developer_mode'] = True
            _write_json_atomic(pref, data)
            changed.append((p, 'on'))
        except Exception as e:                     # noqa: BLE001
            errors.append((p, str(e)))
    return changed, errors


def find_installed(ext_dir=None, ud=None):
    """在 Edge 里找我们的插件。找到返回 dict，找不到返回 None。

    匹配方式：扩展路径等于插件目录，或扩展名等于 WebRiskGuard。
    """
    ext_dir = ext_dir or cm.EXTENSION_DST
    try:
        want = os.path.normcase(os.path.abspath(ext_dir))
    except Exception:
        want = ''
    for p in profiles(ud):
        data = _read_json(os.path.join(p, 'Secure Preferences')) or {}
        settings = ((data.get('extensions') or {}).get('settings') or {})
        if not isinstance(settings, dict):
            continue
        for ext_id, info in settings.items():
            if not isinstance(info, dict):
                continue
            manifest = info.get('manifest') or {}
            raw_path = info.get('path') or ''
            try:
                path = os.path.normcase(os.path.abspath(raw_path)) if raw_path else ''
            except Exception:
                path = ''
            if (path and path == want) or manifest.get('name') == EXT_NAME:
                return {'profile': os.path.basename(p), 'id': ext_id,
                        'version': manifest.get('version', ''),
                        'enabled': info.get('state', 1) == 1,
                        'path': raw_path,
                        'from_webstore': bool(info.get('from_webstore'))}
    return None


def plugin_link_ok(port=18777, timeout=2.0):
    """插件能不能连上桌宠（桌宠的 /ping 探活）。"""
    try:
        import requests
        r = requests.get('http://127.0.0.1:%d/ping' % int(port), timeout=timeout)
        return r.status_code == 200
    except Exception:
        return False


def install_state(ext_dir=None, ud=None, port=18777):
    """一次性给出安装状态 + 一句人话建议。"""
    ext_dir = ext_dir or cm.EXTENSION_DST
    copied = os.path.exists(os.path.join(ext_dir, 'manifest.json'))
    found = find_installed(ext_dir, ud)
    st = {'copied': copied, 'edge_running': edge_running(),
          'dev_mode': bool(dev_mode_on(ud)), 'installed': bool(found),
          'enabled': bool(found and found.get('enabled')),
          'id': (found or {}).get('id', ''), 'version': (found or {}).get('version', ''),
          'profile': (found or {}).get('profile', ''),
          'link_ok': plugin_link_ok(port), 'hint': ''}
    if not copied:
        st['hint'] = '插件还没复制到本机，先点「一键安装到 Edge」。'
    elif not found:
        st['hint'] = ('还没在 Edge 里加载：打开 edge://extensions → 点「加载解压缩的扩展」→ '
                      'Ctrl+V 粘贴路径回车。')
    elif not st['enabled']:
        st['hint'] = '插件已加载但被停用了，在 edge://extensions 里打开它的开关。'
    elif not st['link_ok']:
        st['hint'] = ('插件已装好，但连不上桌宠：确认 Doro 正在运行（托盘有图标）。')
    else:
        st['hint'] = '插件装好了，也能连上 Doro，刷新网页就会开始扫描。'
    return st

