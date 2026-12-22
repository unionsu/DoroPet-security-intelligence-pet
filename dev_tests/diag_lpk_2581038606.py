# -*- coding: utf-8 -*-
"""诊断真实 lpk 包 2581038606 的导入链路（沙箱 APPDATA，不动用户现场）"""
import json
import os
import sys
import tempfile

SRC = r'E:\SteamLibrary\steamapps\common\Live2DViewerEX\shared\workshop\2581038606\2581038606.lpk'

os.environ['APPDATA'] = tempfile.mkdtemp(prefix='doro-diag-')
sys.path.insert(0, r'C:\Users\34212\WorkBuddy\2026-11-03-19-26-50\work\doro_pet')

import lpk_import as L
import live2d_view as V

print('== 1. find_sources ==')
lpk, cfg = L.find_sources(SRC)
print('lpk =', lpk)
print('cfg =', cfg)

print('\n== 2. unpack ==')
tmp = os.path.join(tempfile.mkdtemp(prefix='doro-unpack-'), 'out')
try:
    folder, rep = L.unpack(SRC, tmp)
    print('解密 %d / 明文 %d / 共 %d 文件' % (rep['decrypted'], rep['plain'], len(rep['files'])))
    print('title =', rep['title'])
    print('files =', rep['files'])
    print('audio =', rep['audio'], rep['sounds'])

    print('\n== 3. classify ==')
    mode, note = L.classify(folder)
    print('mode =', mode)
    print('note =', note)

    print('\n== 4. model3.json 详情 ==')
    for f in rep['files']:
        if f.lower().endswith('.model3.json'):
            p = os.path.join(folder, f)
            d = json.load(open(p, encoding='utf-8'))
            print('-- %s --' % f)
            print('  Groups:', list((d.get('FileReferences') or {}).get('Motions', {}).keys()))
            fr = d.get('FileReferences') or {}
            print('  Moc:', fr.get('Moc'))
            print('  Textures:', fr.get('Textures'))
            print('  Physics:', fr.get('Physics'))
            motions = fr.get('Motions') or {}
            snd = 0
            for grp, lst in motions.items():
                for m in lst:
                    if m.get('Sound'):
                        snd += 1
            print('  带 Sound 的动作数:', snd)
            ok, why = V.moc3_supported(p)
            print('  moc3_supported ->', ok, why)

    print('\n== 5. import_lpk 全链路 ==')
    rel, mode2, note2 = V.import_lpk(SRC)
    print('rel  =', rel)
    print('mode =', mode2)
    print('note =', note2)
    if rel:
        print('存在 =', os.path.exists(V.model_path(rel)))
        print('立绘 =', V.preview_image(rel))
    print('\n== 6. list_models ==')
    for a, b, c in V.list_models():
        print('  ', a, '|', b)
except Exception as e:
    import traceback
    traceback.print_exc()
    print('\n[EXCEPTION]', e)
