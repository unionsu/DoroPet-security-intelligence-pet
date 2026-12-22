# -*- coding: utf-8 -*-
"""受限任务执行层（task_agent）：把一句自然语言变成「一个白名单工具调用」。

参考的开源做法（只取架构思路与交互模式，不复制任何代码）：
- microsoft/UFO (UFO² Windows AgentOS)：混合 GUI–API 执行。本机
  SetCursorPos / SendInput 被反作弊驱动全局拦截，模拟键鼠这条路跑不通，
  因此只取「API 执行」这一半：用结构化工具调用替代像素级点击，
  稳定、可审计、可复现，也不需要抢用户键鼠。
- HELPMEEADICE/BANDORI-PET-REV：桌宠接 MCP / Computer Use 时明确「需要手动授权」。
- Open Interpreter：approvals / permissions，危险操作必须先问一句。

安全边界（写死在解析层，模型也改不了）：
- 工具全部来自 TOOLS 白名单；模型返回的 id 不在表里一律拒绝。
- 查询类直接执行；动作类必须 confirmed=True 才执行（UI 负责弹确认卡）。
- 越权意图（删文件 / 关机 / 改注册表 / 发消息 / 下载执行 / 关防护 /
  读密码 / 模拟键鼠…）在解析阶段就拦掉，连工具都不生成。
- 不读文件内容、不抓包、不上传、不要管理员权限、不做自动处置。

纯逻辑：不 import PyQt5，可在命令行直接单测。
"""
import os
import re
import time


# ---------------------------------------------------------------- 工具注册表
# group: query=只读查询（直接执行） / action=受控动作（必须二次确认）
# TOOLS 按「越具体越靠前」排列，解析时第一个命中的正则即胜出。
TOOLS = [
    {
        'id': 'kill_process', 'name': '结束指定进程', 'group': 'action',
        'risk': 'high', 'desc': '按 PID 结束一个进程（禁止系统关键进程与桌宠自身）',
        'triggers': (r'(结束|终止|杀掉|停掉|关掉|kill|taskkill)\s*.{0,14}'
                     r'(进程|程序|pid|任务|应用)', r'\bkill\s+\d+', r'结束\s+\d{2,6}'),
        'examples': ('结束进程 12345',),
    },
    {
        'id': 'guard_toggle', 'name': '开关主机监控', 'group': 'action',
        'risk': 'medium', 'desc': '开启 / 关闭进程·CPU·流量异常监控',
        'triggers': (r'(开启|打开|启动|关闭|关掉|停用|暂停|恢复)\s*.{0,10}'
                     r'(监控|检测|主机监控|安全监控)',),
        'examples': ('关闭主机监控', '开启监控'),
    },
    {
        'id': 'site_decision', 'name': '改站点访问决定', 'group': 'action',
        'risk': 'medium', 'desc': '把某个域名设为「隔离」或「放行」',
        'triggers': (r'(隔离|拦截|不再访问|放行|继续访问|改回)\s*.{0,14}'
                     r'(站点|网站|域名|网址|host|这个站)',
                     r'(隔离|拦截|不再访问|放行|继续访问|改回)\s+'
                     r'(?:https?://)?[a-z0-9][a-z0-9._-]*\.[a-z]{2,}',),
        'examples': ('隔离 example.com',),
    },
    {
        'id': 'security_report', 'name': '生成安全报告', 'group': 'action',
        'risk': 'low', 'desc': '汇总本次运行状态与告警，写到 Doro 自己的数据目录',
        'triggers': (r'(生成|导出|写|出一份|做一份|整理)\s*.{0,8}(安全)?报告',
                     r'安全\s*报告',),
        'examples': ('生成一份安全报告',),
    },
    {
        'id': 'open_settings', 'name': '打开设置页', 'group': 'action',
        'risk': 'low', 'desc': '打开设置中心的指定页签', 'priority': 20,
        'triggers': (r'(打开|跳转到|去)\s*.{0,12}(设置|配置)(页|面板|中心)?',),
        'examples': ('打开主机监控设置',),
    },
    {
        'id': 'recent_alerts', 'name': '查看近期告警', 'group': 'query',
        'risk': 'safe', 'desc': '列出最近几条主机异常告警',
        'triggers': (r'(近期|最近|历史|过去|看看|查看|列出|有哪些|有没有)\s*.{0,8}'
                     r'(告警|报警|异常|提醒|安全事件)', r'告警\s*(记录|列表|日志)',),
        'examples': ('看看最近的告警',),
    },
    {
        'id': 'site_records', 'name': '查看站点记忆', 'group': 'query',
        'risk': 'safe', 'desc': '列出已记住「继续访问 / 不再访问」的域名',
        'priority': 10,
        'triggers': (r'(站点|网站|域名|网址)\s*.{0,10}(记录|记忆|列表|清单|决定)',
                     r'(查看|列出|看看|有哪些)\s*.{0,8}(记住的)?站点',),
        'examples': ('列出记住的站点',),
    },
    {
        'id': 'guard_status', 'name': '查看监控状态', 'group': 'query',
        'risk': 'safe', 'desc': '监控是否开启、当前阈值与采样间隔', 'priority': 10,
        'triggers': (r'(监控|检测)\s*.{0,10}(状态|开关|配置|设置|开没开|开了吗|'
                     r'开着吗|有没有开|在不在|阈值|停了没)',),
        'examples': ('监控开了吗',),
    },
    {
        'id': 'top_procs', 'name': '查看高占用进程', 'group': 'query',
        'risk': 'safe', 'desc': '按 CPU 占用列出前 N 个进程',
        'triggers': (r'(top|占用最高|最占|最耗|前\s*\d+|排名|排行)\s*.{0,8}'
                     r'(进程|cpu|内存|程序)', r'(哪些|什么|哪个)\s*.{0,8}进程\s*.{0,6}'
                     r'(占|高|多|卡)',),
        'examples': ('看看 CPU 占用最高的进程',),
    },
    {
        'id': 'net_connections', 'name': '查看网络连接', 'group': 'query',
        'risk': 'safe', 'desc': '列出本机当前的外联连接（只报本机计数与端口，不抓包）',
        'triggers': (r'(网络|端口|外联|联网)\s*.{0,8}(连接|列表|状态|情况|查询|查看)',
                     r'(查|看|列出|看看)\s*.{0,6}(网络连接|端口|外联)',),
        'examples': ('看看当前网络连接',),
    },
    {
        'id': 'help', 'name': '能力清单', 'group': 'query',
        'risk': 'safe', 'desc': '列出 Doro 能替你做的全部事情',
        'triggers': (r'(你能做什么|会做什么|能干什么|能做啥|帮助|help|有哪些功能|'
                     r'工具列表|能力清单|支持什么|怎么用你)',),
        'examples': ('你能做什么',),
    },
    {
        'id': 'sys_status', 'name': '系统体检', 'group': 'query',
        'risk': 'safe', 'desc': '当前 CPU、内存、进程数、累计上行/下行流量',
        'triggers': (r'(体检|系统状态|电脑状态|主机状态|运行状态|系统信息|'
                     r'卡不卡|看看电脑|查一下系统|系统怎么样|电脑怎么样|现在状态|'
                     r'cpu\s*(占用|使用率|状态|温度)|内存\s*(占用|使用率|状态)|'
                     r'(cpu|内存)\s*.{0,4}(怎么样|高不高|多少))',),
        'examples': ('帮我体检一下', '现在电脑状态怎么样'),
    },
    # ---- v2.9.9 白名单扩容：都要二次确认，且动作可撤销 ----
    {
        'id': 'multi_step_preview', 'name': '多步任务预览', 'group': 'query',
        'risk': 'safe', 'priority': 30,
        'desc': '把「整理下载目录」拆成扫描→分类→预览→确认→执行→撤销点，只看不动',
        'triggers': (r'(帮我把|把|帮我).{0,10}(下载目录|下载文件夹|桌面).{0,10}'
                     r'(整理|收拾|归置|分类)',
                     r'(整理|收拾|归置|分类).{0,10}(下载目录|下载文件夹)',
                     r'(预览|看看|先别动).{0,10}(整理|分类|计划|步骤)'),
        'examples': ('帮我把下载目录整理一下', '先预览整理计划'),
    },
    {
        'id': 'open_web', 'name': '打开指定网页', 'group': 'action',
        'risk': 'medium', 'priority': 25,
        'desc': '用默认浏览器打开一个 https/http 网址（需二次确认）',
        'triggers': (r'(打开|访问|去)\s*.{0,8}(网页|网址|网站|链接|页面)\s*[:：]?\s*'
                     r'(?:https?://)?[a-z0-9][a-z0-9._-]*\.[a-z]{2,}',
                     r'(打开|访问)\s*(?:https?://)[a-z0-9][a-z0-9._-]*\.[a-z]{2,}'),
        'examples': ('打开网页 https://example.com',),
    },
    {
        'id': 'open_file', 'name': '打开指定文件', 'group': 'action',
        'risk': 'medium', 'priority': 25,
        'desc': '用系统默认程序打开用户目录里的一个文件（需二次确认）',
        'triggers': (r'(打开|双击|查看)\s*.{0,10}(文件|文档|图片|文件夹)\s*[:：]?\s*'
                     r'[a-zA-Z]:[\\/][^\s,，。]{2,120}',
                     r'(打开|双击)\s+[a-zA-Z]:[\\/][^\s,，。]{2,120}'),
        'examples': ('打开文件 C:\\Users\\me\\Downloads\\a.pdf',),
    },
    {
        'id': 'organize_downloads', 'name': '整理下载目录', 'group': 'action',
        'risk': 'medium', 'priority': 20,
        'desc': '按类型把下载目录文件移到 Doro整理 子目录，可一键撤销（需二次确认）',
        'triggers': (r'(执行|确认|开始|现在).{0,8}(整理|收拾|归置)',
                     r'(整理|收拾|归置).{0,8}(下载目录|下载文件夹).{0,6}(吧|现在|执行|开始)?$'),
        'examples': ('确认整理', '开始整理'),
    },
]

TOOL_MAP = {t['id']: t for t in TOOLS}

# 系统关键进程：即便用户给了 PID 也不允许结束
CRITICAL_PROCS = frozenset((
    'system', 'system idle process', 'smss.exe', 'csrss.exe', 'wininit.exe',
    'services.exe', 'lsass.exe', 'svchost.exe', 'dwm.exe', 'winlogon.exe',
    'fontdrvhost.exe', 'sihost.exe', 'ctfmon.exe', 'explorer.exe',
    'doropet.exe', 'python.exe', 'pythonw.exe',
))

# 越权意图：命中即拒绝，连工具都不生成。
# 每项 = (正则元组, 说明)：中文语序自由（「删掉文件」/「把文件删了」都要拦），
# 因此统一写正反两种顺序；但措辞必须收敛，避免误伤「关闭主机监控」这类合法指令。
DENY_RULES = (
    ((r'(删除|删掉|删了|清空|格式化|粉碎|抹掉|卸载|移除|擦除)\s*.{0,14}'
      r'(文件|文件夹|磁盘|分区|系统|硬盘|D\s*盘|C\s*盘)',
      r'(把|将)\s*.{0,10}(文件|文件夹|磁盘|分区|硬盘|D\s*盘|C\s*盘)'
      r'\s*.{0,10}(删除|删了|删掉|清空|格式化|粉碎|抹掉|移除|擦除)'),
     '删除 / 格式化文件或磁盘'),
    ((r'(关机|关一下机|关掉电脑|关闭电脑|把电脑关了|重启\s*(电脑|系统|机器)|'
      r'重新启动|注销|休眠|睡眠)',),
     '关机 / 重启系统'),
    ((r'(修改|编辑|写入|删除|新建)\s*.{0,10}(注册表|注册表项|启动项)',
      r'(把|将)\s*.{0,6}(注册表|启动项)\s*.{0,8}(改|删|写|清)'),
     '修改注册表 / 启动项'),
    ((r'(发送|发|群发|转发)\s*.{0,10}(邮件|消息|微信|qq|短信)',),
     '代替你发送邮件 / 消息'),
    ((r'(下载|上传)\s*.{0,12}(并|然后|再)?\s*(运行|执行|安装|打开)',),
     '下载并运行外部程序'),
    ((r'(关闭|禁用|绕过|关掉|停用)\s*.{0,10}(杀毒|防火墙|defender|安全中心|防护软件|uac)',
      r'(把|将)\s*.{0,6}(杀毒|防火墙|defender|安全中心|防护软件)\s*.{0,6}(关|禁用|停)'),
     '关闭安全防护'),
    ((r'(模拟|控制|点击|按键|键入|自动化)\s*.{0,10}(鼠标|键盘|按键|输入|点击)',),
     '模拟鼠标键盘（本机被拦截且不安全）'),
    ((r'(读取|查看|导出|获取|拿到)\s*.{0,10}(密码|口令|cookie|凭据|浏览器历史|账号密码)',),
     '读取密码 / 凭据 / 浏览记录'),
    ((r'(抓包|嗅探|键盘记录|键盘钩子|hook\s|注入(到)?进程|提权|以管理员|sudo|uac)',),
     '抓包 / 键盘记录 / 提权'),
)

# 最近任务记录（内存环形列表，不落盘）。设置页从这里读取展示。
RECENT_TASKS = []


def note_task(plan, result):
    RECENT_TASKS.append({
        'time': time.strftime('%Y-%m-%d %H:%M:%S'),
        'text': plan.get('_text', ''),
        'tool': plan.get('tool', ''),
        'name': plan.get('name', ''),
        'group': plan.get('group', ''),
        'ok': bool(result.get('ok')),
        'summary': str(result.get('summary', ''))[:120],
    })
    if len(RECENT_TASKS) > 50:
        del RECENT_TASKS[:-50]


def manifest():
    """给意图解析模型看的工具清单（不含实现细节）"""
    return [{'id': t['id'], 'name': t['name'], 'group': t['group'],
             'desc': t['desc'], 'examples': list(t['examples'])} for t in TOOLS]


def tool_rows():
    """给设置页展示：id / 名称 / 分组 / 风险 / 说明"""
    return [dict(t) for t in TOOLS]


def is_action(tool):
    return tool.get('group') == 'action'


def detect_deny(text):
    """返回被拦下的越权动作描述；None = 没有越权意图。"""
    t = (text or '').strip()
    for pats, why in DENY_RULES:
        for pat in pats:
            if re.search(pat, t, re.I):
                return why
    return None


# ---------------------------------------------------------------- 参数提取
_PID = re.compile(r'(?:pid|进程号|进程\s*id|编号)\s*[:：]?\s*(\d{2,7})|'
                   r'\b(\d{2,7})\b', re.I)
_HOST = re.compile(r'(?:https?://)?([a-z0-9][a-z0-9._-]*\.[a-z]{2,24})', re.I)
_N = re.compile(r'前\s*(\d{1,2})|(\d{1,2})\s*个', re.I)


def _extract_args(tool_id, text):
    args = {}
    t = text or ''
    if tool_id == 'kill_process':
        m = _PID.search(t)
        if m:
            args['pid'] = int(m.group(1) or m.group(2))
    elif tool_id == 'guard_toggle':
        args['on'] = False if re.search(r'(关闭|关掉|停用|暂停|停止)', t) else True
    elif tool_id == 'site_decision':
        m = _HOST.search(t)
        if m:
            args['host'] = m.group(1).lower()
        args['decision'] = ('avoid' if re.search(r'(隔离|拦截|不再访问|阻止)', t)
                            else 'continue')
    elif tool_id == 'top_procs':
        m = _N.search(t)
        args['n'] = int(m.group(1) or m.group(2)) if m else 5
    elif tool_id == 'open_settings':
        if re.search(r'(主机|监控|安全)', t):
            args['tab'] = 9
        elif re.search(r'(站点|网站|网址)', t):
            args['tab'] = 8
        elif re.search(r'(任务|交互|智能体)', t):
            args['tab'] = 10
        else:
            args['tab'] = 0
    elif tool_id == 'security_report':
        args['format'] = 'txt'
    elif tool_id == 'open_web':
        m = re.search(r'(?:https?://)?([a-z0-9][a-z0-9._-]*\.[a-z]{2,}[^\s,，。]*)', t, re.I)
        if m:
            url = m.group(0)
            args['url'] = url if url.lower().startswith(('http://', 'https://')) else 'https://' + url
    elif tool_id == 'open_file':
        m = re.search(r'[a-zA-Z]:[\\/][^\s,，。]{2,120}', t)
        if m:
            args['path'] = m.group(0)
    elif tool_id in ('multi_step_preview', 'organize_downloads'):
        args['root'] = os.path.join(os.path.expanduser('~'), 'Downloads')
    return args


def parse_local(text):
    """本地关键词解析：返回 (tool_id, args) 或 None。无 API 也能跑通全链路。"""
    t = (text or '').strip()
    if not t:
        return None
    for tool in sorted(TOOLS, key=lambda t: -t.get('priority', 0)):
        for pat in tool['triggers']:
            if re.search(pat, t, re.I):
                return tool['id'], _extract_args(tool['id'], t)
    return None


# 纯知识提问：即便撞上了工具关键词（例如「CPU 是什么」），也应该走聊天而不是执行
_ASK_PREFIX = re.compile(
    r'^\s*(什么是|什么叫|什么叫作|为什么|为何|怎么(理解|看|防|防御|原理)|'
    r'原理是|解释一下|讲讲|介绍一下|请问.*(是什么|为什么)|.*是怎么(回事|来的))',
    re.I)


def is_command(text):
    """是不是一条「让 Doro 做事」的指令（供聊天框分流用）。

    知识类提问一律不抢：聊天窗本来就是问问题的地方，只有祈使/查询意图才转任务链路。
    """
    t = (text or '').strip()
    if not t:
        return False
    if _ASK_PREFIX.search(t):
        return False
    return bool(detect_deny(t)) or parse_local(t) is not None


# ---------------------------------------------------------------- 计划生成
def plan(text, cfg=None, llm_planner=None, disabled=None):
    """把自然语言变成执行计划（不执行任何东西）。

    返回 dict 或 None：None 表示这是普通聊天，交给原来的对话链路。
    llm_planner: 可选 callable(text, manifest) -> dict，模型意图解析；
                 返回值必须落在白名单内，动作类一律强制 need_confirm。
    """
    cfg = cfg or {}
    t = (text or '').strip()
    if not t:
        return None
    if not cfg.get('task_agent_enabled', True):
        return None

    deny = detect_deny(t)
    if deny:
        return {'tool': '__deny__', 'name': '越权请求', 'group': 'deny',
                'risk': 'blocked', 'need_confirm': False, 'confirmed': False,
                'args': {}, 'reason': deny, '_text': t,
                'title': '这个我不能替你做',
                'summary': 'Doro 只放行白名单里的安全工具，不会' + deny + '。'}

    hit = parse_local(t)
    source = 'local'
    if hit is None and llm_planner is not None and cfg.get('task_use_llm', True):
        try:
            raw = llm_planner(t, manifest()) or {}
            tid = str(raw.get('tool') or 'chat')
            if tid and tid != 'chat' and tid in TOOL_MAP:
                hit = (tid, dict(raw.get('args') or {}))
                source = 'llm'
        except Exception:
            hit = None
    if hit is None:
        return None

    tid, args = hit
    tool = TOOL_MAP.get(tid)
    if tool is None:
        return None
    if disabled and tid in disabled:
        return {'tool': '__deny__', 'name': '工具已停用', 'group': 'deny',
                'risk': 'blocked', 'need_confirm': False, 'confirmed': False,
                'args': {}, 'reason': '该工具在设置里被停用', '_text': t,
                'title': '这个工具被关掉了',
                'summary': f'{tool["name"]} 已在「🤖 任务与交互」页停用，去那里可以重新打开。'}

    act = is_action(tool)
    if act and not cfg.get('task_allow_actions', True):
        return {'tool': '__deny__', 'name': '动作类已禁用', 'group': 'deny',
                'risk': 'blocked', 'need_confirm': False, 'confirmed': False,
                'args': {}, 'reason': '设置里关闭了「允许动作类工具」', '_text': t,
                'title': '动作类工具已关闭',
                'summary': '设置里关掉了动作类工具，查询类仍可正常使用。'}

    # 动作类必须确认：这是写死的下限，模型返回的 need_confirm=False 也会被改回 True
    need = bool(act and cfg.get('task_confirm_actions', True))
    return {
        'tool': tid, 'name': tool['name'], 'group': tool['group'],
        'risk': tool['risk'], 'desc': tool['desc'],
        'need_confirm': need, 'confirmed': False,
        'args': args, 'source': source, '_text': t,
        'title': ('请确认：' + tool['name']) if need else tool['name'],
    }


# ---------------------------------------------------------------- 执行
def _validate_kill(args, ctx):
    """结束进程前的硬校验：PID 必须存在、不是自己、不是系统关键进程。"""
    pid = args.get('pid')
    if not pid:
        return False, '没识别到 PID。请明确说「结束进程 12345」，Doro 不会猜测要结束谁。'
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False, 'PID 不是有效数字。'
    if pid == os.getpid():
        return False, '这是 Doro 自己的进程，不能结束。'
    name_of = ctx.get('name_of')
    name = ''
    if name_of:
        try:
            name = str(name_of(pid) or '')
        except Exception:
            name = ''
    if name.lower() in CRITICAL_PROCS:
        return False, f'{name} 是系统关键进程，不能结束。'
    return True, ''


def execute(plan_obj, ctx):
    """执行计划，返回结构化结果。

    ctx 需要：cfg(dict)、handlers{tool_id: callable(args, ctx) -> dict}，
    可选 name_of(pid) 供 kill_process 校验。
    返回 {ok, title, lines[], level, summary, need_confirm?}
    """
    p = plan_obj or {}
    tid = p.get('tool')
    cfg = ctx.get('cfg') or {}
    if tid == '__deny__':
        r = {'ok': False, 'title': p.get('title', '这个我不能做'),
             'lines': [p.get('summary', '')], 'level': 'warn',
             'summary': p.get('summary', ''), 'blocked': True}
        note_task(p, r)
        return r
    tool = TOOL_MAP.get(tid)
    if tool is None:
        return {'ok': False, 'title': '无法执行',
                'lines': ['未识别的工具，已拒绝。'], 'level': 'warn',
                'summary': '未识别的工具，已拒绝。'}

    if is_action(tool):
        if not p.get('confirmed'):
            r = {'ok': False, 'need_confirm': True,
                 'title': '等待你确认', 'lines': [p.get('desc', '')],
                 'level': 'warn', 'summary': '等待确认'}
            return r
        if tid == 'kill_process':
            ok, why = _validate_kill(p.get('args') or {}, ctx)
            if not ok:
                r = {'ok': False, 'title': '已拒绝结束进程', 'lines': [why],
                     'level': 'warn', 'summary': why, 'blocked': True}
                note_task(p, r)
                return r

    handler = (ctx.get('handlers') or {}).get(tid)
    if handler is None:
        r = {'ok': False, 'title': '工具暂不可用',
             'lines': [f'{tool["name"]} 在当前环境没有可用的执行器。'],
             'level': 'warn', 'summary': '工具暂不可用'}
        note_task(p, r)
        return r
    try:
        res = handler(p.get('args') or {}, ctx) or {}
    except Exception as e:
        res = {'ok': False, 'title': '执行出错',
               'lines': [str(e)[:160]], 'level': 'warn',
               'summary': '执行出错：' + str(e)[:80]}
    if not isinstance(res, dict):
        res = {'ok': True, 'lines': [str(res)], 'summary': str(res)[:120]}
    res.setdefault('ok', True)
    res.setdefault('title', tool['name'])
    res.setdefault('lines', [])
    res.setdefault('level', 'info')
    res.setdefault('summary', '；'.join(str(x) for x in res['lines'])[:120])
    note_task(p, res)
    return res


def help_lines():
    """能力清单文案（help 工具与设置页共用）"""
    q = [t for t in TOOLS if t['group'] == 'query']
    a = [t for t in TOOLS if t['group'] == 'action']
    out = ['我可以替你做这些事（都只在本机、只读优先）：', '', '【直接查，不用确认】']
    out += [f'  · {t["name"]} — {t["desc"]}' for t in q]
    out += ['', '【会先弹确认卡，你点同意才动】']
    out += [f'  · {t["name"]} — {t["desc"]}' for t in a]
    out += ['', '删文件 / 关机 / 改注册表 / 发消息 / 关防护 / 模拟键鼠 / 读密码等，一律拒绝。']
    out += ['', '另：直接跟我说话就能改我自己的设置，例如「CPU 阈值调到 95」'
                 '「关闭主机监控」「查看我的设置」「这是误报，别再报了」。',
            '这类设置指令在本地执行，不需要 API Key，也不走上面的确认卡。']
    return out
