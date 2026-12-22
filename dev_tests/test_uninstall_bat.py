# -*- coding: utf-8 -*-
"""验证「双击 一键卸载.bat」的真实路径（含 /min 启动、中文路径、复制 ps1 出目录）。

用 DORO_GUI_SELFTEST=1 让确认窗体 4 秒后自动取消，所以不会真的删沙盒。
"""
import glob
import os
import shutil
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_uninstall import make_sandbox, SANDBOX  # noqa: E402


def main():
    p = make_sandbox()
    bat = os.path.join(p['app'], '一键卸载.bat')
    env = os.environ.copy()
    env.update({
        'DORO_SANDBOX': '1',
        'DORO_GUI_SELFTEST': '1',
        'DORO_SKIP_KILL': '1',
        'DORO_SKIP_REGISTRY': '1',
        'DORO_USER_DIR': p['user'],
        'DORO_LOCAL_DIR': p['local'],
        'DORO_DESKTOP_DIRS': p['desktop'],
    })
    before = {x: os.path.getmtime(x) for x in glob.glob(
        os.path.join(tempfile.gettempdir(), 'DoroPetUninstall_*', 'uninstall.log'))}
    r = subprocess.run(['cmd.exe', '/c', bat], env=env, cwd=p['app'],
                       capture_output=True, timeout=30)
    print('bat 返回码:', r.returncode)
    print('bat stdout:', r.stdout.decode('gbk', 'replace').strip()[:300])

    log = ''
    for _ in range(24):
        time.sleep(0.5)
        candidates = [x for x in glob.glob(os.path.join(
            tempfile.gettempdir(), 'DoroPetUninstall_*', 'uninstall.log'))
            if x not in before or os.path.getmtime(x) > before.get(x, 0)]
        if candidates:
            log = max(candidates, key=os.path.getmtime)
            try:
                if '用户取消卸载' in open(log, encoding='utf-8-sig', errors='replace').read():
                    break
            except OSError:
                pass
    text = ''
    if log and os.path.exists(log):
        text = open(log, encoding='utf-8-sig', errors='replace').read()
    print('日志:', log)
    print(text.strip()[:800])

    checks = [
        ('bat 正常退出', r.returncode == 0),
        ('ps1 被复制到 TEMP 并成功执行', '一键卸载开始' in text),
        ('确认窗体显示后自动取消', '用户取消卸载' in text),
        ('取消后安装目录保留', os.path.exists(p['app'])),
        ('取消后个人数据保留', os.path.exists(os.path.join(p['user'], 'config.json'))),
        ('中文路径无乱码', 'Doro智能安全桌宠' in text),
    ]
    for n, c in checks:
        print(('  [PASS] ' if c else '  [FAIL] ') + n)
    shutil.rmtree(SANDBOX, ignore_errors=True)
    return 0 if all(c for _, c in checks) else 1


if __name__ == '__main__':
    sys.exit(main())
