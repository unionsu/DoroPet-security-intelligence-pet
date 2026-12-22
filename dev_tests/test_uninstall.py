# -*- coding: utf-8 -*-
"""一键卸载器沙盒演练（不会碰真实的 Doro 安装与用户数据）

覆盖：
  1) 完整卸载（含个人数据）→ 程序目录/配置/插件/快捷方式全清，无关文件不动
  2) 保留个人数据 → 配置与 Live2D 模型仍在
  3) 安全阀门 → 缺少 .doro_pkg 时拒绝删除任何东西
  4) 注册表自启项确实被删除（用临时假值，跑完恢复用户原值）
  5) 中文路径、空格路径全程无乱码
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import winreg

HERE = os.path.dirname(os.path.abspath(__file__))
WORK = os.path.dirname(HERE)
SANDBOX = os.path.join(WORK, 'uninstall_sandbox')
PS1_SRC = os.path.join(WORK, 'doro_pet', 'uninstall_res', 'uninstaller.ps1')
BAT_SRC = os.path.join(WORK, 'doro_pet', 'uninstall_res', '一键卸载.bat')
MARKER_SRC = os.path.join(WORK, 'doro_pet', 'uninstall_res', '.doro_pkg')
RUN_KEY = r'Software\Microsoft\Windows\CurrentVersion\Run'


def make_sandbox():
    if os.path.exists(SANDBOX):
        shutil.rmtree(SANDBOX, ignore_errors=True)
    app = os.path.join(SANDBOX, 'Doro智能安全桌宠 v2.0')   # 中文 + 空格
    internal = os.path.join(app, '_internal', 'uninstall')
    os.makedirs(internal)
    open(os.path.join(app, 'DoroPet.exe'), 'wb').write(b'MZ fake exe')
    shutil.copy2(MARKER_SRC, os.path.join(app, '.doro_pkg'))
    shutil.copy2(PS1_SRC, os.path.join(internal, 'uninstaller.ps1'))
    shutil.copy2(BAT_SRC, os.path.join(app, '一键卸载.bat'))
    open(os.path.join(app, 'config.json'), 'w', encoding='utf-8').write('{}')
    open(os.path.join(app, '使用说明.txt'), 'w', encoding='utf-8').write('说明')

    user = os.path.join(SANDBOX, 'User', 'AppData', 'Roaming', 'DoroPet')
    live2d = os.path.join(user, 'live2d', 'my_model')
    os.makedirs(live2d)
    open(os.path.join(user, 'config.json'), 'w', encoding='utf-8').write('{"api_key":"enc:v1:xxx"}')
    open(os.path.join(live2d, 'a.model3.json'), 'w', encoding='utf-8').write('{}')

    local = os.path.join(SANDBOX, 'User', 'AppData', 'Local', 'DoroPet', 'WebRiskGuard')
    os.makedirs(local)
    open(os.path.join(local, 'manifest.json'), 'w', encoding='utf-8').write('{}')

    desktop = os.path.join(SANDBOX, 'User', 'Desktop')
    os.makedirs(desktop)
    open(os.path.join(desktop, 'Doro 智能安全桌宠.lnk'), 'wb').write(
        b'\x00\x00' + 'DoroPet.exe'.encode('utf-16-le') + b'\x00' + b'DoroPet.exe')
    open(os.path.join(desktop, 'Doro-fake.lnk'), 'wb').write(b'\x00OtherSoftware.exe\x00')
    open(os.path.join(desktop, '我的文档.lnk'), 'wb').write(b'\x00OtherSoftware.exe\x00')

    return {
        'app': app,
        'user': user,
        'local': os.path.dirname(local),
        'ext': local,
        'desktop': desktop,
    }


def run_worker(paths, remove_user, extra_env=None, with_marker=True):
    """把 ps1 复制出安装目录再跑（真实流程），返回 (returncode, 日志文本)"""
    tmp = tempfile.mkdtemp(prefix='DoroUninstallTest_')
    ps1 = os.path.join(tmp, 'uninstaller.ps1')
    shutil.copy2(os.path.join(paths['app'], '_internal', 'uninstall', 'uninstaller.ps1'), ps1)
    log = os.path.join(tmp, 'uninstall.log')
    env = os.environ.copy()
    env.update({
        'DORO_APP_DIR': paths['app'],
        'DORO_CONFIRMED': '1',
        'DORO_SANDBOX': '1',
        'DORO_REMOVE_USER': '1' if remove_user else '0',
        'DORO_REMOVE_EXT': '1',
        'DORO_REMOVE_LNK': '1',
        'DORO_LOG': log,
        'DORO_USER_DIR': paths['user'],
        'DORO_LOCAL_DIR': paths['local'],
        'DORO_DESKTOP_DIRS': paths['desktop'],
    })
    if extra_env:
        env.update(extra_env)
    cp = subprocess.run(
        ['powershell.exe', '-NoProfile', '-STA', '-ExecutionPolicy', 'Bypass', '-File', ps1],
        env=env, cwd=tmp, capture_output=True, timeout=180)
    text = open(log, encoding='utf-8-sig', errors='replace').read() if os.path.exists(log) else ''
    return cp.returncode, text, (cp.stdout or b'').decode('utf-8', 'replace') + \
        (cp.stderr or b'').decode('utf-8', 'replace')


def check(name, cond, detail=''):
    print(('  [PASS] ' if cond else '  [FAIL] ') + name + (('  -> ' + detail) if detail else ''))
    return bool(cond)


def main():
    results = []
    print('PS1 源文件:', PS1_SRC, os.path.exists(PS1_SRC))
    assert os.path.exists(PS1_SRC)

    # ---------------- 用例 1：完整卸载（含个人数据） ----------------
    print('\n=== 用例 1：完整卸载（含个人数据 / 中文路径）===')
    p = make_sandbox()

    # 注册表：备份用户真实值，写假值，测完恢复
    key = winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN_KEY, 0,
                             winreg.KEY_READ | winreg.KEY_WRITE)
    try:
        try:
            orig = winreg.QueryValueEx(key, 'DoroPet')
            had = True
        except FileNotFoundError:
            orig, had = None, False
        winreg.SetValueEx(key, 'DoroPet', 0, winreg.REG_SZ, '"C:\\fake\\DoroPet.exe"')
    finally:
        key.Close()

    try:
        rc, log, out = run_worker(p, remove_user=True)
        print('  返回码:', rc)
        if out.strip():
            print('  控制台:', out.strip()[:400])
        results.append(check('安装目录（中文+空格）被完整删除', not os.path.exists(p['app'])))
        results.append(check('个人数据目录被删除', not os.path.exists(p['user'])))
        results.append(check('插件副本被删除', not os.path.exists(p['ext'])))
        results.append(check('Doro 快捷方式被删除',
                             not os.path.exists(os.path.join(p['desktop'], 'Doro 智能安全桌宠.lnk'))))
        results.append(check('同名但无关的 lnk 保留',
                             os.path.exists(os.path.join(p['desktop'], 'Doro-fake.lnk'))))
        results.append(check('完全无关的 lnk 保留',
                             os.path.exists(os.path.join(p['desktop'], '我的文档.lnk'))))
        k2 = winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY)
        try:
            try:
                winreg.QueryValueEx(k2, 'DoroPet')
                reg_deleted = False
            except FileNotFoundError:
                reg_deleted = True
        finally:
            k2.Close()
        results.append(check('HKCU Run\\DoroPet 自启项被删除', reg_deleted))
        results.append(check('日志记录了安全校验通过', '卸载结束' in log and '安全校验失败' not in log))
        results.append(check('无删除失败项', '失败项 0 个' in log, log[-300:].replace('\n', ' | ') if '失败项 0 个' not in log else ''))
    finally:
        k3 = winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN_KEY, 0,
                                winreg.KEY_READ | winreg.KEY_WRITE)
        try:
            if had:
                winreg.SetValueEx(k3, 'DoroPet', 0, orig[1], orig[0])
            else:
                try:
                    winreg.DeleteValue(k3, 'DoroPet')
                except FileNotFoundError:
                    pass
        finally:
            k3.Close()

    # ---------------- 用例 2：默认保留个人数据 ----------------
    print('\n=== 用例 2：默认卸载（保留个人数据）===')
    p = make_sandbox()
    rc, log, out = run_worker(p, remove_user=False,
                              extra_env={'DORO_SKIP_REGISTRY': '1'})
    print('  返回码:', rc)
    results.append(check('安装目录已删除', not os.path.exists(p['app'])))
    results.append(check('个人配置保留', os.path.exists(os.path.join(p['user'], 'config.json'))))
    results.append(check('导入的 Live2D 模型保留',
                         os.path.exists(os.path.join(p['user'], 'live2d', 'my_model', 'a.model3.json'))))
    results.append(check('插件副本仍被删除', not os.path.exists(p['ext'])))
    results.append(check('日志写明个人数据=False（不删）', '个人数据=False' in log))
    results.append(check('无删除失败项', '失败项 0 个' in log))

    # ---------------- 用例 3：安全阀门 ----------------
    print('\n=== 用例 3：缺少 .doro_pkg 时拒绝删除 ===')
    p = make_sandbox()
    os.remove(os.path.join(p['app'], '.doro_pkg'))
    rc, log, out = run_worker(p, remove_user=True,
                              extra_env={'DORO_SKIP_REGISTRY': '1'})
    print('  返回码:', rc, '(期望 2)')
    results.append(check('返回码为 2（拒绝执行）', rc == 2))
    results.append(check('安装目录未被删', os.path.exists(p['app'])))
    results.append(check('个人数据未被删', os.path.exists(os.path.join(p['user'], 'config.json'))))
    results.append(check('插件副本未被删', os.path.exists(os.path.join(p['ext'], 'manifest.json'))))
    results.append(check('日志写明安全校验失败', '安全校验失败' in log))

    # ---------------- 用例 4：缺 DoroPet.exe 也拒绝 ----------------
    print('\n=== 用例 4：缺少 DoroPet.exe 时拒绝删除 ===')
    p = make_sandbox()
    os.remove(os.path.join(p['app'], 'DoroPet.exe'))
    rc, log, out = run_worker(p, remove_user=True,
                              extra_env={'DORO_SKIP_REGISTRY': '1'})
    results.append(check('返回码为 2（拒绝执行）', rc == 2))
    results.append(check('安装目录未被删', os.path.exists(p['app'])))

    shutil.rmtree(SANDBOX, ignore_errors=True)
    print('\n=== 汇总: %d/%d PASS ===' % (sum(results), len(results)))
    print(json.dumps({'passed': sum(results), 'total': len(results)}, ensure_ascii=False))
    return 0 if all(results) else 1


if __name__ == '__main__':
    sys.exit(main())
