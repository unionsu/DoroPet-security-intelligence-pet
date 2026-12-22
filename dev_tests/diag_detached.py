# -*- coding: utf-8 -*-
"""诊断：DETACHED_PROCESS 下启动 powershell 卸载器为何没有执行"""
import os
import shutil
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_uninstall import make_sandbox, SANDBOX  # noqa: E402

p = make_sandbox()
src = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'doro_pet',
                                   'uninstall_res', 'uninstaller.ps1'))
tmp = tempfile.mkdtemp(prefix='DoroDiag_')
ps1 = os.path.join(tmp, 'uninstaller.ps1')
shutil.copy2(src, ps1)
log = os.path.join(tmp, 'uninstall.log')
env = os.environ.copy()
env.update({
    'DORO_APP_DIR': p['app'], 'DORO_CONFIRMED': '1', 'DORO_SANDBOX': '1',
    'DORO_SKIP_KILL': '1', 'DORO_SKIP_REGISTRY': '1', 'DORO_LOG': log,
    'DORO_USER_DIR': p['user'], 'DORO_LOCAL_DIR': p['local'],
    'DORO_DESKTOP_DIRS': p['desktop'], 'DORO_REMOVE_USER': '1',
    'DORO_WAIT_PID': '999999',
})
console = os.path.join(tmp, 'console.txt')
f = open(console, 'w', encoding='utf-8')
cmd = ['powershell.exe', '-NoProfile', '-STA', '-ExecutionPolicy', 'Bypass', '-File', ps1]
flags = 0x00000008 | 0x00000200
pr = subprocess.Popen(cmd, cwd=tmp, env=env, close_fds=True, creationflags=flags,
                      stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.STDOUT)
print('pid', pr.pid)
print('cmd', cmd)
for _ in range(24):
    time.sleep(0.5)
    if pr.poll() is not None:
        break
print('returncode', pr.poll())
f.close()
print('console:', open(console, encoding='utf-8', errors='replace').read()[:1500])
print('log exists:', os.path.exists(log))
if os.path.exists(log):
    print('log:', open(log, encoding='utf-8-sig', errors='replace').read()[:1500])
print('app still exists:', os.path.exists(p['app']))
print('tmp:', tmp)
