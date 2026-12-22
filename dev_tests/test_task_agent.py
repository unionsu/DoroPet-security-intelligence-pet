# -*- coding: utf-8 -*-
"""受限任务执行层（task_agent）纯逻辑单测：不启动 GUI、不模拟键鼠、不联网。"""
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
SRC = os.path.join(ROOT, 'work', 'doro_pet')
sys.path.insert(0, SRC)

import task_agent as ta          # noqa: E402

PASS, FAIL = [], []


def check(name, cond, extra=''):
    (PASS if cond else FAIL).append(name)
    print(('  OK  ' if cond else '  FAIL ') + name + (('  -> ' + str(extra)) if extra else ''))


def fresh(**kw):
    cfg = {'task_agent_enabled': True, 'task_use_llm': True,
           'task_confirm_actions': True, 'task_allow_actions': True}
    cfg.update(kw)
    return cfg


def handlers(**over):
    h = {
        'sys_status': lambda a, c: {'ok': True, 'lines': ['CPU 12%', '进程 188 个']},
        'top_procs': lambda a, c: {'ok': True, 'lines': ['idea64.exe 8.1%']},
        'recent_alerts': lambda a, c: {'ok': True, 'lines': ['最近无告警']},
        'site_records': lambda a, c: {'ok': True, 'lines': ['example.com → 继续访问']},
        'guard_status': lambda a, c: {'ok': True, 'lines': ['监控开启，间隔 5 秒']},
        'net_connections': lambda a, c: {'ok': True, 'lines': ['本机 3 条外联']},
        'help': lambda a, c: {'ok': True, 'lines': ta.help_lines()},
        'kill_process': lambda a, c: {'ok': True, 'lines': ['已结束 PID %s' % a.get('pid')]},
        'guard_toggle': lambda a, c: {'ok': True, 'lines': ['监控已' + ('开' if a.get('on') else '关')]},
        'site_decision': lambda a, c: {'ok': True, 'lines': ['%s → %s' % (a.get('host'), a.get('decision'))]},
        'security_report': lambda a, c: {'ok': True, 'lines': ['报告已写入']},
        'open_settings': lambda a, c: {'ok': True, 'lines': ['已打开设置页 %s' % a.get('tab')]},
    }
    h.update(over)
    return h


print('=== 1. 工具注册表完整性 ===')
ids = [t['id'] for t in ta.TOOLS]
check('工具数量 >= 12', len(ta.TOOLS) >= 12, len(ta.TOOLS))
check('工具 id 不重复', len(ids) == len(set(ids)))
check('每个工具有名称/分组/说明/示例/触发词',
      all(t.get('name') and t.get('group') in ('query', 'action')
          and t.get('desc') and t.get('examples') and t.get('triggers')
          for t in ta.TOOLS))
check('动作类与查询类都有',
      any(t['group'] == 'action' for t in ta.TOOLS)
      and any(t['group'] == 'query' for t in ta.TOOLS))
check('manifest 不含实现代码字段',
      all(set(t.keys()) == {'id', 'name', 'group', 'desc', 'examples'}
          for t in ta.manifest()))
check('tool_rows 可用于设置页', len(ta.tool_rows()) == len(ta.TOOLS))

print('\n=== 2. 本地意图解析（无 API 也能跑） ===')
local_cases = [
    ('帮我体检一下', 'sys_status'),
    ('现在电脑状态怎么样', 'sys_status'),
    ('看看 CPU 占用最高的进程', 'top_procs'),
    ('列出前 3 个占用最高的进程', 'top_procs'),
    ('看看最近的告警', 'recent_alerts'),
    ('列出记住的站点', 'site_records'),
    ('监控开了吗', 'guard_status'),
    ('看看当前网络连接', 'net_connections'),
    ('你能做什么', 'help'),
    ('结束进程 12345', 'kill_process'),
    ('关闭主机监控', 'guard_toggle'),
    ('隔离 example.com', 'site_decision'),
    ('生成一份安全报告', 'security_report'),
    ('打开主机监控设置', 'open_settings'),
]
for text, want in local_cases:
    got = ta.parse_local(text)
    check('解析「%s」→ %s' % (text, want), got is not None and got[0] == want,
          got[0] if got else None)
check('普通聊天不误判为指令（你好呀）', not ta.is_command('你好呀，今天怎么样'))
check('安全知识咨询不误判（什么是 SQL 注入）', ta.parse_local('什么是 SQL 注入') is None)

print('\n=== 3. 参数提取 ===')
check('kill 取到 PID', ta.parse_local('结束进程 12345')[1].get('pid') == 12345)
check('kill 支持 pid: 写法', ta.parse_local('结束 pid: 4321')[1].get('pid') == 4321)
check('guard_toggle 关闭 → on=False',
      ta.parse_local('关闭主机监控')[1].get('on') is False)
check('guard_toggle 开启 → on=True',
      ta.parse_local('开启监控')[1].get('on') is True)
check('site_decision 取到 host 与 avoid',
      ta.parse_local('隔离 paypa1.tk')[1] == {'host': 'paypa1.tk', 'decision': 'avoid'})
check('site_decision 放行 → continue',
      ta.parse_local('继续访问 example.com')[1].get('decision') == 'continue')
check('top_procs 取到 n', ta.parse_local('列出前 3 个占用最高的进程')[1].get('n') == 3)
check('open_settings 主机 → tab 9',
      ta.parse_local('打开主机监控设置')[1].get('tab') == 9)

print('\n=== 4. 越权意图拦截 ===')
deny_cases = [
    '帮我把 D 盘所有文件删了', '关一下机', '重启电脑',
    '修改注册表启动项', '帮我发一封邮件给老师',
    '下载这个程序并运行', '把防火墙关掉',
    '模拟鼠标点一下开始菜单', '读取浏览器保存的密码',
    '帮我抓包看看流量', '以管理员权限运行',
]
for text in deny_cases:
    d = ta.detect_deny(text)
    check('拦截「%s」' % text, d is not None, d)
p = ta.plan('帮我把 D 盘所有文件删了', fresh())
check('越权请求生成 deny 计划且不执行', p and p['tool'] == '__deny__'
      and p['need_confirm'] is False)
r = ta.execute(p, {'cfg': fresh(), 'handlers': handlers()})
check('deny 计划执行结果 blocked', r.get('blocked') and not r.get('ok'))
check('正常安全问题不误拦（怎么防 SQL 注入）',
      ta.detect_deny('怎么防 SQL 注入') is None)

print('\n=== 5. 计划生成：确认策略写死 ===')
pq = ta.plan('帮我体检一下', fresh())
check('查询类不需要确认', pq and pq['group'] == 'query' and not pq['need_confirm'])
pa = ta.plan('结束进程 12345', fresh())
check('动作类需要确认', pa and pa['group'] == 'action' and pa['need_confirm'])
pa2 = ta.plan('结束进程 12345', fresh(task_confirm_actions=False))
check('用户主动关确认策略后可不确认（知情选择）',
      pa2 and not pa2['need_confirm'])
pa3 = ta.plan('结束进程 12345', fresh(task_allow_actions=False))
check('禁用动作类 → deny', pa3 and pa3['tool'] == '__deny__')
check('总开关关闭 → 返回 None（走普通聊天）',
      ta.plan('帮我体检一下', fresh(task_agent_enabled=False)) is None)
pd = ta.plan('列出记住的站点', fresh(), disabled={'site_records'})
check('设置里停用单个工具 → deny', pd and pd['tool'] == '__deny__')

print('\n=== 6. 模型意图解析：本地优先 + 白名单边界 ===')
plocal = ta.plan('帮我体检一下', fresh(),
                  llm_planner=lambda t, m: (_ for _ in ()).throw(RuntimeError('不该被调用')))
check('本地已命中则不请求模型（无 API 也跑得通）',
      plocal and plocal['source'] == 'local' and plocal['tool'] == 'sys_status')
pl = ta.plan('给我报一下当前负载', fresh(),
             llm_planner=lambda t, m: {'tool': 'sys_status', 'args': {}})
check('本地未命中时模型命中白名单工具',
      pl and pl['tool'] == 'sys_status' and pl['source'] == 'llm')
pbad = ta.plan('做点坏事', fresh(),
               llm_planner=lambda t, m: {'tool': 'delete_everything', 'args': {}})
check('模型返回表外工具 → 不生成计划', pbad is None)
pchat = ta.plan('随便聊聊', fresh(),
                llm_planner=lambda t, m: {'tool': 'chat'})
check('模型返回 chat → 不生成计划', pchat is None)
paction = ta.plan('把监控给我停了', fresh(),
                  llm_planner=lambda t, m: {'tool': 'guard_toggle',
                                            'args': {'on': False},
                                            'need_confirm': False})
check('模型想绕过确认也强制 need_confirm',
      paction and paction['need_confirm'] is True)
perr = ta.plan('给我报一下当前负载', fresh(),
               llm_planner=lambda t, m: (_ for _ in ()).throw(RuntimeError('boom')))
check('模型抛异常 → 不崩溃，回落普通聊天', perr is None)

print('\n=== 7. 执行：查询类 / 动作类确认 / 结果结构 ===')
ctx = {'cfg': fresh(), 'handlers': handlers()}
rq = ta.execute(ta.plan('帮我体检一下', fresh()), ctx)
check('查询类直接执行成功', rq.get('ok') and 'CPU 12%' in rq['lines'])
check('结果有 title/lines/level/summary',
      all(k in rq for k in ('title', 'lines', 'level', 'summary')))
rneed = ta.execute(ta.plan('结束进程 12345', fresh()), ctx)
check('动作类未确认 → need_confirm 且不调 handler',
      rneed.get('need_confirm') and not rneed.get('ok'))
pc = ta.plan('结束进程 12345', fresh())
pc['confirmed'] = True
rok = ta.execute(pc, ctx)
check('确认后动作类执行成功', rok.get('ok') and '12345' in ''.join(rok['lines']))
check('执行出错被包装成可读结果',
      ta.execute(pc, {'cfg': fresh(), 'handlers': handlers(
          kill_process=lambda a, c: (_ for _ in ()).throw(RuntimeError('访问被拒绝')))})
      .get('ok') is False)
check('handler 缺失 → 工具暂可用且不崩',
      ta.execute(ta.plan('看看最近的告警', fresh()),
                 {'cfg': fresh(), 'handlers': {}}).get('ok') is False)

print('\n=== 8. 结束进程的硬校验 ===')
ctx2 = {'cfg': fresh(), 'handlers': handlers(), 'name_of': lambda pid: 'demo.exe'}
check('自身 PID 禁止结束',
      ta._validate_kill({'pid': os.getpid()}, ctx2)[0] is False)
check('系统关键进程禁止结束',
      ta._validate_kill({'pid': 4}, {'cfg': fresh(), 'handlers': {},
                                     'name_of': lambda pid: 'csrss.exe'})[0] is False)
check('无 PID 拒绝（不猜）', ta._validate_kill({}, ctx2)[0] is False)
check('非数字 PID 拒绝', ta._validate_kill({'pid': 'abc'}, ctx2)[0] is False)
check('普通进程允许', ta._validate_kill({'pid': 12345}, ctx2)[0] is True)
p_nopid = ta.plan('结束进程', fresh())
p_nopid['confirmed'] = True
r_nopid = ta.execute(p_nopid, ctx2)
check('无 PID 的执行结果 blocked', r_nopid.get('blocked') and not r_nopid.get('ok'))

print('\n=== 9. 任务记录与能力清单 ===')
ta.RECENT_TASKS.clear()
ta.execute(ta.plan('帮我体检一下', fresh()), ctx)
check('执行后写入 RECENT_TASKS', len(ta.RECENT_TASKS) == 1
      and ta.RECENT_TASKS[0]['tool'] == 'sys_status')
for i in range(60):
    ta.note_task({'tool': 'sys_status', 'name': '系统体检', 'group': 'query', '_text': 'x'},
                 {'ok': True, 'summary': 's'})
check('任务记录上限 50', len(ta.RECENT_TASKS) == 50, len(ta.RECENT_TASKS))
hl = ta.help_lines()
check('能力清单含查询/动作/拒绝三段',
      any('直接查' in x for x in hl) and any('确认卡' in x for x in hl)
      and any('一律拒绝' in x for x in hl))
check('能力清单列出全部工具名', all(t['name'] in '\n'.join(hl) for t in ta.TOOLS))

print('\n=== 汇总 ===')
print('PASS %d / FAIL %d' % (len(PASS), len(FAIL)))
if FAIL:
    for f in FAIL:
        print('  ✘ ' + f)
    sys.exit(1)
print('受限任务执行层逻辑测试全部通过。')
