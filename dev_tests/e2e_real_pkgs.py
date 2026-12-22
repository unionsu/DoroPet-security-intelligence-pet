# -*- coding: utf-8 -*-
"""端到端验证：真实 workshop 包 导入→选模→探针→渲染决策"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

APPDATA = tempfile.mkdtemp(prefix='doro-e2e-')
REAL_APPDATA = os.environ['APPDATA']
os.environ['APPDATA'] = APPDATA
sys.path.insert(0, r'C:\Users\34212\WorkBuddy\2026-11-03-19-26-50\work\doro_pet')

import live2d_view as V
import lpk_import as L

WS = r'E:\SteamLibrary\steamapps\common\Live2DViewerEX\shared\workshop'
DORO = r'C:\Users\34212\WorkBuddy\2026-11-03-19-26-50\work\doro_pet\doro_pet.py'


def probe_dev(m3):
    # 探针子进程需要真实 APPDATA（user-site 的 requests 等依赖在那），
    # 模型路径是绝对路径，不受影响
    saved = os.environ['APPDATA']
    os.environ['APPDATA'] = REAL_APPDATA
    try:
        r = subprocess.run([sys.executable, DORO, '--l2d-probe', m3],
                           capture_output=True, timeout=90)
    finally:
        os.environ['APPDATA'] = saved
    return r.returncode


ok_all = True
for pkg, want in (('2581038606', 'live2d'), ('2580339597', 'live2d')):
    src = os.path.join(WS, pkg)
    print('\n===== 包 %s =====' % pkg)
    rel, mode, note = V.import_lpk(src)
    print('import_lpk -> rel=%s | mode=%s' % (rel, mode))
    print('note:', note)
    ok = (rel is not None) and (mode == want)
    if mode == 'live2d':
        m3 = V.model_path(rel)
        raw = open(m3, encoding='utf-8-sig').read()
        print('model3.json 已规范化(含缩进):', '\n ' in raw)
        ok &= '\n ' in raw
        print('选中描述文件:', rel, '| 动作组:',
              len(json.loads(raw)['FileReferences'].get('Motions') or {}))
        rc = probe_dev(m3)
        print('探针返回码:', rc, '(0=安全)' if rc == 0 else '')
        ok &= (rc == 0)
    print(' ==> %s' % ('PASS' if ok else 'FAIL'))
    ok_all &= ok

print('\n===== 损坏/疑难模型兜底（anon r18 = 2580339597）=====')
# anon 的 moc3 被 EX 内核严格校验拒收，但 live2d-py 内核可正常驱动；
# 清洗 JSON 后应探针通过（全功能），否则探针也会拦下不闪退
anon_m3 = os.path.join(r'C:\Users\34212\AppData\Roaming\DoroPet\live2d\anon r18',
                       'model1.model3.json')
if os.path.isfile(anon_m3):
    V.ensure_model3_sanitized(anon_m3)
    rc = probe_dev(anon_m3)
    print('anon 探针返回码:', rc)
    ok_all &= (rc == 0)      # 可正常加载（若崩会被探针拦下，rc 非 0）

print('\n总结果:', 'PASS' if ok_all else 'FAIL')
sys.exit(0 if ok_all else 1)
