# -*- coding: utf-8 -*-
"""运行环境自检 + 一键修复

发布给别人最怕"少个文件就打不开"。这里把常见缺件都查一遍：
能自动补的（插件、配置、端口、失效模型路径）静默补好；
补不了的（没装浏览器、缺语音引擎、缺麦克风权限）给出可操作的指引。
纯逻辑模块，不依赖 Qt，方便单独跑。
"""
import json
import os
import shutil
import socket
import time

import config_manager as cm

OK, WARN, FAIL, INFO = 'ok', 'warn', 'fail', 'info'


def _item(id_, name, status, detail, fix=None):
    return {'id': id_, 'name': name, 'status': status,
            'detail': detail, 'fix': fix}


def _config_ok():
    p = cm.CONFIG_PATH
    if not os.path.exists(p):
        return True, '尚未生成，保存设置时会自动创建'
    try:
        d = json.load(open(p, encoding='utf-8'))
        return (isinstance(d, dict), '配置文件格式正常' if isinstance(d, dict)
                else '配置内容不是对象，需要重建')
    except Exception as e:
        return False, f'配置已损坏：{e}'


def _config_writable():
    try:
        os.makedirs(cm.APP_DIR, exist_ok=True)
        p = os.path.join(cm.APP_DIR, '.write_test')
        with open(p, 'w', encoding='utf-8') as f:
            f.write('ok')
        os.unlink(p)
        return True, '用户配置目录可写：' + cm.APP_DIR
    except Exception as e:
        return False, f'配置目录不可写：{e}'


def _whisper_paths():
    if cm.FROZEN:
        exe = os.path.join(cm.BASE, 'DoroWhisper', 'DoroWhisper.exe')
        model = os.path.join(cm.RES, 'models', 'faster-whisper-small')
    else:
        exe = os.path.join(cm.BASE, 'DoroWhisper', 'DoroWhisper.exe')
        model = os.path.join(cm.BASE, 'models', 'faster-whisper-small')
    return exe, model


def _whisper_engine():
    exe, _ = _whisper_paths()
    if os.path.exists(exe):
        return True, '语音识别引擎存在（DoroWhisper.exe）'
    if not cm.FROZEN and os.path.exists(os.path.join(cm.BASE, 'whisper_worker.py')):
        return True, '开发模式：语音识别走本地 whisper_worker.py'
    return False, '找不到 DoroWhisper.exe，语音提问不可用；请重新解压完整安装包'


def _whisper_model():
    _, model = _whisper_paths()
    if os.path.isdir(model):
        files = os.listdir(model)
        if any(f.endswith(('.bin', '.onnx', '.safetensors')) for f in files):
            return True, f'离线语音模型齐全（约 460MB，位于 {model}）'
        return False, '语音模型目录存在但缺少权重文件，请重新解压安装包'
    return False, '缺语音模型目录，语音提问不可用；请重新解压完整安装包'


def _port_free(port):
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(0.3)
    try:
        r = s.connect_ex(('127.0.0.1', int(port)))
    finally:
        s.close()
    return r != 0


def _is_our_port(port):
    """端口上有东西时，判断是不是另一只 Doro（/ping 返回 doro-alive）"""
    try:
        import requests
        r = requests.get(f'http://127.0.0.1:{port}/ping', timeout=0.4)
        return 'doro-alive' in r.text
    except Exception:
        return False


def _alert_port(cfg):
    p = int(cfg.get('alert_port', 18777))
    if _port_free(p):
        return True, f'告警端口 {p} 空闲', None
    if _is_our_port(p):
        return True, f'告警端口 {p} 由本程序占用（正常）', None
    return False, f'端口 {p} 被其它程序占用，插件将无法推送告警', 'port'


def _browser():
    found = []
    for name, rel in (
        ('Edge', r'Microsoft\Edge\Application\msedge.exe'),
        ('Chrome', r'Google\Chrome\Application\chrome.exe'),
    ):
        for root in (os.environ.get('PROGRAMFILES(X86)'), os.environ.get('PROGRAMFILES'),
                     os.environ.get('LOCALAPPDATA')):
            if root and os.path.exists(os.path.join(root, rel)):
                found.append(name)
                break
    if found:
        return True, '检测到浏览器：' + '、'.join(found)
    return False, '没检测到 Edge / Chrome，插件防护不可用；请先安装浏览器'


def _builtin_plugin():
    p = cm.EXTENSION_SRC
    ok = os.path.exists(os.path.join(p, 'manifest.json'))
    return (ok, '内置插件文件完整' if ok
            else '安装包里缺插件源码（extension/manifest.json），请重新解压')


def _installed_plugin():
    dst = cm.EXTENSION_DST
    mf = os.path.join(dst, 'manifest.json')
    if not os.path.exists(mf):
        return False, '浏览器插件尚未安装', 'plugin'
    try:
        v = json.load(open(mf, encoding='utf-8')).get('version', '?')
    except Exception:
        return False, '已安装的插件文件损坏，需要重新复制', 'plugin'
    src_mf = os.path.join(cm.EXTENSION_SRC, 'manifest.json')
    try:
        sv = json.load(open(src_mf, encoding='utf-8')).get('version', '?')
    except Exception:
        sv = v
    if v != sv:
        return False, f'插件版本过旧（{v} → {sv}），需要更新', 'plugin'
    return True, f'插件已安装并是最新版 v{v}：{dst}', None


def _live2d_runtime():
    try:
        import live2d_view
        if live2d_view.available():
            return True, 'Live2D 渲染组件可用（Cubism SDK 5 / OpenGL）'
        return False, 'Live2D 渲染组件不可用：' + live2d_view.unavailable_reason(), None
    except Exception as e:
        return False, f'Live2D 组件检测失败：{e}', None


def _live2d_model(cfg):
    rel = cfg.get('live2d_model', '')
    if not rel:
        return True, '未启用 Live2D 形象（当前用内置像素 Doro）', None
    try:
        import live2d_view
        if os.path.exists(live2d_view.model_path(rel)):
            return True, '当前模型：' + rel, None
    except Exception:
        pass
    return False, '配置的 Live2D 模型已丢失，需要切回默认形象或重新导入', 'live2d_model'


def _microphone():
    try:
        import sounddevice as sd
        devs = sd.query_devices()
        ins = [d for d in devs if d.get('max_input_channels', 0) > 0]
        return (True, f'检测到 {len(ins)} 个音频输入设备') if ins else (
            False, '没检测到麦克风，语音提问不可用（文字聊天正常）')
    except Exception as e:
        return False, f'音频设备检测失败：{e}；检查 Windows 隐私设置里的麦克风权限'


def _tts():
    try:
        from PyQt5 import QtMultimedia
        return True, '语音播报组件可用'
    except Exception:
        return False, '缺 QtMultimedia，Doro 不会说话，但文字与告警正常'


def _api(cfg):
    try:
        import llm_client
        if not llm_client.configured(cfg):
            return INFO, '未配置大模型服务（基础防护不依赖它）', None
        ok, msg = llm_client.test_connection(cfg)
        return (OK, '模型服务连通：' + msg, None) if ok else (WARN, msg, None)
    except Exception as e:
        return WARN, f'模型服务检测异常：{e}', None


def check_all(cfg, include_network=False):
    """返回检查结果列表；include_network=True 才会真的请求大模型 API"""
    out = []
    for fn, name in ((_config_writable, '配置目录'), (_config_ok, '配置文件')):
        ok, detail = fn()
        out.append(_item(fn.__name__, name, OK if ok else FAIL, detail,
                         None if ok else 'config'))
    for fn, name, fixname in (
        (_whisper_engine, '语音识别引擎', None),
        (_whisper_model, '离线语音模型', None),
        (_browser, '浏览器', None),
        (_builtin_plugin, '内置插件', None),
    ):
        ok, detail = fn()
        out.append(_item(name, name, OK if ok else FAIL, detail, fixname))
    ok, detail, fix = _alert_port(cfg)
    out.append(_item('port', '告警端口', OK if ok else WARN, detail, fix))
    ok, detail, fix = _installed_plugin()
    out.append(_item('plugin', '浏览器插件', OK if ok else WARN, detail, fix))
    ok, detail = _live2d_runtime()
    out.append(_item('live2d', 'Live2D 渲染', OK if ok else WARN, detail, None))
    ok, detail, fix = _live2d_model(cfg)
    out.append(_item('live2d_model', 'Live2D 模型', OK if ok else WARN, detail, fix))
    ok, detail = _microphone()
    out.append(_item('mic', '麦克风', OK if ok else WARN, detail, None))
    ok, detail = _tts()
    out.append(_item('tts', '语音播报', OK if ok else WARN, detail, None))
    if include_network:
        st, detail, fix = _api(cfg)
        out.append(_item('api', '大模型服务', st, detail, fix))
    return out


# ---------------------------------------------------------------- 自动修复
def _do_fix_plugin(cfg):
    src, dst = cm.EXTENSION_SRC, cm.EXTENSION_DST
    if not os.path.exists(os.path.join(src, 'manifest.json')):
        return '插件修复失败：安装包里没有插件源码'
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    if os.path.isdir(dst):
        shutil.rmtree(dst, ignore_errors=True)
    shutil.copytree(src, dst)
    try:
        cm.sync_extension_token(dst)
    except Exception:
        pass
    return f'已把浏览器插件补装到 {dst}（浏览器扩展页需加载一次）'


def _do_fix_config(cfg):
    p = cm.CONFIG_PATH
    if os.path.exists(p):
        bak = p + '.broken-' + time.strftime('%Y%m%d-%H%M%S')
        try:
            shutil.copy2(p, bak)
        except Exception:
            bak = ''
        cfg.update(cm.DEFAULT_CFG)
        cm.save_config(cfg)
        return '配置已重建' + (f'（损坏文件备份为 {os.path.basename(bak)}）' if bak else '')
    return '配置无需修复'


def _do_fix_port(cfg):
    # 插件里写死了 18777，自动换端口反而会让插件推不到告警 → 只给明确指引
    p = int(cfg.get('alert_port', 18777))
    for cand in range(18777, 18790):
        if _port_free(cand):
            return (f'端口 {p} 被其它程序占用；请关闭它，或在设置中心把'
                    f'「告警端口」改成 {cand}（插件需同步修改，建议直接关闭占用程序）')
    return f'端口 {p} 被占用，附近也没有空闲端口，请关闭占用程序'


def _do_fix_live2d_model(cfg):
    cfg['live2d_model'] = ''
    cfg['appearance'] = 'pixel'
    return '已清除失效的 Live2D 模型，切回内置像素 Doro'


FIXERS = {
    'plugin': _do_fix_plugin,
    'config': _do_fix_config,
    'port': _do_fix_port,
    'live2d_model': _do_fix_live2d_model,
}


def fix(cfg, items=None):
    """对检查出的可修复项执行修复；返回 (动作说明列表, 剩余问题列表)"""
    items = items if items is not None else check_all(cfg)
    actions = []
    seen = set()
    for it in items:
        fid = it.get('fix')
        if not fid or fid in seen or fid not in FIXERS:
            continue
        seen.add(fid)
        try:
            msg = FIXERS[fid](cfg)
            if msg:
                actions.append(msg)
        except Exception as e:
            actions.append(f'{fid} 修复失败：{e}')
    try:
        cm.save_config(cfg)
    except Exception:
        pass
    rest = [it for it in check_all(cfg) if it['status'] == FAIL]
    return actions, rest


def startup_check(cfg):
    """首次启动静默自检：只做快的、能自动补的；返回 (动作, 需要提醒的问题)"""
    items = check_all(cfg, include_network=False)
    actions, _ = fix(cfg, items)
    warns = [it for it in items if it['status'] == FAIL and not it.get('fix')]
    return actions, warns
