# -*- coding: utf-8 -*-
"""sys_guard 纯逻辑测试：不需要 Qt / 真实系统指标，全部喂假快照。"""
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'doro_pet'))
import sys_guard as sg

PASS = FAIL = 0


def check(name, cond, extra=''):
    global PASS, FAIL
    if cond:
        PASS += 1
    else:
        FAIL += 1
        print('  FAIL:', name, extra)


def snap(ts, cpu=10.0, sent=0, recv=0, procs=None):
    return {'ok': True, 'ts': ts, 'cpu': cpu, 'sent': sent, 'recv': recv,
            'procs': procs or {}}


def proc(pid, name, exe='', cmd='', cpu=0.0):
    return {'pid': pid, 'name': name, 'exe': exe, 'cmdline': cmd,
            'create_time': 0, 'username': 'u', 'cpu': cpu}


T0 = 1000.0
base_procs = {1: proc(1, 'System', 'C:\\Windows\\System32\\ntoskrnl.exe'),
              2: proc(2, 'explorer.exe', 'C:\\Windows\\explorer.exe')}


def warm(g, t=T0, procs=None, sent=0, recv=0):
    """两次预热，返回第三次可用的时间戳"""
    p = procs if procs is not None else base_procs
    g.evaluate(snap(t, sent=sent, recv=recv, procs=p))
    g.evaluate(snap(t + 5, sent=sent, recv=recv, procs=p))
    return t + 10


# ---------------------------------------------------------------- 1 基础
check('available() 不抛异常', isinstance(sg.available(), bool))
r = sg.default_rules({})
check('默认阈值 CPU 90', r['cpu_pct'] == 90, r)
check('默认阈值 单进程 70', r['proc_cpu_pct'] == 70, r)
check('默认阈值 流量 5120KB/s', r['net_kbps'] == 5120, r)
check('默认冷却 120s', r['cooldown'] == 120, r)
check('默认新进程提醒关闭', r['alert_new'] is False, r)
r2 = sg.default_rules({'sys_cpu_pct': 999, 'sys_interval_sec': 1,
                       'sys_cpu_pct_x': 'oops'})
check('阈值上限钳制 100', r2['cpu_pct'] == 100, r2)
check('采样间隔下限钳制 2', r2['interval'] == 2, r2)

g = sg.Guard({'sys_cooldown_sec': 60})
check('预热第 1 次无告警', g.evaluate(snap(T0, procs=base_procs)) == [])
check('预热第 2 次无告警', g.evaluate(snap(T0 + 5, procs=base_procs)) == [])
check('预热完成 warmup=2', g.warmup == 2)

# ---------------------------------------------------------------- 2 正常无告警
g = sg.Guard({})
t = warm(g)
check('一切正常时不报警', g.evaluate(snap(t, cpu=12, sent=1000, recv=1000,
                                        procs=base_procs)) == [], g.last_error)

# ---------------------------------------------------------------- 3 CPU 持续
g = sg.Guard({'sys_cpu_pct': 80, 'sys_cpu_hold': 3, 'sys_cooldown_sec': 60})
t = warm(g)
a1 = g.evaluate(snap(t, cpu=95, procs=base_procs))
a2 = g.evaluate(snap(t + 5, cpu=95, procs=base_procs))
a3 = g.evaluate(snap(t + 10, cpu=95, procs=base_procs))
check('CPU 第 1 次高不报', a1 == [], a1)
check('CPU 第 2 次高不报', a2 == [], a2)
check('CPU 连续 3 次才报', len(a3) == 1 and a3[0]['rule'] == 'cpu_high', a3)
check('CPU 告警级别 medium', a3 and a3[0]['level'] == 'medium')
a4 = g.evaluate(snap(t + 15, cpu=95, procs=base_procs))
check('CPU 冷却期内不重复报', a4 == [], a4)
a5 = g.evaluate(snap(t + 80, cpu=95, procs=base_procs))
check('CPU 冷却期后可再报', len(a5) == 1, a5)

g = sg.Guard({'sys_cpu_pct': 80, 'sys_cpu_hold': 3})
t = warm(g)
g.evaluate(snap(t, cpu=95, procs=base_procs))
g.evaluate(snap(t + 5, cpu=20, procs=base_procs))     # 中断
check('CPU 峰值中断后计数清零', g.cpu_streak == 0, g.cpu_streak)

# ---------------------------------------------------------------- 4 单进程 CPU
g = sg.Guard({'sys_proc_cpu_pct': 60, 'sys_cooldown_sec': 60})
t = warm(g)
p = dict(base_procs)
p[99] = proc(99, 'heavy.exe', 'C:\\Apps\\heavy.exe', cpu=88.0)
a = g.evaluate(snap(t, procs=p))
check('单进程 CPU 超阈值报警', len(a) == 1 and a[0]['rule'] == 'proc_cpu', a)
check('单进程告警带 PID', a and 'PID 99' in a[0]['subject'], a)
g2 = sg.Guard({'sys_proc_cpu_pct': 60, 'sys_allowlist': ['heavy.exe']})
warm(g2)
check('白名单进程不报警', g2.evaluate(snap(T0 + 10, procs=p)) == [])

# ---------------------------------------------------------------- 5 流量突增
g = sg.Guard({'sys_net_kbps': 1000, 'sys_cooldown_sec': 60})
t = warm(g, sent=0, recv=0)
# 5 秒内 10 MB 上传 = 2048 KB/s
a = g.evaluate(snap(t, sent=10 * 1024 * 1024, recv=0, procs=base_procs))
check('上行流量突增报警', len(a) == 1 and a[0]['rule'] == 'net_spike', a)
check('流量告警标注上传', a and '上传' in a[0]['subject'], a)
g = sg.Guard({'sys_net_kbps': 1000})
t = warm(g, sent=0, recv=0)
a = g.evaluate(snap(t, sent=0, recv=10 * 1024 * 1024, procs=base_procs))
check('下行流量突增报警', len(a) == 1 and '下载' in a[0]['subject'], a)
g = sg.Guard({'sys_watch_net': False, 'sys_net_kbps': 1000})
t = warm(g, sent=0, recv=0)
check('关闭流量监控后不报', g.evaluate(snap(t, sent=10 * 1024 * 1024,
                                          procs=base_procs)) == [])

# ---------------------------------------------------------------- 6 可疑进程
g = sg.Guard({'sys_cooldown_sec': 60})
t = warm(g)
p = dict(base_procs)
p[777] = proc(777, 'payload.exe', 'C:\\Users\\Public\\payload.exe',
              'powershell -w hidden -EncodedCommand AAA')
a = g.evaluate(snap(t, procs=p))
check('临时目录+编码命令 → 可疑进程', len(a) == 1 and a[0]['rule'] == 'suspect_proc', a)
check('可疑进程级别 high / 分数 80', a and a[0]['level'] == 'high' and a[0]['score'] == 80, a)
check('可疑进程给出多条依据', a and len(a[0]['findings']) >= 2, a)

g = sg.Guard({})
t = warm(g)
p = dict(base_procs)
p[778] = proc(778, 'svch0st.exe', 'C:\\Users\\Public\\svch0st.exe')
a = g.evaluate(snap(t, procs=p))
check('仿冒系统进程名 → 可疑', len(a) == 1 and a[0]['rule'] == 'suspect_proc', a)

g = sg.Guard({})
t = warm(g)
p = dict(base_procs)
p[779] = proc(779, 'notepad.exe', 'C:\\Windows\\System32\\notepad.exe')
check('正常新进程默认不报', g.evaluate(snap(t, procs=p)) == [])
g = sg.Guard({'sys_alert_new_proc': True})
t = warm(g)
a = g.evaluate(snap(t, procs=p))
check('开启新进程提醒后 low 级提示', len(a) == 1 and a[0]['level'] == 'low', a)

# ---------------------------------------------------------------- 6b 伪进程误报（截图回归）
g = sg.Guard({})
pseudo = {0: proc(0, 'System Idle Process', '', '', 1442.9),
          4: proc(4, 'System', '', '', 320.0),
          500: proc(500, 'explorer.exe', 'C:\\Windows\\explorer.exe', '', 1.0)}
t = warm(g, procs=pseudo)
a = g.evaluate(snap(t, procs=pseudo))
check('PID0/System 的伪 CPU 不报警', a == [], a)
g = sg.Guard({'sys_alert_new_proc': True})
t = warm(g, procs=pseudo)
p2 = dict(pseudo)
p2[12345] = proc(12345, 'Registry', '', '', 99.0)
a = g.evaluate(snap(t, procs=p2))
check('伪进程也不发新进程提醒', not [x for x in a if 'Registry' in x.get('subject', '')], a)

class _StatusGuard(sg.Guard):
    def collect(self):
        return {'ok': True, 'ts': 20000, 'cpu': 10, 'mem': 20,
                'sent': 0, 'recv': 0, 'procs': pseudo}

check('体检 top 不把伪进程算成占用最高',
      'System Idle Process' not in [x[0] for x in _StatusGuard({}).status()['top']])

# ---------------------------------------------------------------- 7 去重 / 历史 / 降级
g = sg.Guard({'sys_cpu_pct': 50, 'sys_cpu_hold': 1, 'sys_cooldown_sec': 60})
t = warm(g)
g.poll_raw = None
a = g.evaluate(snap(t, cpu=99, procs=base_procs))
b = g.evaluate(snap(t + 5, cpu=99, procs=base_procs))
check('冷却去重生效', len(a) == 1 and b == [], (a, b))
g.history.append({'time': 'x', 'rule': 'cpu_high', 'title': 't',
                  'subject': 's', 'level': 'medium', 'score': 50})
check('history 可记录', len(g.history) == 1)

d = g.demo_alert()
check('演示告警结构完整',
      all(k in d for k in ('kind', 'rule', 'title', 'subject', 'score',
                           'level', 'findings', 'time', 'advice')), d)
check('演示告警 kind=sys', d['kind'] == 'sys')
check('format_brief 可用', '风险' in sg.format_brief(d), sg.format_brief(d))

g = sg.Guard({})
s = g.status()
check('status() 真实采集成功', s.get('ok') is True, s)
check('status() 含进程数', 'proc_count' in s, s)
check('status() 含 top 列表', isinstance(s.get('top'), list), s)

# psutil 缺失时优雅降级
_old = sg.psutil
sg.psutil = None
try:
    check('psutil 缺失 available=False', sg.available() is False)
    g = sg.Guard({})
    check('psutil 缺失 collect 返回 ok=False', g.collect().get('ok') is False)
    check('psutil 缺失 poll 返回空', g.poll() == [])
finally:
    sg.psutil = _old

# 采集失败不抛异常
g = sg.Guard({})
check('失败快照不产生告警', g.evaluate({'ok': False, 'error': 'x'}) == [])

print('\n=== sys_guard 逻辑测试：%d PASS / %d FAIL ===' % (PASS, FAIL))
sys.exit(1 if FAIL else 0)
