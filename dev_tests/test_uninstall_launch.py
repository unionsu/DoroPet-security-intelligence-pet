# -*- coding: utf-8 -*-
"""验证程序内「一键卸载」按钮的真实调用链：
   uninstall.launch() -> 复制 ps1 到 TEMP -> detached PowerShell -> 清理沙盒
"""
import os
import shutil
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_uninstall import make_sandbox, SANDBOX  # noqa: E402

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'doro_pet')))
import uninstall  # noqa: E402


def main():
    p = make_sandbox()
    # 模拟 frozen 环境：把发布目录指到沙盒，绕过源码树的安全阀门
    uninstall.APP_DIR = p['app']
    os.environ.update({
        'DORO_SANDBOX': '1',          # 不弹完成框、保留日志
        'DORO_SKIP_KILL': '1',
        'DORO_SKIP_REGISTRY': '1',
        'DORO_USER_DIR': p['user'],
        'DORO_LOCAL_DIR': p['local'],
        'DORO_DESKTOP_DIRS': p['desktop'],
    })
    print('package_valid =', uninstall.package_valid())
    print('worker_script =', uninstall.worker_script())
    ok, info = uninstall.launch(remove_user=True, remove_ext=True,
                                remove_lnk=True, open_extensions=False,
                                wait_pid=999999)
    print('launch ->', ok, info)
    if not ok:
        return 1
    log = os.path.join(info, 'uninstall.log')
    for _ in range(60):
        if os.path.exists(log) and '卸载结束' in open(log, encoding='utf-8-sig', errors='replace').read():
            break
        time.sleep(0.5)
    text = open(log, encoding='utf-8-sig', errors='replace').read() if os.path.exists(log) else ''
    print('--- 日志 ---')
    print(text.strip()[:1000])
    checks = [
        ('独立卸载器成功启动并完成', '卸载结束' in text),
        ('安装目录已删除', not os.path.exists(p['app'])),
        ('个人数据已删除', not os.path.exists(p['user'])),
        ('插件副本已删除', not os.path.exists(p['ext'])),
        ('Doro 快捷方式已删除',
         not os.path.exists(os.path.join(p['desktop'], 'Doro 智能安全桌宠.lnk'))),
        ('无关快捷方式保留', os.path.exists(os.path.join(p['desktop'], 'Doro-fake.lnk'))),
        ('无失败项', '失败项 0 个' in text),
    ]
    for n, c in checks:
        print(('  [PASS] ' if c else '  [FAIL] ') + n)
    shutil.rmtree(SANDBOX, ignore_errors=True)
    shutil.rmtree(info, ignore_errors=True)
    return 0 if all(c for _, c in checks) else 1


if __name__ == '__main__':
    sys.exit(main())
