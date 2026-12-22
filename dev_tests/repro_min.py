# -*- coding: utf-8 -*-
"""最小复现：Controllers 里到底是什么触发 CubismJson 崩溃"""
import json
import os
import shutil
import subprocess
import sys

BOX = r'C:\Users\34212\WorkBuddy\2026-11-03-19-26-50\work\lpk_ref\bisect3'
TEST = r'C:\Users\34212\WorkBuddy\2026-11-03-19-26-50\work\dev_tests\test_old_kernel.py'
SITE = r'C:\Users\34212\AppData\Roaming\Python\Python313\site-packages'
LOG = os.path.join(os.path.dirname(TEST), '_old_kernel.txt')
SRC = r'C:\Users\34212\AppData\Roaming\DoroPet\live2d\北卡 - 秘密的换装练习'

shutil.rmtree(BOX, ignore_errors=True)
shutil.copytree(SRC, BOX)
d = json.load(open(os.path.join(SRC, 'model1.model3.json'), encoding='utf-8'))

FR = {'Moc': d['FileReferences']['Moc'],
      'Textures': d['FileReferences']['Textures']}


def run(name, obj):
    p = os.path.join(BOX, name + '.model3.json')
    json.dump(obj, open(p, 'w', encoding='utf-8'), ensure_ascii=False,
              separators=(',', ':'))
    if os.path.exists(LOG):
        os.remove(LOG)
    try:
        subprocess.run([sys.executable, TEST, SITE, p], capture_output=True, timeout=120)
    except Exception:
        pass
    out = open(LOG, encoding='utf-8').read() if os.path.exists(LOG) else ''
    return 'PASS' if 'CASE PASS' in out else ('CRASH' if 'access violation' in out else '???')


C = d['Controllers']
cases = {
    'c1_完整Controllers': {'Version': 3, 'FileReferences': FR, 'Controllers': C},
    'c2_仅空对象们': {'Version': 3, 'FileReferences': FR, 'Controllers': {
        'ParamHit': {}, 'ParamLoop': {}, 'KeyTrigger': {}}},
    'c3_仅EyeBlink': {'Version': 3, 'FileReferences': FR, 'Controllers': {
        'EyeBlink': C['EyeBlink']}},
    'c4_仅LipSync': {'Version': 3, 'FileReferences': FR, 'Controllers': {
        'LipSync': C['LipSync']}},
    'c5_仅MouseTracking': {'Version': 3, 'FileReferences': FR, 'Controllers': {
        'MouseTracking': C['MouseTracking']}},
    'c6_去掉LipSync的Controllers': {'Version': 3, 'FileReferences': FR, 'Controllers': {
        k: v for k, v in C.items() if k != 'LipSync'}},
    'c7_LipSync单条Item': {'Version': 3, 'FileReferences': FR, 'Controllers': {
        'LipSync': {'Gain': 5.0, 'Items': C['LipSync']['Items'][:1], 'Enabled': True}}},
    'c8_LipSync空Items': {'Version': 3, 'FileReferences': FR, 'Controllers': {
        'LipSync': {'Gain': 5.0, 'Items': [], 'Enabled': True}}},
    'c9_LipSync去Items': {'Version': 3, 'FileReferences': FR, 'Controllers': {
        'LipSync': {'Gain': 5.0, 'Enabled': True}}},
}

for name, obj in cases.items():
    print('%-28s %s' % (name, run(name, obj)), flush=True)
