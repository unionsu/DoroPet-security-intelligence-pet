# -*- coding: utf-8 -*-
"""自动扫描崩溃变体：每个变体独立进程真 GL 加载，汇总 PASS/CRASH"""
import json
import os
import shutil
import subprocess
import sys

BOX = r'C:\Users\34212\WorkBuddy\2026-11-03-19-26-50\work\lpk_ref\bisect2'
TEST = r'C:\Users\34212\WorkBuddy\2026-11-03-19-26-50\work\dev_tests\test_old_kernel.py'
SITE = r'C:\Users\34212\AppData\Roaming\Python\Python313\site-packages'
LOG = os.path.join(os.path.dirname(TEST), '_old_kernel.txt')
SRC = r'C:\Users\34212\AppData\Roaming\DoroPet\live2d\北卡 - 秘密的换装练习'

shutil.rmtree(BOX, ignore_errors=True)
shutil.copytree(SRC, BOX)
d = json.load(open(os.path.join(BOX, 'model1.model3.json'), encoding='utf-8'))


def make(name, obj):
    p = os.path.join(BOX, name + '.model3.json')
    json.dump(obj, open(p, 'w', encoding='utf-8'), ensure_ascii=False,
              separators=(',', ':'))
    return p


def strip(o, *keys_path):
    o = json.loads(json.dumps(o))
    cur = o
    for k in keys_path[:-1]:
        cur = cur[k]
    cur.pop(keys_path[-1], None)
    return o


cases = {}
# 1 最小：Version + FileReferences 完整
cases['m1_最小'] = make('m1', {'Version': 3, 'FileReferences': d['FileReferences']})
# 2 最小再去 Physics
c = strip(d, 'FileReferences', 'Physics')
cases['m2_无Physics'] = make('m2', {'Version': 3, 'FileReferences': c['FileReferences']})
# 3 最小再去 PhysicsV2
c = strip(d, 'FileReferences', 'PhysicsV2')
cases['m3_无PhysicsV2'] = make('m3', {'Version': 3, 'FileReferences': c['FileReferences']})
# 4 全量去 Controllers
cases['m4_无Controllers'] = make('m4', strip(d, 'Controllers'))
# 5 全量去 Options
cases['m5_无Options'] = make('m5', strip(d, 'Options'))
# 6 全量（紧凑）= 应等价原始
cases['m6_全量紧凑'] = make('m6', d)

for name, p in cases.items():
    if os.path.exists(LOG):
        os.remove(LOG)
    try:
        subprocess.run([sys.executable, TEST, SITE, p],
                       capture_output=True, timeout=120)
    except Exception:
        pass
    out = open(LOG, encoding='utf-8').read() if os.path.exists(LOG) else ''
    tag = 'PASS' if 'CASE PASS' in out else ('CRASH' if 'access violation' in out else '???')
    print('%-22s %s' % (name, tag), flush=True)
