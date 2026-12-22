# -*- coding: utf-8 -*-
"""扫描所有 workshop 包内 moc3 的版本字节分布（沙箱 APPDATA，只读原包）"""
import json
import os
import sys
import tempfile

WS = r'E:\SteamLibrary\steamapps\common\Live2DViewerEX\shared\workshop'
os.environ['APPDATA'] = tempfile.mkdtemp(prefix='doro-scan-')
sys.path.insert(0, r'C:\Users\34212\WorkBuddy\2026-11-03-19-26-50\work\doro_pet')

import lpk_import as L

for d in sorted(os.listdir(WS)):
    p = os.path.join(WS, d)
    if not os.path.isdir(p):
        continue
    try:
        out = os.path.join(tempfile.mkdtemp(prefix='doro-scan-'), 'o')
        folder, rep = L.unpack(p, out)
        mocs = [f for f in rep['files'] if f.lower().endswith('.moc3')]
        for m in mocs:
            head = open(os.path.join(out, m), 'rb').read(5)
            has_m3 = any(f.lower().endswith('.model3.json') for f in rep['files'])
            print('%s | moc3 ver=%d | %s | 解密%d/%d' %
                  (d, head[4] if head[:4] == b'MOC3' else -1,
                   '有model3' if has_m3 else '无', rep['decrypted'], len(rep['files'])))
    except Exception as e:
        print('%s | ERROR %s' % (d, e))
