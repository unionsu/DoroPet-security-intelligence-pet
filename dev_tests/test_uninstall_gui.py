# -*- coding: utf-8 -*-
"""验证「双击 一键卸载.bat」走的 GUI 确认窗体：能弹出、中文正常、取消不误删。

窗体带 4 秒自动取消钩子（DORO_GUI_SELFTEST），所以无需人工点击。
期间截一张屏，供人工核对布局与中文显示。
"""
import os
import shutil
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_uninstall import make_sandbox, SANDBOX  # noqa: E402

PREVIEW = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'preview'))
SHOT = os.path.join(PREVIEW, 'uninstall_dialog.png')


def main():
    p = make_sandbox()
    tmp = tempfile.mkdtemp(prefix='DoroUninstallGUI_')
    ps1 = os.path.join(tmp, 'uninstaller.ps1')
    shutil.copy2(os.path.join(p['app'], '_internal', 'uninstall', 'uninstaller.ps1'), ps1)
    log = os.path.join(tmp, 'uninstall.log')

    env = os.environ.copy()
    env.update({
        'DORO_APP_DIR': p['app'],
        'DORO_CONFIRMED': '0',          # 走 GUI 确认
        'DORO_GUI_SELFTEST': '1',       # 4 秒后自动取消
        'DORO_SANDBOX': '1',
        'DORO_SKIP_KILL': '1',
        'DORO_SKIP_REGISTRY': '1',
        'DORO_LOG': log,
        'DORO_USER_DIR': p['user'],
        'DORO_LOCAL_DIR': p['local'],
        'DORO_DESKTOP_DIRS': p['desktop'],
    })
    proc = subprocess.Popen(
        ['powershell.exe', '-NoProfile', '-STA', '-ExecutionPolicy', 'Bypass', '-File', ps1],
        env=env, cwd=tmp, stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    # 窗体 TopMost 居中，截中间一块足够核对中文与布局
    try:
        from PIL import ImageGrab
        time.sleep(2.0)
        img = ImageGrab.grab()
        w, h = img.size
        cw, ch = min(760, w), min(660, h)
        crop = img.crop(((w - cw) // 2, (h - ch) // 2, (w + cw) // 2, (h + ch) // 2))
        os.makedirs(PREVIEW, exist_ok=True)
        crop.save(SHOT)
        img.save(os.path.join(PREVIEW, 'uninstall_dialog_full.png'))
        print('截图:', SHOT, crop.size)
    except Exception as e:
        print('截图跳过:', e)

    out, err = proc.communicate(timeout=60)
    text = open(log, encoding='utf-8-sig', errors='replace').read() if os.path.exists(log) else ''
    print('返回码:', proc.returncode)
    print('stdout:', (out or b'').decode('utf-8', 'replace').strip()[:400])
    print('stderr:', (err or b'').decode('utf-8', 'replace').strip()[:400])
    print('--- 日志 ---')
    print(text.strip()[:1200])

    ok = [
        ('窗体正常构建并显示（无异常）', '确认窗体异常' not in text and proc.returncode == 0),
        ('自动取消后未删除任何文件', '用户取消卸载' in text),
        ('安装目录仍在', os.path.exists(p['app'])),
        ('个人数据仍在', os.path.exists(os.path.join(p['user'], 'config.json'))),
        ('插件副本仍在', os.path.exists(os.path.join(p['ext'], 'manifest.json'))),
    ]
    for name, cond in ok:
        print(('  [PASS] ' if cond else '  [FAIL] ') + name)
    shutil.rmtree(SANDBOX, ignore_errors=True)
    return 0 if all(c for _, c in ok) else 1


if __name__ == '__main__':
    sys.exit(main())
