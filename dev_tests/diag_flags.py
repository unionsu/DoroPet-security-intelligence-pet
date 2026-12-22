# -*- coding: utf-8 -*-
"""对照实验：哪种 creationflags 能让 pythonw 里启动的 powershell 真正执行脚本"""
import os
import subprocess
import tempfile
import time

DETACHED = 0x00000008
NEW_GROUP = 0x00000200
NO_WINDOW = 0x08000000

cases = [
    ('default(0)', 0),
    ('CREATE_NO_WINDOW', NO_WINDOW),
    ('DETACHED', DETACHED),
    ('DETACHED|NEW_GROUP', DETACHED | NEW_GROUP),
    ('NO_WINDOW|NEW_GROUP', NO_WINDOW | NEW_GROUP),
]
tmp = tempfile.mkdtemp(prefix='DoroFlags_')
for name, flags in cases:
    out = os.path.join(tmp, name.replace('|', '_').replace('(', '').replace(')', '') + '.txt')
    ps1 = os.path.join(tmp, 't.ps1')
    open(ps1, 'w', encoding='ascii').write(
        "Set-Content -LiteralPath '%s' -Value 'PS1 RAN OK' -Encoding UTF8\n" % out.replace('\\', '\\\\'))
    cmd = ['powershell.exe', '-NoProfile', '-STA', '-ExecutionPolicy', 'Bypass', '-File', ps1]
    try:
        pr = subprocess.Popen(cmd, cwd=tmp, close_fds=True, creationflags=flags,
                              stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL)
        for _ in range(20):
            time.sleep(0.2)
            if pr.poll() is not None:
                break
        rc = pr.poll()
        print('%-24s rc=%-5s file=%s' % (name, rc, os.path.exists(out)))
    except Exception as e:
        print('%-24s EXC %s' % (name, e))
print('tmp', tmp)
