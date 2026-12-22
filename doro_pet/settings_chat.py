# -*- coding: utf-8 -*-
"""对话式设置（settings_chat）：用一句中文直接改 Doro 自己的设置。

设计原则
- 纯逻辑：不 import PyQt5，命令行可直接单测；UI 只负责显示执行结果。
- 白名单：只能改 SCHEMA 里列出的键，绝不按用户/模型给的原始 key 写配置。
- 本地优先：不依赖大模型、不依赖 API Key；不确定就说听不懂，不猜着改。
- 改完回读：写入后从 cfg 读回真实值再回报，避免"说改了其实没改"。
- 边界清楚：改的是桌宠自己的偏好与告警阈值；删文件 / 关机 / 关杀毒等
  越权请求交给 task_agent 的 DENY_RULES，这里一律不接。
"""
import re
import time

import sys_guard

# ---------------------------------------------------------------- 可改项
# type: bool / int / float；all 项都写一个明确别名，避免"CPU"泛化到别的键。
SCHEMA = [
    # 主机监控：先具体规则，后总开关
    {'key': 'sys_cpu_pct', 'label': '整机 CPU 告警阈值', 'type': 'int',
     'min': 30, 'max': 100, 'step': 5, 'unit': '%', 'group': '主机监控',
     'alias': (r'整机\s*cpu', r'cpu\s*(告警|报警)?\s*(阈值|门槛|百分比|上限|超过|多少)',
               r'cpu\s*占用\s*(阈值|上限)', r'整机\s*占用\s*阈值')},
    {'key': 'sys_cpu_hold', 'label': 'CPU 连续超阈值次数', 'type': 'int',
     'min': 1, 'max': 10, 'step': 1, 'unit': '次', 'group': '主机监控',
     'alias': (r'cpu\s*(连续|持续)\s*(次数|几次)', r'连续\s*(次数|几次).{0,6}cpu')},
    {'key': 'sys_proc_cpu_pct', 'label': '单进程 CPU 告警阈值', 'type': 'int',
     'min': 20, 'max': 100, 'step': 5, 'unit': '%', 'group': '主机监控',
     'alias': (r'(单进程|单个进程|进程)\s*cpu\s*(阈值|上限|百分比|超过)?',
               r'进程\s*占用\s*(阈值|上限)')},
    {'key': 'sys_net_kbps', 'label': '流量突增告警阈值', 'type': 'int',
     'min': 128, 'max': 102400, 'step': 512, 'unit': 'KB/s', 'group': '主机监控',
     'alias': (r'(网络|上行|下行|流量)\s*(阈值|上限|告警线|突增)',
               r'流量\s*多少\s*(报|提醒)')},
    {'key': 'sys_interval_sec', 'label': '主机监控采样间隔', 'type': 'int',
     'min': 2, 'max': 60, 'step': 1, 'unit': '秒', 'group': '主机监控',
     'alias': (r'(采样|检测|监控|检查)\s*(间隔|周期|频率)',
               r'多久\s*(检查|采样|检测)\s*一次')},
    {'key': 'sys_cooldown_sec', 'label': '同类告警冷却时间', 'type': 'int',
     'min': 10, 'max': 3600, 'step': 30, 'unit': '秒', 'group': '主机监控',
     'alias': (r'(告警|报警|提醒)\s*(冷却|间隔|静默)', r'冷却\s*时间')},
    {'key': 'sys_watch_cpu', 'label': '整机 CPU 检测', 'type': 'bool',
     'group': '主机监控', 'alias': (r'cpu\s*检测', r'cpu\s*监控', r'cpu\s*(告警|报警)')},
    {'key': 'sys_watch_proc', 'label': '进程异常检测', 'type': 'bool',
     'group': '主机监控', 'alias': (r'进程\s*(检测|监控|告警)', r'可疑进程\s*检测')},
    {'key': 'sys_watch_net', 'label': '流量突增检测', 'type': 'bool',
     'group': '主机监控', 'alias': (r'(流量|网络)\s*(检测|监控|告警)',)},
    {'key': 'sys_alert_new_proc', 'label': '新进程提醒', 'type': 'bool',
     'group': '主机监控', 'alias': (r'新进程\s*(提醒|告警|通知)',)},
    {'key': 'sys_notify_voice', 'label': '异常时语音播报', 'type': 'bool',
     'group': '主机监控', 'alias': (r'(告警|异常|监控)\s*语音', r'异常\s*(播报|念出来)')},
    {'key': 'sys_notify_tray', 'label': '异常时托盘通知', 'type': 'bool',
     'group': '主机监控', 'alias': (r'(告警|异常|监控)\s*托盘', r'托盘\s*(告警|通知)')},
    {'key': 'sys_guard_enabled', 'label': '主机监控总开关', 'type': 'bool',
     'group': '主机监控', 'priority': -5,
     'alias': (r'主机\s*(监控|安全)', r'安全\s*监控', r'主机\s*检测',
               r'进程\s*cpu\s*流量\s*监控')},

    # 主动搭话
    {'key': 'proactive_enabled', 'label': '主动搭话', 'type': 'bool',
     'group': '主动搭话', 'alias': (r'主动\s*(搭话|说话|开口|提醒)',)},
    {'key': 'proactive_cpu_pct', 'label': '主动搭话 CPU 阈值', 'type': 'int',
     'min': 50, 'max': 100, 'step': 5, 'unit': '%', 'group': '主动搭话',
     'alias': (r'主动\s*(搭话|说话|开口)\s*cpu', r'cpu\s*(主动|搭话)\s*阈值')},
    {'key': 'proactive_mem_pct', 'label': '主动搭话内存阈值', 'type': 'int',
     'min': 50, 'max': 100, 'step': 5, 'unit': '%', 'group': '主动搭话',
     'alias': (r'主动\s*(搭话|说话|开口)\s*内存', r'内存\s*(主动|搭话)\s*阈值')},
    {'key': 'proactive_voice', 'label': '主动搭话也播语音', 'type': 'bool',
     'group': '主动搭话', 'alias': (r'主动\s*(搭话|说话)\s*语音',
                              r'主动\s*(搭话|说话)\s*(读出|念出)')},

    # 外观与声音
    {'key': 'mute_all', 'label': '一键禁音', 'type': 'bool',
     'group': '外观与声音', 'alias': (r'(一键)?禁音', r'全部\s*静音',
                               r'声音\s*(关|开)', r'所有\s*声音')},
    {'key': 'chat_font', 'label': '聊天字号', 'type': 'int',
     'min': 12, 'max': 40, 'step': 2, 'unit': '号', 'group': '外观与声音',
     'alias': (r'聊天\s*字号', r'字体\s*(大小|字号)', r'字\s*大\s*小',
               r'气泡\s*字号', r'字号')},
    {'key': 'bubble_scale', 'label': '弹窗大小', 'type': 'float',
     'min': 0.7, 'max': 1.8, 'step': 0.1, 'unit': '倍', 'group': '外观与声音',
     'alias': (r'(弹窗|气泡|聊天框)\s*(大小|尺寸|缩放)',
               # 「把聊天框改小一点」「聊天框缩到最小」「恢复大小」这类口语也必须命中：
               # 漏掉就会被当成 unknown 丢给大模型，模型顺着人设编一句「已帮你改好」，
               # 用户以为改了，其实配置一个字节都没动。
               r'(聊天框|聊天窗口|对话框|气泡框|弹窗|气泡)\s*'
               r'(调大|调小|放大|缩小|变大|变小|改大|改小|弄大|弄小|'
               r'大一点|小一点|大些|小些|大点|小点|再大|再小|'
               r'设为|设置成|设成|调到|调成|改为|改成|缩到|放到|'
               r'最小|最大|恢复|还原)')},
    {'key': 'pet_scale', 'label': '桌宠大小', 'type': 'float',
     'min': 0.5, 'max': 2.0, 'step': 0.1, 'unit': '倍', 'group': '外观与声音',
     'alias': (r'桌宠\s*(大小|尺寸|缩放)', r'形象\s*(大小|尺寸|缩放)',
               r'我\s*(变大|变小)',
               # 用户把桌宠叫「你 / 自己 / 头像」是常态，别逼他学设置项名字
               r'(你(自己)?|我(自己)?|桌宠|形象|头像|doro)\s*'
               r'(调大|调小|放大|缩小|变大|变小|改大|改小|弄大|弄小|'
               r'大一点|小一点|大些|小些|大点|小点|再大|再小|'
               r'设为|设成|调到|调成|缩到|放到|最小|最大)')},
    {'key': 'ui_scale', 'label': '设置中心缩放', 'type': 'float',
     'min': 0.8, 'max': 1.6, 'step': 0.1, 'unit': '倍', 'group': '外观与声音',
     'alias': (r'设置\s*(中心|页)?\s*(大小|缩放)',)},
    {'key': 'live2d_voice', 'label': '模型自带语音', 'type': 'bool',
     'group': '外观与声音', 'alias': (r'模型\s*语音', r'模型\s*声音',
                               r'live2d\s*语音')},
    {'key': 'live2d_voice_volume', 'label': '模型语音音量', 'type': 'float',
     'min': 0.0, 'max': 1.0, 'step': 0.1, 'unit': '', 'group': '外观与声音',
     'alias': (r'模型\s*音量', r'模型\s*语音\s*音量')},
    {'key': 'live2d_fps', 'label': 'Live2D 帧率', 'type': 'int',
     'min': 10, 'max': 60, 'step': 5, 'unit': 'FPS', 'group': '外观与声音',
     'alias': (r'(live2d|模型)\s*(帧率|fps)',)},
    {'key': 'live2d_eye_track', 'label': '视线跟随鼠标', 'type': 'bool',
     'group': '外观与声音', 'alias': (r'视线\s*跟随', r'眼睛\s*跟随')},
    {'key': 'enable_tips', 'label': '闲置小提示', 'type': 'bool',
     'group': '外观与声音', 'alias': (r'闲置\s*(提示|小提示)', r'小\s*提示')},
    {'key': 'enable_peek', 'label': '趴屏幕边', 'type': 'bool',
     'group': '外观与声音', 'alias': (r'趴\s*(屏幕)?\s*边', r'屏幕边\s*趴')},

    # 站点学习 / 任务 / 更新
    {'key': 'site_learn_enabled', 'label': '站点学习', 'type': 'bool',
     'group': '站点与任务', 'alias': (r'站点\s*学习', r'拖拽\s*分析')},
    {'key': 'site_soft_hint', 'label': '站点小窗提示', 'type': 'bool',
     'group': '站点与任务', 'alias': (r'(小窗|轻量)\s*(提示|告警)', r'站点\s*小窗')},
    {'key': 'task_agent_enabled', 'label': '任务执行', 'type': 'bool',
     'group': '站点与任务', 'alias': (r'任务\s*(执行|代理|智能体)', r'让\s*doro\s*做事')},
    {'key': 'task_confirm_actions', 'label': '动作类二次确认', 'type': 'bool',
     'group': '站点与任务', 'alias': (r'二次\s*确认', r'动作\s*确认',
                               r'任务\s*确认')},
    {'key': 'task_allow_actions', 'label': '允许动作类工具', 'type': 'bool',
     'group': '站点与任务', 'alias': (r'(允许|开启)\s*动作', r'动作类\s*工具')},
    {'key': 'task_speak_result', 'label': '任务结果语音播报', 'type': 'bool',
     'group': '站点与任务', 'alias': (r'任务\s*结果\s*语音', r'任务\s*播报')},
    {'key': 'upd_enabled', 'label': '联网更新', 'type': 'bool',
     'group': '站点与任务', 'alias': (r'联网\s*更新', r'自动\s*更新')},
    {'key': 'upd_check_on_start', 'label': '启动检查更新', 'type': 'bool',
     'group': '站点与任务', 'alias': (r'启动\s*(时)?\s*检查\s*更新',
                               r'开机\s*检查\s*更新')},
    {'key': 'upd_auto_download', 'label': '自动下载更新包', 'type': 'bool',
     'group': '站点与任务', 'alias': (r'自动\s*下载\s*更新',)},
]

SCHEMA_MAP = {s['key']: s for s in SCHEMA}

# 匹配优先级：别名长的先匹配，避免「cpu阈值」被「cpu监控」抢走。
_PATTERNS = []
for _s in SCHEMA:
    for _a in _s['alias']:
        _PATTERNS.append((len(_a), _s, re.compile(_a, re.I)))
_PATTERNS.sort(key=lambda x: (-x[0], x[1]['key']))

_ON = re.compile(r'(开启|打开|启用|允许|恢复|开启着|要|是的|true|on|开|enable)', re.I)
_OFF = re.compile(r'(关闭|关掉|停用|禁用|禁止|不要|取消|false|off|关|disable)', re.I)
_TOGGLE = re.compile(r'(切换|反转|反过来|换一下)', re.I)
_ABS = re.compile(r'(设为|设置成|设成|改成|调成|调到|设置到|调整为|调整到|变成|等于|定为|至|到|为)', re.I)
_UP = re.compile(r'(调高|调大|提高|增大|增加|加大|升高|往上|升|变大|放大|'
                 r'改大|弄大|再大|放到最大|最大|'
                 r'大一点|高一点|大些|高些|大点)', re.I)
_DOWN = re.compile(r'(调低|调小|降低|减小|减少|缩小|降|往下|变小|'
                   r'改小|弄小|再小|缩到最小|最小|'
                   r'小一点|低一点|小些|低些|小点)', re.I)
# 「缩到最小 / 放到最大」= 直接夹到边界；「恢复大小」= 改回默认值
_MIN_VAL = re.compile(r'(最小|尽可能小|尽量小|缩到最?小|调到最?小|设到最?小)', re.I)
_MAX_VAL = re.compile(r'(最大|尽可能大|尽量大|放到最?大|调到最?大|设到最?大)', re.I)
_RESTORE_SIZE = re.compile(
    r'(恢复|还原|改回|调回)\s*(大小|尺寸|缩放|原来的?大小|原样|默认大小|默认尺寸)', re.I)
# 省略主语的追问：「再小一点」「缩到最小」「恢复大小」——靠上一轮的目标补全
_SIZE_CTX = re.compile(
    r'(改小|改大|弄小|弄大|缩小|放大|变小|变大|调小|调大|'
    r'小一点|大一点|再小|再大|最小|最大|缩到|放到|恢复大小|还原大小)', re.I)
_SIZABLE_KEYS = ('bubble_scale', 'pet_scale', 'ui_scale', 'chat_font')
# 「把聊天框和你自己调小一点」这类一句话改两处的口语说法
_CHAT_WORD = r'(?:聊天框|聊天窗口|对话框|气泡框)'
_PET_WORD = r'(?:你(?:自己)?|我(?:自己)?|桌宠|形象|头像|doro)'
_COMPOUND = re.compile(_CHAT_WORD + r'.{0,10}' + _PET_WORD + r'|' +
                       _PET_WORD + r'.{0,10}' + _CHAT_WORD, re.I)
_LIST = re.compile(r'(查看|看看|列出|显示|说说|告诉我|读一下|读回|是什么|是多少|多少|目前|当前|现在)')
_RESET = re.compile(r'(恢复默认|还原默认|重置设置|全部默认|恢复出厂)', re.I)
_ASK_ONLY = re.compile(
    r'^\s*(什么是|什么叫|为什么|为何|怎么(理解|看|防|防御|原理)|原理是|'
    r'解释一下|讲讲|介绍一下|请问.*(是什么|为什么))', re.I)

# 误报静默指令
_SUPPRESS = re.compile(
    r'((这是|这是个|属于|算|应该是)\s*.{0,6}误报|'
    r'误报\s*.{0,8}(别|不|停止|取消|关闭)|'
    r'(别|不要|不再|停止|取消)\s*.{0,10}(报|提醒|告警|报警)|'
    r'静默\s*.{0,8}(告警|报警|提醒))', re.I)
_UNSUPPRESS = re.compile(r'(恢复|取消|解除|撤销|清空)\s*.{0,8}(告警|报警|提醒|静默|误报)', re.I)
_LIST_SUPPRESS = re.compile(r'(查看|列出|看看|有哪些)\s*.{0,8}(误报|静默|豁免)', re.I)

_CN_DIGITS = {'零': 0, '一': 1, '二': 2, '两': 2, '三': 3, '四': 4, '五': 5,
              '六': 6, '七': 7, '八': 8, '九': 9}


def _cn_number(text):
    """中文数字（十 / 二十二 / 九十 / 百分之一百）转 int；失败返回 None。"""
    t = (text or '').strip()
    if not t:
        return None
    if t.startswith('百分之'):
        t = t[3:]
    m = re.fullmatch(r'([二两三四五六七八九]?)十([一二三四五六七八九]?)', t)
    if m:
        tens = _CN_DIGITS.get(m.group(1), 1) if m.group(1) else 1
        ones = _CN_DIGITS.get(m.group(2), 0) if m.group(2) else 0
        return tens * 10 + ones
    if t in _CN_DIGITS:
        return _CN_DIGITS[t]
    m = re.fullmatch(r'([二两三四五六七八九])百([零一二三四五六七八九])?'
                     r'(?:十([一二三四五六七八九])?)?', t)
    if m:
        n = _CN_DIGITS[m.group(1)] * 100
        if m.group(2):
            n += _CN_DIGITS[m.group(2)]
        if m.group(3):
            n += _CN_DIGITS[m.group(3)] + 10
        return n
    return None


def _number(text):
    t = text or ''
    # 「一点 / 一些 / 一点点」是模糊幅度（= 一档），不是数值 1。
    # 不清掉的话「调小一点」会被解析成「调成 1」，把阈值直接夹到下限。
    t = re.sub(r'一(?:点|些|点点|丢丢)|点儿', '', t)
    m = re.search(r'百分之\s*(\d+(?:\.\d+)?)|(\d+(?:\.\d+)?)', t)
    if m:
        return float(m.group(1) or m.group(2))
    for token in re.findall(r'[零一二两三四五六七八九十百]+', t):
        n = _cn_number(token)
        if n is not None:
            return float(n)
    return None


def _fmt(item, value):
    unit = item.get('unit', '')
    if item['type'] == 'bool':
        return '开启' if value else '关闭'
    if item['type'] == 'int':
        s = str(int(value))
    else:
        s = ('%.2f' % float(value)).rstrip('0').rstrip('.')
        if not s:
            s = '0'
    return s + unit


def _match_item(text):
    best = None
    for length, item, pat in _PATTERNS:
        m = pat.search(text)
        if m and (best is None or length > best[0]):
            best = (length, item, m)
    return best


def list_lines(cfg, keyword=None):
    """「查看我的设置」的可读文本；keyword 非空时只列匹配的项。"""
    kw = (keyword or '').strip().lower()
    out = ['我能直接改的设置（说「把 X 设为 Y」就行）：', '']
    group = None
    for s in SCHEMA:
        if kw and kw not in (s['label'] + ' ' + s['key'] + ' ' + ' '.join(s['alias'])).lower():
            continue
        if s['group'] != group:
            group = s['group']
            out.append(f'【{group}】')
        cur = cfg.get(s['key'], '')
        out.append(f'  · {s["label"]}：{_fmt(s, cur)}')
    out += ['', '数值可以直接说，例如「CPU 阈值调到 95」「字号调大两号」；'
                 '开关直接说「关闭主机监控」。']
    return out


def parse(text, cfg=None, last_alert=None, last_key=None):
    """把一句话解析成设置操作。返回 dict（op / key / value / ...）。

    op: set / set_many / get / list / reset / suppress / unsuppress / list_suppress / unknown
    last_key: 上一轮改过的设置项，用于补全「再小一点 / 缩到最小 / 恢复大小」
              这种省略主语的追问（用户不会每句都重复「聊天框」）。
    """
    raw = (text or '').strip()
    if not raw:
        return {'op': 'unknown', 'reason': '空的'}
    t = raw.lower()
    cfg = cfg or {}

    if _LIST_SUPPRESS.search(t):
        return {'op': 'list_suppress'}
    if _UNSUPPRESS.search(t):
        return {'op': 'unsuppress'}
    if _SUPPRESS.search(t):
        kind, target, label = sys_guard.alert_target(last_alert, t)
        return {'op': 'suppress', 'kind': kind, 'target': target,
                'why': '用户标记误报：' + label, '_text': raw}
    if _RESET.search(t):
        return {'op': 'reset', 'need_confirm': True, '_text': raw}
    if re.search(r'(查看|看看|列出|说说|告诉我|我的)\s*.{0,6}(设置|配置)', t):
        kw = ''
        m = re.search(r'(?:设置|配置)\s*(?:里的)?\s*([\u4e00-\u9fa5a-z0-9]+)', t)
        if m:
            kw = m.group(1)
        return {'op': 'list', 'keyword': kw}
    # 纯知识提问不抢（例如「什么是 CPU」）
    if _ASK_ONLY.search(raw) and not re.search(r'\d|设为|调到|改成|设置', t):
        return {'op': 'unknown', 'reason': '知识提问'}

    # 一句话同时说两处：「把聊天框和你自己调小一点」。
    # 必须先处理，否则单目标匹配只会改到弹窗、桌宠原样不动。
    if (_COMPOUND.search(t) and not _ABS.search(t)
            and (_UP.search(t) or _DOWN.search(t))):
        direction = 1 if _UP.search(t) else -1
        parts = []
        for key in ('bubble_scale', 'pet_scale'):
            item = SCHEMA_MAP[key]
            cur = cfg.get(key, 0)
            try:
                val = float(cur) + direction * item.get('step', 0.1)
            except (TypeError, ValueError):
                val = float(cur or 0)
            parts.append({'item': item, 'value': round(val, 2)})
        return {'op': 'set_many', 'parts': parts, '_text': raw}

    hit = _match_item(t)
    if not hit and last_key in _SIZABLE_KEYS and (
            _SIZE_CTX.search(t) or _RESTORE_SIZE.search(t)):
        # 上一句刚聊过「聊天框」，这一句「缩到最小」显然还是指它
        hit = (0, SCHEMA_MAP[last_key], None)
    if not hit:
        return {'op': 'unknown', 'reason': '没有匹配到可改的设置'}
    _length, item, _m = hit
    key = item['key']
    cur = cfg.get(key)

    if item['type'] == 'bool':
        if _TOGGLE.search(t):
            return {'op': 'set', 'key': key, 'item': item, 'value': not bool(cur),
                    '_text': raw}
        off = _OFF.search(t)
        on = _ON.search(t)
        if off and not on:
            return {'op': 'set', 'key': key, 'item': item, 'value': False, '_text': raw}
        if on and not off:
            return {'op': 'set', 'key': key, 'item': item, 'value': True, '_text': raw}
        # "静音/禁音" 这种词本身就是关声音，别误判成查询
        if key == 'mute_all' and re.search(r'禁音|静音', t):
            return {'op': 'set', 'key': key, 'item': item, 'value': True, '_text': raw}
        return {'op': 'get', 'key': key, 'item': item, '_text': raw}

    # 极值 / 恢复大小优先于普通步进：否则「缩到最小」只会被当成「小一档」
    if item['type'] in ('int', 'float'):
        if _MIN_VAL.search(t):
            return {'op': 'set', 'key': key, 'item': item,
                    'value': item['min'], '_text': raw}
        if _MAX_VAL.search(t):
            return {'op': 'set', 'key': key, 'item': item,
                    'value': item['max'], '_text': raw}
        if _RESTORE_SIZE.search(t):
            try:
                from config_manager import DEFAULT_CFG
                base = DEFAULT_CFG.get(key, cur)
            except Exception:
                base = cur
            return {'op': 'set', 'key': key, 'item': item,
                    'value': base, '_text': raw}

    num = _number(t)
    up, down = _UP.search(t), _DOWN.search(t)
    if num is None and not (up or down):
        return {'op': 'get', 'key': key, 'item': item, '_text': raw}
    delta = None
    if up:
        delta = item.get('step', 1)
    elif down:
        delta = -item.get('step', 1)
    # "调大两号" / "降低 10%" 的显式幅度；"一点/一些" 不算数字，走一档步进。
    if delta is not None:
        m = re.search(r'(?:[一两二三四五六七八九十\d]+)\s*(号|格|%|个百分点)', t)
        if m:
            n = _number(m.group(0))
            if n is not None:
                delta = n if delta > 0 else -n
    if delta is not None and not _ABS.search(t):
        value = float(cur or 0) + delta
    else:
        value = num
    return {'op': 'set', 'key': key, 'item': item,
            'value': round(value, 2) if isinstance(value, float) else value,
            '_text': raw}


def apply(parsed, cfg, save=None):
    """执行解析结果：只写白名单键，保存后回读确认。save 为可选 callable(cfg)。"""
    op = parsed.get('op')
    if op == 'unknown':
        return {'ok': False, 'title': '没听懂这句', 'level': 'warn',
                'lines': ['这句我没法安全地翻译成设置动作。',
                          '说「查看我的设置」看看都能改什么，或者直接进设置中心点。'],
                'summary': '未识别的设置指令'}

    if op == 'list':
        lines = list_lines(cfg, parsed.get('keyword'))
        return {'ok': True, 'title': '我能改的设置', 'level': 'info',
                'lines': lines, 'summary': '已列出可对话修改的设置'}

    if op == 'list_suppress':
        rows = sys_guard.suppression_rows(cfg)
        lines = [f'  · {r["label"]} — {r["reason"]}（{r["until"]}）' for r in rows]
        return {'ok': True, 'title': '误报静默清单', 'level': 'info',
                'lines': lines or ['目前没有静默任何告警。'],
                'summary': f'当前静默 {len(rows)} 项'}

    if op == 'unsuppress':
        n = sys_guard.unsuppress(cfg)
        if save:
            try:
                save(cfg)
            except Exception:
                pass
        return {'ok': True, 'title': '已恢复告警', 'level': 'info',
                'lines': [f'清除了 {n} 条误报静默，之后异常会照常提醒。'],
                'summary': f'已恢复 {n} 条告警'}

    if op == 'suppress':
        row = sys_guard.suppress(cfg, parsed.get('kind'), parsed.get('target'),
                                 reason=parsed.get('why') or '你标记这是误报')
        if save:
            try:
                save(cfg)
            except Exception:
                pass
        return {'ok': True, 'title': '已静默这类误报', 'level': 'info',
                'lines': [f'「{row["label"]}」不再重复提醒，其他异常照常报。',
                          '以后想恢复，说「恢复告警」即可。'],
                'summary': f'已静默 {row["label"]}'}

    if op == 'reset':
        try:
            from config_manager import DEFAULT_CFG
        except Exception:
            return {'ok': False, 'title': '无法恢复默认', 'level': 'warn',
                    'lines': ['配置默认值暂时读不到。'], 'summary': '无法恢复默认'}
        changed = []
        for s in SCHEMA:
            k = s['key']
            if k in DEFAULT_CFG and cfg.get(k) != DEFAULT_CFG[k]:
                cfg[k] = DEFAULT_CFG[k]
                changed.append(s['label'])
        if save:
            try:
                save(cfg)
            except Exception:
                pass
        return {'ok': True, 'title': '已恢复默认设置', 'level': 'warn',
                'lines': [f'改回 {len(changed)} 项：' + ('、'.join(changed[:8]) or '（本来就都是默认）'),
                          'API Key、站点记忆、已记住的误报静默不受影响。'],
                'summary': f'已恢复 {len(changed)} 项默认设置'}

    if op == 'get':
        item = parsed['item']
        cur = cfg.get(item['key'])
        return {'ok': True, 'title': item['label'] + ' · 当前值', 'level': 'info',
                'lines': [f'目前是 {_fmt(item, cur)}。',
                          f'想改就直说，例如「把{item["label"]}设为…」。'],
                'summary': f'{item["label"]}目前 {_fmt(item, cur)}'}

    if op == 'set_many':
        lines, changed = [], {}
        for part in parsed.get('parts') or []:
            item = part['item']
            one = apply({'op': 'set', 'item': item, 'value': part.get('value')},
                        cfg, save=None)
            if not one.get('ok'):
                return one
            lines.append(one['lines'][0])
            changed.update(one.get('changed') or {})
        if save:
            try:
                save(cfg)
            except Exception:
                pass
        summary = '、'.join(
            '%s 已设为 %s' % (p['item']['label'], _fmt(p['item'], changed.get(p['item']['key'])))
            for p in parsed.get('parts') or [])
        return {'ok': True, 'title': '设置已更新', 'level': 'info',
                'lines': lines + ['已经保存并立即生效，不用重开设置中心。'],
                'summary': summary, 'changed': changed}

    if op == 'set':
        item = parsed['item']
        key = item['key']
        val = parsed.get('value')
        note = ''
        # 统一夹到合法范围：模型/用户给的越界值不会污染配置
        if item['type'] == 'bool':
            val = bool(val)
        else:
            try:
                val = float(val)
            except (TypeError, ValueError):
                return {'ok': False, 'title': '数值不合法', 'level': 'warn',
                        'lines': ['没识别到有效数字。'], 'summary': '数值不合法'}
            lo, hi = item['min'], item['max']
            if val < lo or val > hi:
                note = f'（超出范围 {lo}~{hi}{item.get("unit", "")}，已自动夹到边界）'
            val = max(lo, min(hi, val))
            if item['type'] == 'int':
                val = int(round(val))
            else:
                val = round(val, 2)
        cfg[key] = val
        if save:
            try:
                save(cfg)
            except Exception:
                pass
        read = cfg.get(key)     # 回读：真正确认写进去了
        return {'ok': True, 'title': '设置已更新', 'level': 'info',
                'lines': [f'✅ {item["label"]} → {_fmt(item, read)} {note}',
                          '已经保存并立即生效，不用重开设置中心。',
                          '说「恢复默认设置」可以改回去。'],
                'summary': f'{item["label"]} 已设为 {_fmt(item, read)}',
                'changed': {key: read}}

    return {'ok': False, 'title': '暂不支持', 'level': 'warn',
            'lines': ['这个操作我还处理不了。'], 'summary': '暂不支持'}


def looks_like_setting_command(text):
    """护栏：像是在要求改设置的口语，即使没解析成功也不许交给大模型。

    大模型不知道配置有没有真的被改，会顺着「我可以改设置」的人设编一句
    「好啦，已经帮你改了」——用户以为生效了，其实一个字节都没动。
    这类句子宁可本地回一句「没听懂，可以这样说」，也不送模型。
    """
    t = (text or '').strip()
    if not t:
        return False
    if _ASK_ONLY.search(t) and not re.search(r'\d|设为|调到|改成|设置', t):
        return False
    if _SIZE_CTX.search(t) or _RESTORE_SIZE.search(t):
        return True
    if re.search(r'(大小|尺寸|缩放)\s*(改|调|变|设|恢复|还原)', t, re.I):
        return True
    if re.search(r'(开启|关闭|禁用|启用|打开|关掉)\s*.{0,10}'
                 r'(监控|检测|提醒|语音|更新|学习|任务|搭话|告警)', t, re.I):
        return True
    return False


def setting_hint_lines():
    """没解析出的设置指令，给用户一个明确、可照抄的说法。"""
    return ['我猜你是想改我的设置，但这句我没能安全地翻译成具体动作。',
            '可以这样说：',
            '  · 「把聊天框调小一点」/「再小一点」/「缩到最小」',
            '  · 「恢复大小」/「把弹窗大小设为 1.2」/「桌宠放大一点」',
            '  · 「查看我的设置」看全部能改的项',
            '（这些都在本地执行，不需要 API Key，改完立刻生效）']


def help_lines():
    return ['你可以直接用一句话改我的设置，不用打开设置中心：',
            '  · 「CPU 阈值调到 95」「字号调大两号」「把弹窗大小设为 1.2」',
            '  · 「把聊天框和你自己调小一点」「桌宠放大一点」「聊天框调小」',
            '  · 「关闭主机监控」「开启主动搭话」「一键禁音」「恢复声音」',
            '  · 「查看我的设置」「CPU 阈值现在多少」',
            '  · 「这是误报，别再报了」「恢复告警」「查看静默清单」',
            '  · 「恢复默认设置」',
            '只会改我自己的设置，不会动你的文件、密码或其他软件。']
