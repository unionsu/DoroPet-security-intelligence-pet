# -*- coding: utf-8 -*-
"""对话式设置 / 误报静默：纯逻辑测试（无 Qt、无网络、不写真实配置）。"""
import copy
import os
import sys
import time

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
sys.path.insert(0, os.path.join(ROOT, 'work', 'doro_pet'))

import config_manager as cm          # noqa: E402
import settings_chat as sc           # noqa: E402
import sys_guard as sg               # noqa: E402
import task_agent                    # noqa: E402

PASS, FAIL = [], []


def check(name, cond, extra=''):
    (PASS if cond else FAIL).append(name)
    print(('  OK  ' if cond else '  FAIL ') + name +
          (('  -> ' + str(extra)) if extra else ''))


def base_cfg():
    c = dict(cm.DEFAULT_CFG)
    c['site_memory'] = {}
    c['sys_allowlist'] = []
    c['sys_suppressions'] = []
    return c


def apply_text(cfg, text):
    return sc.apply(sc.parse(text, cfg), cfg)


def snap(cpu, ts, procs=None):
    return {'ok': True, 'ts': ts, 'cpu': cpu, 'mem': 50,
            'sent': 0, 'recv': 0, 'procs': procs or {}}


print('=== 1. 设置意图解析 ===')
cases = [
    ('CPU阈值调到95', 'set', 'sys_cpu_pct', 95),
    ('把整机CPU告警阈值设为 85', 'set', 'sys_cpu_pct', 85),
    ('CPU 阈值调高五', 'set', 'sys_cpu_pct', 95),
    ('把字号调大两号', 'set', 'chat_font', 22),
    ('模型音量设为0.5', 'set', 'live2d_voice_volume', 0.5),
    ('关闭主机监控', 'set', 'sys_guard_enabled', False),
    ('开启主动搭话', 'set', 'proactive_enabled', True),
    ('一键禁音', 'set', 'mute_all', True),
    ('把弹窗大小设为1.2', 'set', 'bubble_scale', 1.2),
    ('CPU阈值现在多少', 'get', 'sys_cpu_pct', None),
    ('查看我的设置', 'list', None, None),
    ('恢复默认设置', 'reset', None, None),
    ('这是什么', 'unknown', None, None),
    ('什么是CPU', 'unknown', None, None),
    ('关闭杀毒软件', 'unknown', None, None),
    ('查看近期告警', 'unknown', None, None),
]
for text, op, key, val in cases:
    p = sc.parse(text, base_cfg())
    ok = p.get('op') == op and (key is None or p.get('key') == key)
    if val is not None and op == 'set':
        ok = ok and float(p.get('value', -1)) == val
    check('解析：' + text, ok, p.get('op'))

check('中文数字（CPU 阈值设为九十）',
      sc.parse('CPU阈值设为九十', base_cfg()).get('value') == 90)
check('纯知识提问不被抢走', not task_agent.is_command('什么是CPU'))
check('任务指令仍归任务层', task_agent.is_command('帮我体检一下')
      and not sc.parse('帮我体检一下', base_cfg()).get('key'))

print('\n=== 2. 写入 / 回读 / 边界 ===')
cfg = base_cfg()
r = apply_text(cfg, 'CPU阈值调到95')
check('阈值写入成功', cfg['sys_cpu_pct'] == 95 and r['ok'])
check('回报里带读回值', '95%' in r['lines'][0])
r = apply_text(cfg, 'CPU阈值设为300')
check('越界自动夹到上限', cfg['sys_cpu_pct'] == 100 and '自动夹到边界' in r['lines'][0])
r = apply_text(cfg, 'CPU阈值设为5')
check('越界自动夹到下限', cfg['sys_cpu_pct'] == 30)
apply_text(cfg, '关闭主机监控')
check('布尔写入', cfg['sys_guard_enabled'] is False)
apply_text(cfg, '字号设为24')
check('字号写入', cfg['chat_font'] == 24)
saved = {}
apply_text(cfg, '开启主动搭话')
check('设置项数量可控', len(sc.SCHEMA) > 30 and len(sc.SCHEMA_MAP) == len(sc.SCHEMA))

print('\n=== 2b. 口语化外观调整（截图里的说法） ===')
cfg3 = base_cfg()
before_chat, before_pet = cfg3['chat_bubble_scale'] if 'chat_bubble_scale' in cfg3 else cfg3['bubble_scale'], cfg3['pet_scale']
p = sc.parse('把聊天框和你自己调小一点', cfg3)
check('一句改两处被识别', p.get('op') == 'set_many' and len(p.get('parts') or []) == 2, p.get('op'))
r = sc.apply(p, cfg3)
check('聊天框缩小生效', cfg3['bubble_scale'] == round(before_chat - 0.1, 2), cfg3['bubble_scale'])
check('桌宠缩小生效', cfg3['pet_scale'] == round(before_pet - 0.1, 2), cfg3['pet_scale'])
check('回读文案同时列出两项', '弹窗大小' in r['lines'][0] and '桌宠大小' in r['lines'][1], r['lines'])
check('「一点」不再被当成数值 1', cfg3['bubble_scale'] > 0.7, cfg3['bubble_scale'])
r = apply_text(cfg3, '把我自己调小一点')
check('「我自己」= 桌宠', r['ok'] and cfg3['pet_scale'] < round(before_pet - 0.1, 2), cfg3['pet_scale'])
r = apply_text(cfg3, '把聊天框设为1.4')
check('聊天框也能直接设倍数', cfg3['bubble_scale'] == 1.4, cfg3['bubble_scale'])

print('\n=== 3. 恢复默认（不碰隐私数据） ===')
cfg2 = base_cfg()
cfg2['site_memory'] = {'x.test': {'decision': 'avoid'}}
cfg2['api_key'] = 'enc:v1:fake'
cfg2['upd_url'] = 'https://example.test/update.json'
apply_text(cfg2, '字号设为30')
apply_text(cfg2, 'CPU阈值设为99')
r = sc.apply({'op': 'reset'}, cfg2)
check('恢复默认执行', cfg2['chat_font'] == 20 and cfg2['sys_cpu_pct'] == 90)
check('API Key 不被重置', cfg2['api_key'] == 'enc:v1:fake')
check('站点记忆不被重置', 'x.test' in cfg2['site_memory'])
check('更新源不被重置', cfg2['upd_url'].endswith('/update.json'))

print('\n=== 4. 误报静默 ===')
cfg = base_cfg()
p = sc.parse('这是误报，别再报了', cfg,
             {'rule': 'proc_cpu', 'subject': 'chrome.exe (PID 123)'})
check('静默沿用最近告警对象', p['kind'] == 'proc_cpu' and p['target'] == 'chrome.exe', p)
r = sc.apply(p, cfg)
check('静默写入配置', len(cfg['sys_suppressions']) == 1 and r['ok'])
check('判定为静默', sg.is_suppressed(cfg, 'proc_cpu', 'chrome.exe'))
check('带 PID 也能命中', sg.is_suppressed(cfg, 'proc_cpu', 'chrome.exe (PID 999)'))
check('别的规则不受影响', not sg.is_suppressed(cfg, 'cpu_high', '整机'))
rows = sg.suppression_rows(cfg)
check('静默清单可读', rows and rows[0]['label'] and rows[0]['until'] == '长期有效')
n = sg.unsuppress(cfg)
check('恢复告警清空', n == 1 and not cfg['sys_suppressions'])

k, t, label = sg.alert_target({'rule': 'suspect_proc', 'subject': 'a.exe'}, '别再报流量了')
check('文本优先判定规则', k == 'net_spike' and t == '网络', (k, t))
k2, t2, _ = sg.alert_target({'rule': 'proc_cpu', 'subject': 'x.exe (PID 1)'}, '这是误报')
check('无关键词回退最近告警', k2 == 'proc_cpu' and t2 == 'x.exe', (k2, t2))

cfg = base_cfg()
sg.suppress(cfg, 'cpu_high', '整机', duration_sec=30)
check('限时静默生效', sg.is_suppressed(cfg, 'cpu_high', '整机', time.time() + 5))
check('限时静默会过期', not sg.is_suppressed(cfg, 'cpu_high', '整机', time.time() + 60))

print('\n=== 5. Guard 判定：静默后不再刷屏 ===')
cfg = base_cfg()
g = sg.Guard(cfg)
alerts = []
for i in range(1, 9):
    alerts += g.evaluate(snap(99, 1000 + i * 5))
check('未静默时持续超阈值会告警', len(alerts) >= 1, len(alerts))
sg.suppress(cfg, 'cpu_high', '整机', reason='测试误报')
g2 = sg.Guard(cfg)
after = []
for i in range(1, 11):
    after += g2.evaluate(snap(99, 2000 + i * 5))
check('静默后一次都不报', not after, len(after))
sg.unsuppress(cfg)
g3 = sg.Guard(cfg)
restored = []
for i in range(1, 8):
    restored += g3.evaluate(snap(99, 3000 + i * 5))
check('恢复后能再次告警', len(restored) >= 1, len(restored))

print('\n=== 6. 主动搭话也尊重误报 ===')
cfg = base_cfg()
st = {}
hits = [sg.proactive_check(snap(99, 4000 + i * 5), cfg, st) for i in range(1, 5)]
check('CPU 高时本来会主动说', any(hits for h in hits if h))
cfg2 = base_cfg()
sg.suppress(cfg2, 'cpu_high', '整机')
st2 = {}
hits2 = [sg.proactive_check(snap(99, 5000 + i * 5), cfg2, st2) for i in range(1, 5)]
check('标记误报后不再拿 CPU 搭话', not any(hits2))
snap_mem = {'ok': True, 'ts': 6000, 'cpu': 20, 'mem': 99, 'sent': 0, 'recv': 0, 'procs': {}}
st3 = {}
hits3 = [sg.proactive_check(snap_mem, cfg2, st3) for _ in range(3)]
check('内存异常仍照常提醒', any(h for h in hits3 if h))

print('\n=== 8. 口语缩放指令：绝不能让大模型假装「已帮你改了」 ===')
cfg = base_cfg()
last = None
seq = [('可以把聊天框改小一点吗', 0.9),
       ('再小一点', 0.8),
       ('缩到最小', 0.7),
       ('恢复大小', 1.0),
       ('把弹窗大小设为 1.2', 1.2),
       ('放到最大', 1.8)]
for text, want in seq:
    p = sc.parse(text, cfg, None, last)
    check('解析「%s」→ 设置动作' % text,
          p.get('op') == 'set' and p.get('key') == 'bubble_scale', p.get('op'))
    sc.apply(p, cfg)
    check('  「%s」实测值 = %s' % (text, want),
          abs(float(cfg['bubble_scale']) - want) < 1e-6, cfg['bubble_scale'])
    last = p.get('key')

check('护栏：改小一点属于设置意图', sc.looks_like_setting_command('可以把聊天框改小一点吗'))
check('护栏：恢复大小属于设置意图', sc.looks_like_setting_command('恢复大小'))
check('护栏：纯知识提问不误拦', not sc.looks_like_setting_command('什么是 XSS 注入'))
check('护栏：普通闲聊不误拦', not sc.looks_like_setting_command('今天天气真不错'))
check('没给过上下文的「最小」不会瞎改',
      sc.parse('最小', cfg, None, None).get('op') == 'unknown')
check('提示文案给出可照抄说法', any('聊天框' in x for x in sc.setting_hint_lines()))
check('一句话改两处仍命中（改小）',
      sc.parse('把聊天框和你自己改小一点', cfg).get('op') == 'set_many')

print('\n=== 7. 配置容器隔离 ===')
# 不能读真实 APPDATA 配置：用户可能真的存过静默项，断言会假阴性。
_real_path = cm.CONFIG_PATH
cm.CONFIG_PATH = os.path.join(os.environ.get('TEMP', '/tmp'),
                              'doro_cfg_isolation_%d.json' % os.getpid())
try:
    a = cm.load_config()
    b = cm.load_config()
    a['sys_suppressions'].append({'kind': 'cpu_high'})
    a['site_memory']['x'] = {}
    check('两份配置的静默列表互不相干', not b['sys_suppressions'])
    check('默认配置未被污染', not cm.DEFAULT_CFG['sys_suppressions'])
finally:
    cm.CONFIG_PATH = _real_path

print('\n汇总：PASS %d / %d' % (len(PASS), len(PASS) + len(FAIL)))
if FAIL:
    print('FAIL:', FAIL)
    sys.exit(1)
print('全部通过')
