# -*- coding: utf-8 -*-
"""二分定位 LoadModelJson 崩溃源：逐变体在独立进程真 GL 窗口加载"""
import json
import os
import shutil
import subprocess
import sys

SRC = r'C:\Users\34212\AppData\Roaming\DoroPet\live2d\北卡 - 秘密的换装练习'
BOX = r'C:\Users\34212\WorkBuddy\2026-11-03-19-26-50\work\lpk_ref\bisect'
TEST = r'C:\Users\34212\WorkBuddy\2026-11-03-19-26-50\work\dev_tests\test_old_kernel.py'
SITE = r'C:\Users\34212\AppData\Roaming\Python\Python313\site-packages'
LOG = os.path.join(os.path.dirname(TEST), '_old_kernel.txt')

shutil.rmtree(BOX, ignore_errors=True)
shutil.copytree(SRC, BOX)

d1 = json.load(open(os.path.join(BOX, 'model1.model3.json'), encoding='utf-8'))
d2 = json.load(open(os.path.join(BOX, 'model2.model3.json'), encoding='utf-8'))


def variant(name, obj, drop_physics=False, drop_motions=False):
    o = json.loads(json.dumps(obj))
    if drop_physics:
        o['FileReferences'].pop('Physics', None)
    if drop_motions:
        o['FileReferences'].pop('Motions', None)
    p = os.path.join(BOX, name)
    json.dump(o, open(p, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    return p


cases = [
    ('A_原样model1', os.path.join(BOX, 'model1.model3.json')),
    ('B_原样model2', os.path.join(BOX, 'model2.model3.json')),
    ('C_model1去Physics', variant('v_c.model3.json', d1, drop_physics=True)),
    ('D_model1去Motions(本就没有)', variant('v_d.model3.json', d1, drop_motions=True)),
    ('E_model2去Motions', variant('v_e.model3.json', d2, drop_motions=True)),
    ('F_model2去Physics', variant('v_f.model3.json', d2, drop_physics=True)),
    ('G_model2都去掉', variant('v_g.model3.json', d2, drop_physics=True, drop_motions=True)),
]

for name, mpath in cases:
    if os.path.exists(LOG):
        os.remove(LOG)
    r = subprocess.run([sys.executable, TEST, SITE, mpath],
                        capture_output=True, text=True, timeout=120)
    out = open(LOG, encoding='utf-8').read() if os.path.exists(LOG) else ''
    ok = 'CASE PASS' in out
    crash = 'access violation' in out
    line = [l for l in out.splitlines() if 'frames drawn' in l or 'LoadModelJson' in l]
    print('%-26s %s  %s' % (name, 'PASS' if ok else ('CRASH' if crash else 'FAIL?'),
                            line[-1] if line else ''))
