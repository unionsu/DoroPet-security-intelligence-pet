# -*- coding: utf-8 -*-
"""Doro 配置中心

发布软件的标准做法：
- 用户配置放 %APPDATA%\\DoroPet\\config.json（程序目录可能是只读的 Program Files）
- 首次运行自动迁移程序目录里的旧 config.json（兼容早期便携版）
- API Key 用 Windows DPAPI 加密后落盘，只有当前 Windows 用户能解密
- 原子写入（临时文件 + os.replace），避免写一半损坏
"""
import base64
import ctypes
import json
import os
import secrets
import shutil
import sys
import tempfile
import time
from ctypes import wintypes

FROZEN = bool(getattr(sys, 'frozen', False))
BASE = os.path.dirname(sys.executable) if FROZEN else os.path.dirname(os.path.abspath(__file__))
RES = getattr(sys, '_MEIPASS', BASE)

# DOROPET_CONFIG_DIR 只给自动化测试用：把配置目录指到临时目录，
# 保证任何测试都不会写到用户真实的 %APPDATA%\DoroPet\config.json。
APP_DIR = os.environ.get('DOROPET_CONFIG_DIR') or os.path.join(
    os.environ.get('APPDATA') or os.path.expanduser('~'), 'DoroPet')
CONFIG_PATH = os.path.join(APP_DIR, 'config.json')
LEGACY_PATH = os.path.join(BASE, 'config.json')          # 早期便携版：exe 同目录
EXTENSION_SRC = os.path.join(RES, 'extension')            # 打包内置的插件源码
EXTENSION_DST = os.path.join(
    os.environ.get('LOCALAPPDATA') or APP_DIR, 'DoroPet', 'WebRiskGuard')


def sync_extension_token(dst=None):
    """把本机 HTTP 共享令牌写进已安装插件副本（token.js），供 background.js 携带。

    只是「锦上添花」：老版插件没有该文件也照常工作——桌宠端对浏览器扩展来源
    （chrome-extension://）的请求有兼容放行。失败返回 False，不抛异常。
    """
    dst = dst or EXTENSION_DST
    try:
        if not os.path.isdir(dst):
            return False
        tok = ''
        if os.path.exists(CONFIG_PATH):
            with open(CONFIG_PATH, encoding='utf-8') as f:
                tok = str(json.load(f).get('http_token') or '').strip()
        if not tok:
            return False
        p = os.path.join(dst, 'token.js')
        with open(p, 'w', encoding='utf-8') as f:
            f.write('// 由 Doro 自动写入：本机接口令牌（勿外传）\n'
                    'self.DORO_TOKEN = %s;\n' % json.dumps(tok))
        return True
    except Exception:
        return False

DEFAULT_CFG = {
    'version': 2,
    'setup_done': False,
    # ---- 模型服务（OpenAI 兼容）----
    # 发布版刻意留空：不预置任何服务商、端点、模型名，更不会带任何人的 Key。
    # 用户首次启动时在向导里自己选/自己贴，也可以整步跳过。
    'provider': 'none',
    'base_url': '',
    'model': '',
    'api_key': '',                 # DPAPI 密文，形如 enc:v1:xxxxx
    'timeout': 30,
    'enable_llm_audit': True,      # 规则盲区交给大模型语义复核
    # ---- 外观与行为 ----
    'alert_port': 18777,
    # 本机 18777 接口的共享令牌：首次启动自动生成并落盘，插件 / MCP 桥 /
    # 演示推送都要带上它（X-Doro-Token）。不在 /settings 白名单里，不会外泄。
    'http_token': '',
    'pet_scale': 1.15,
    'chat_font': 20,
    'bubble_scale': 1.0,            # 聊天框 / 告警卡弹窗大小（1.0 = 100%）
    'mute_all': False,              # 一键禁音（托盘开关：TTS + 模型语音全部静音）
    'api_remind': True,             # 没配 API 时每天托盘提醒一次（可关）
    'api_remind_last': '',          # 上次提醒日期 YYYY-MM-DD
    'ui_scale': 1.0,                # 设置中心 / 向导界面整体缩放
    'ui_geometry': None,            # 设置中心窗口位置与大小 [x,y,w,h]
    'pet_pos': None,                # 桌宠本体位置 [x,y]（联动拖动后记住）
    'chat_pos': None,               # 聊天框位置 [x,y]（脱离状态时用）
    'chat_attach': True,            # 聊天框吸附在桌宠身上（False = 独立窗口）
    'chat_offset': None,            # 吸附时相对桌宠左上角的偏移 [dx,dy]
    'file_assistant_enabled': True, # 文件管家：对话里识别「找文件 / 清理 / 记一下」
    'demo_pos': None,               # 演示卡位置 [x,y]
    'idle_run_sec': 45,
    'enable_peek': True,
    'enable_tips': True,
    'mic_device': None,
    # ---- 语音输入 ----
    'voice_mode': 'push',           # push=按住说话 / toggle=点击切换
    'vad_silence': 1.2,             # 静音多少秒自动结束
    'voice_max_sec': 30,
    # ---- 桌宠形象（Live2D）----
    'appearance': 'pixel',          # pixel | live2d
    'live2d_model': '',             # 用户目录下的相对路径
    'live2d_scale': 1.0,
    'live2d_opacity': 1.0,
    'live2d_click_through': False,  # 鼠标穿透，不挡操作
    'live2d_eye_track': True,       # 视线跟随鼠标
    'live2d_fps': 30,               # 闲置降帧省电
    'live2d_voice': True,           # 播放模型自带的动作语音（Sound 字段）
    'live2d_voice_volume': 0.7,     # 模型语音音量，独立于 Doro TTS
    'live2d_voice_fallback': False, # 模型没写 Sound 时，随机播包内音频
    # ---- 启动与系统 ----
    'autostart': False,
    'startup_delay': 0,             # 开机自启延迟秒数
    'start_minimized': False,       # 启动只留托盘图标
    'auto_check_plugin': True,      # 插件未安装时启动提醒一次
    # 插件市场在线目录（只决定展示条目，不执行远程给的下载地址）
    'market_url': 'https://raw.githubusercontent.com/unionsu/doropet-updates/main/market/index.json',
    # ---- 站点学习（拖拽网址 → 分析 → 记住选择 → 降级提示）----
    'site_learn_enabled': True,     # 总开关：启用拖拽分析与站点记忆
    'site_soft_hint': True,         # 选过「继续访问」的站点，后续告警降级为小窗提示
    'site_use_llm': True,           # 配了 API 时用大模型分析网址（否则仅本地规则）
    'site_memory': {},              # host -> {decision, risk, label, reason, source, ts, hits}
    # ---- 主机安全监控（v2.5：进程 / CPU / 流量异常，桌宠本机自主检测）----
    'sys_guard_enabled': True,      # 总开关（托盘可一键开关）
    'sys_watch_cpu': True,          # 整机 CPU 持续过高
    'sys_watch_proc': True,         # 单进程 CPU 异常 + 可疑进程特征
    'sys_watch_net': True,          # 上行 / 下行流量突增
    'sys_cpu_pct': 90,              # 整机 CPU 阈值（%）
    'sys_cpu_hold': 3,              # 连续几次采样超阈值才报（防瞬时峰值刷屏）
    'sys_proc_cpu_pct': 70,         # 单进程 CPU 阈值（%）
    'sys_net_kbps': 5120,           # 流量阈值（KB/s，默认 5 MB/s）
    'sys_interval_sec': 5,          # 采样间隔（秒）
    'sys_cooldown_sec': 120,        # 同一规则+对象的告警冷却（秒）
    'sys_alert_new_proc': False,    # 普通新进程提醒（默认关，只报可疑进程）
    'sys_notify_voice': True,       # 异常时语音播报（仍受「一键禁音」总控）
    'sys_notify_tray': True,        # 异常时系统托盘通知
    'sys_allowlist': [],            # 进程名白名单（不参与异常判定）
    'sys_suppressions': [],         # 用户标记的误报静默 [{kind,target,reason,ts,until}]
    # ---- 桌面智能体：受限任务执行（v2.6，参考 UFO² API 执行 / BANDORI 手动授权 / OI 二次确认）----
    'task_agent_enabled': True,     # 总开关：允许「让 Doro 做事」
    'task_use_llm': True,           # 配了 API 时允许模型辅助解析意图（本地规则始终优先）
    'task_confirm_actions': True,   # 动作类工具必须弹确认卡（强烈建议保持开启）
    'task_allow_actions': True,     # 是否允许动作类工具（关掉后只剩只读查询）
    'task_disabled_tools': [],      # 在设置里单独停用的工具 id
    'task_speak_result': False,     # 任务结果是否语音播报（默认只弹窗，尊重一键禁音）
    # ---- 主动搭话（v2.6，参考 live2dpet 硬件阈值触发主动对话）----
    'proactive_enabled': True,      # 系统指标异常时 Doro 主动开口提醒
    'proactive_cpu_pct': 85,        # 触发主动搭话的 CPU 阈值（%）
    'proactive_mem_pct': 90,        # 触发主动搭话的内存阈值（%）
    'proactive_cooldown_sec': 600,  # 两次主动搭话的最短间隔（秒）
    'proactive_voice': False,       # 主动搭话是否也播语音（默认只弹小窗，不吵）
    # ---- 联网更新（v2.8：仅 HTTPS 清单 + SHA256 校验 + 下次启动替换）----
    'upd_enabled': True,            # 总开关：允许检查更新
    'upd_url': '',                  # 更新清单 URL（HTTPS；本机测试可 http://127.0.0.1）
    'upd_check_on_start': True,     # 启动后静默检查一次（每天最多一次）
    'upd_last_check': '',           # 上次检查日期 YYYY-MM-DD
    'upd_ignore_code': 0,           # 忽略某个版本号的提醒
    'upd_auto_download': False,     # 自动下载到待安装区（仍需下次启动才生效）
}

# ---------------------------------------------------------------- DPAPI
class _BLOB(ctypes.Structure):
    _fields_ = [('cbData', wintypes.DWORD),
                ('pbData', ctypes.POINTER(ctypes.c_char))]


def _crypt(func, data: bytes) -> bytes:
    src = _BLOB(len(data), ctypes.create_string_buffer(data))
    dst = _BLOB()
    ok = func(ctypes.byref(src), None, None, None, None, 0, ctypes.byref(dst))
    if not ok:
        raise ctypes.WinError()
    try:
        return ctypes.string_at(dst.pbData, dst.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(dst.pbData)


def protect(text: str) -> str:
    """明文 -> 可落盘的密文；DPAPI 不可用时降级为明文并标记"""
    if not text:
        return ''
    try:
        raw = _crypt(ctypes.windll.crypt32.CryptProtectData, text.encode('utf-8'))
        return 'enc:v1:' + base64.b64encode(raw).decode('ascii')
    except Exception:
        return 'raw:v1:' + base64.b64encode(text.encode('utf-8')).decode('ascii')


def unprotect(value: str) -> str:
    """落盘值 -> 明文；兼容早期直接明文存的 key"""
    if not value:
        return ''
    try:
        if value.startswith('enc:v1:'):
            raw = base64.b64decode(value[7:])
            return _crypt(ctypes.windll.crypt32.CryptUnprotectData, raw).decode('utf-8')
        if value.startswith('raw:v1:'):
            return base64.b64decode(value[7:]).decode('utf-8')
    except Exception:
        return ''
    return value          # 旧配置里的明文 key


def get_key(cfg: dict) -> str:
    return unprotect(cfg.get('api_key', '') or '').strip()


def set_key(cfg: dict, plain: str):
    cfg['api_key'] = protect((plain or '').strip())


def masked_key(cfg: dict) -> str:
    k = get_key(cfg)
    if not k:
        return ''
    return k[:6] + '••••••' + k[-4:] if len(k) > 12 else '••••••'


# ---------------------------------------------------------------- 模型配置迁移
# MiniMax 于 2026-11 下线了 Text-01 / abab / M1 / M2.x 等模型名，国内 OpenAI
# 兼容端点也统一到 /v1/chat/completions。老配置不升级会一直返回 404 (2069)。
# 只按「路径特征 + 模型名」识别，不写旧域名全称，避免发布包密钥体检误判。
RETIRED_MINIMAX_MODELS = frozenset((
    'MiniMax-Text-01', 'MiniMax-VL-01', 'abab6', 'abab6.5', 'abab6.5s',
    'MiniMax-M1', 'MiniMax-M2', 'MiniMax-M2.1', 'MiniMax-M2.5',
    'MiniMax-M2.7', 'MiniMax-M2.1-highspeed', 'MiniMax-M2.5-highspeed',
    'MiniMax-M2.7-highspeed', 'M2-her', 'MiniMax-M3.1-Flash-Preview',
))
CURRENT_MINIMAX_MODEL = 'MiniMax-M3.1-Flash'


def _minimax_base(url: str) -> str:
    """保留 Key 所属区域：国际区用 .io，国内（含遗留域名）用 .cn。"""
    if 'minimax.io' in (url or '').lower():
        return 'https://api.minimax.io/v1/chat/completions'
    return 'https://api.minimax.cn/v1/chat/completions'


def migrate_model_settings(cfg: dict) -> bool:
    """把过期的 MiniMax 配置升级到当前可用值，返回是否发生改动。

    只动 MiniMax：其他服务商、本地模型、自定义网关一律不碰；
    Key 原样保留（DPAPI 密文不做任何处理）。
    """
    url = (cfg.get('base_url') or '').strip()
    model = (cfg.get('model') or '').strip()
    is_mm = (cfg.get('provider') or '') == 'minimax' or 'minimax' in url.lower()
    if not is_mm:
        return False
    changed = False
    # 旧专有路径 /v1/text/chatcompletion_v2 已不再提供；只填了 /v1 也补全
    if 'chatcompletion_v2' in url or (
            url and '/chat/completions' not in url and 'minimax' in url.lower()):
        cfg['base_url'] = _minimax_base(url)
        changed = True
    if model in RETIRED_MINIMAX_MODELS:
        cfg['model'] = CURRENT_MINIMAX_MODEL
        changed = True
    return changed


# ---------------------------------------------------------------- 读写
def _migrate_legacy(cfg: dict) -> bool:
    """把早期 config.json 的 minimax_* 键升级成新版；返回是否有迁移"""
    if not os.path.exists(LEGACY_PATH) or os.path.abspath(LEGACY_PATH) == os.path.abspath(CONFIG_PATH):
        return False
    try:
        old = json.load(open(LEGACY_PATH, encoding='utf-8'))
    except Exception:
        return False
    if not isinstance(old, dict):
        return False
    changed = False
    key = (old.get('minimax_api_key') or '').strip()
    if key:
        set_key(cfg, key)
        changed = True
    if old.get('minimax_base'):
        cfg['base_url'] = old['minimax_base']
        cfg['provider'] = ('minimax' if 'minimax' in old['minimax_base'].lower()
                           else 'custom')
        changed = True
    if old.get('minimax_model'):
        cfg['model'] = old['minimax_model']
        changed = True
    for k in ('alert_port', 'pet_scale', 'chat_font', 'idle_run_sec',
              'enable_peek', 'enable_tips', 'mic_device'):
        if k in old:
            cfg[k] = old[k]
            changed = True
    # 迁移完把旧文件里的 Key 抹掉，避免明文长期留在程序目录
    if key:
        try:
            old['minimax_api_key'] = ''
            with open(LEGACY_PATH, 'w', encoding='utf-8') as fp:
                json.dump(old, fp, ensure_ascii=False, indent=4)
        except Exception:
            pass
    return changed


def _factory_update_url() -> str:
    """读出厂包预置的联网更新源（exe 同目录的 config.json）。

    便携版压缩包里带了一份空白 config.json，只预置更新清单地址、不含任何
    用户信息。程序平时只读写 %APPDATA% 里的配置，所以首次运行必须主动把
    这一项搬过来——否则同伴解压后点「检查更新」只会看到「还没设置更新源」，
    得手动输一遍网址（还得连 sharecode 一起，少一个字都访问不了）。
    """
    if (not os.path.exists(LEGACY_PATH)
            or os.path.abspath(LEGACY_PATH) == os.path.abspath(CONFIG_PATH)):
        return ''
    try:
        d = json.load(open(LEGACY_PATH, encoding='utf-8'))
    except Exception:
        return ''
    if not isinstance(d, dict):
        return ''
    return str(d.get('upd_url') or '').strip()


def load_config() -> dict:
    cfg = dict(DEFAULT_CFG)
    cfg['site_memory'] = {}          # 别和 DEFAULT_CFG 共享同一个可变字典
    # 下面三个都是可变容器，必须逐份复制，否则改一份会污染 DEFAULT_CFG
    for k in ('sys_allowlist', 'task_disabled_tools', 'sys_suppressions'):
        cfg[k] = list(DEFAULT_CFG[k])
    if os.path.exists(CONFIG_PATH):
        try:
            cfg.update(json.load(open(CONFIG_PATH, encoding='utf-8')))
        except Exception:
            pass
    else:
        # 首次运行：迁移程序目录里的旧配置（含真实 Key）
        if _migrate_legacy(cfg):
            save_config(cfg)
    # 老版本用户配置缺少的新键补齐
    for k, v in DEFAULT_CFG.items():
        cfg.setdefault(k, v)
    if not isinstance(cfg.get('sys_suppressions'), list):
        cfg['sys_suppressions'] = []
    # 老配置里的过期模型名 / 旧端点自动升级（MiniMax 2026-11 下线旧模型）
    # 用户不用进设置手动改，升级后重新打开桌宠即可恢复；写盘失败不影响启动。
    try:
        if migrate_model_settings(cfg):
            save_config(cfg)
    except Exception:
        pass
    # Key 被某次误保存清空时，从上一版自动补回（用户不用重新配 API）
    try:
        if _restore_from_prev(cfg):
            save_config(cfg)
    except Exception:
        pass
    try:
        if _heal_key_from_prev(cfg):
            save_config(cfg)
    except Exception:
        pass
    # 出厂更新源自动补齐：同伴解压即用，不必手动填网址。
    # 只填空值——用户自己改过地址、或关掉了联网更新，都不动他的选择；
    # 这里只从出厂文件读 upd_url 一个键，不碰 api_key 等任何用户信息。
    try:
        if (not str(cfg.get('upd_url') or '').strip()
                and cfg.get('upd_enabled', True)):
            fac_url = _factory_update_url()
            if fac_url:
                cfg['upd_url'] = fac_url
                save_config(cfg)
    except Exception:
        pass
    # 本机 HTTP 接口令牌：老配置缺这个键（或为空）时自动生成一次并落盘。
    # 不回显到任何界面/日志；用户不需要知道它，插件与 MCP 桥自动带上。
    try:
        if not str(cfg.get('http_token') or '').strip():
            cfg['http_token'] = secrets.token_hex(16)
            save_config(cfg)
    except Exception:
        pass
    return cfg


def save_config(cfg: dict, _allow_clear_key: bool = False):
    """原子写盘 + 上一版留档 + Key 防降级。

    为什么需要防降级：设置中心是懒加载的，某一页没加载完就保存时，界面里的
    空控件可能把 api_key 写成空字符串——用户看到的就是「更新后 API 全丢了，
    还要重新配」。这里在落盘前拦一道：Key 由非空变空、且服务商/端点没换，
    一律保留旧值（用户真要清除 Key 会走 clear_model_settings，那里 provider
    会一起变回 none，不会被误拦）。
    """
    os.makedirs(APP_DIR, exist_ok=True)
    old = {}
    if os.path.exists(CONFIG_PATH):
        try:
            old = json.load(open(CONFIG_PATH, encoding='utf-8'))
        except Exception:
            old = {}
        # 每次保存前把上一版留档，误清空/写坏时可回退
        try:
            _keep_prev(CONFIG_PATH, CONFIG_PATH + '.prev')
        except Exception:
            pass
        if (not _allow_clear_key and not cfg.get('api_key') and old.get('api_key')
                and old.get('provider') == cfg.get('provider')
                and old.get('base_url', '') == cfg.get('base_url', '')):
            cfg['api_key'] = old['api_key']
    # 合并写：本次没带的键一律保留磁盘上的旧值。
    # 这样即便有某处只拿得到半份配置来保存（设置中心某些页没建完、
    # 第三方脚本只改一个键），也不会把用户的其余设置抹掉。
    merged = dict(old) if isinstance(old, dict) else {}
    merged.update(cfg)
    fd, tmp = tempfile.mkstemp(prefix='cfg-', suffix='.json', dir=APP_DIR)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as fp:
            json.dump(merged, fp, ensure_ascii=False, indent=4)
        os.replace(tmp, CONFIG_PATH)
    except Exception:
        try:
            os.unlink(tmp)
        except Exception:
            pass
        raise


def _keep_prev(cur_path, prev_path):
    """留档只保留「更完整」的那一版：损坏的瘦文件不能顶掉好的快照。"""
    try:
        if os.path.isfile(prev_path):
            try:
                old_prev = json.load(open(prev_path, encoding='utf-8'))
            except Exception:
                old_prev = None
            try:
                cur = json.load(open(cur_path, encoding='utf-8'))
            except Exception:
                cur = {}
            if isinstance(old_prev, dict) and isinstance(cur, dict) \
                    and len(old_prev) > len(cur):
                return
        shutil.copy2(cur_path, prev_path)
    except Exception:
        pass


def _log_cfg(msg):
    try:
        with open(os.path.join(BASE, 'doro_crash.log'), 'a', encoding='utf-8') as fp:
            fp.write('[cfg %s] %s\n' % (time.strftime('%Y-%m-%d %H:%M:%S'), msg))
    except Exception:
        pass


def _restore_from_prev(cfg: dict) -> bool:
    """整份配置被写坏（键数被削掉一大半）时，从上一版快照整份救回。

    真实事故：config.json 从 75 个键掉到 10 个键（只剩当次界面读得到的项），
    用户的 API Key、外观、Live2D 模型、站点记忆全没了。这里以键数作为损坏
    判据：当前文件键数不足上一版的 60% 就认定被削过，用 .prev 兜底，
    再把「这次确实改过、且不等于默认值」的键盖回去，既救回丢失项也不抹掉
    用户刚改的东西。
    """
    prev_path = CONFIG_PATH + '.prev'
    if not (os.path.isfile(prev_path) and os.path.isfile(CONFIG_PATH)):
        return False
    try:
        prev = json.load(open(prev_path, encoding='utf-8'))
        cur = json.load(open(CONFIG_PATH, encoding='utf-8'))
    except Exception:
        return False
    if not isinstance(prev, dict) or not isinstance(cur, dict):
        return False
    if len(prev) < 8 or len(cur) >= max(8, int(len(prev) * 0.6)):
        return False                     # 键数正常，不是被削过的损坏
    restored = []
    for k, pv in prev.items():
        if k not in cfg:
            cfg[k] = pv
            restored.append(k)
        elif cfg.get(k) == DEFAULT_CFG.get(k) and cfg.get(k) != pv:
            cfg[k] = pv
            restored.append(k)
    for k, cv in cur.items():
        if cv != DEFAULT_CFG.get(k):
            cfg[k] = cv                  # 这次真改过的键优先于快照
    _log_cfg('配置被削到 %d 键（上一版 %d 键），已从 .prev 恢复 %d 项：%s'
             % (len(cur), len(prev), len(restored), ', '.join(sorted(restored)[:12])))
    return bool(restored)


def _heal_key_from_prev(cfg: dict) -> bool:
    """Key 被误清空时从上一版恢复：更新/误保存后用户不用重新配 API。

    只在服务商与端点仍一致时恢复，避免把 A 家的 Key 塞给 B 家。
    """
    if cfg.get('api_key'):
        return False
    prev_path = CONFIG_PATH + '.prev'
    if not os.path.isfile(prev_path):
        return False
    try:
        prev = json.load(open(prev_path, encoding='utf-8'))
    except Exception:
        return False
    if not isinstance(prev, dict) or not prev.get('api_key'):
        return False
    if (prev.get('provider') != cfg.get('provider')
            or (prev.get('base_url') or '') != (cfg.get('base_url') or '')):
        return False
    cfg['api_key'] = prev['api_key']
    return True


def config_dir() -> str:
    os.makedirs(APP_DIR, exist_ok=True)
    return APP_DIR


def clear_model_settings(cfg: dict):
    """清除本机保存的 API Key 与服务商配置，回到发布版的空白默认。

    只动模型相关四项，其余外观/语音/启动偏好保留。
    """
    cfg['provider'] = DEFAULT_CFG['provider']
    cfg['base_url'] = ''
    cfg['model'] = ''
    cfg['api_key'] = ''
    save_config(cfg, _allow_clear_key=True)   # 用户明确清除，允许写空
    return cfg


# ---------------------------------------------------------------- 开机自启
RUN_KEY = r'Software\Microsoft\Windows\CurrentVersion\Run'
RUN_NAME = 'DoroPet'


def set_autostart(enabled: bool, delay: int = 0):
    """写/删 HKCU Run 项（当前用户，不需要管理员权限）；失败不影响主流程"""
    try:
        import winreg
        exe = sys.executable if FROZEN else os.path.abspath(sys.argv[0])
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            if enabled:
                cmd = f'"{exe}"'
                if int(delay or 0) > 0:
                    cmd += f' --startup-delay {int(delay)}'
                winreg.SetValueEx(k, RUN_NAME, 0, winreg.REG_SZ, cmd)
            else:
                try:
                    winreg.DeleteValue(k, RUN_NAME)
                except FileNotFoundError:
                    pass
    except Exception:
        pass


def autostart_enabled() -> bool:
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            v, _ = winreg.QueryValueEx(k, RUN_NAME)
            return bool(v)
    except Exception:
        return False
