# -*- coding: utf-8 -*-
"""一键卸载启动器（程序内入口）

关键点：卸载器 ps1 必须先复制出安装目录再运行，否则删目录时会把正在执行
的脚本一起删掉；主程序也要先退出，才能释放 DoroPet.exe 的文件句柄。

参数一律通过环境变量传给 PowerShell（不用命令行拼字符串），这样中文路径、
空格、& 之类特殊字符都不会被 cmd 代码页或引号解析破坏。
"""
import os
import shutil
import subprocess
import sys
import tempfile

import config_manager as cm

FROZEN = bool(getattr(sys, 'frozen', False))
APP_DIR = os.path.dirname(sys.executable) if FROZEN else os.path.dirname(os.path.abspath(__file__))
RES = getattr(sys, '_MEIPASS', APP_DIR)
MARKER = '.doro_pkg'

# 打包后位于 _internal/uninstall/uninstaller.ps1；源码运行时在 uninstall_res/
PS1_CANDIDATES = [
    os.path.join(RES, 'uninstall', 'uninstaller.ps1'),
    os.path.join(APP_DIR, 'uninstall_res', 'uninstaller.ps1'),
]


def package_valid() -> bool:
    """安全阀门：只认真正的 Doro 发布包，绝不误删别的目录"""
    return (os.path.isfile(os.path.join(APP_DIR, MARKER)) and
            os.path.isfile(os.path.join(APP_DIR, 'DoroPet.exe')))


def worker_script():
    for p in PS1_CANDIDATES:
        if os.path.isfile(p):
            return p
    return None


def plan():
    """给确认对话框展示的清理清单：[(说明, 路径), ...]"""
    return [
        ('程序目录（整个文件夹）', APP_DIR),
        ('开机自启动项', r'HKCU\Software\Microsoft\Windows\CurrentVersion\Run\DoroPet'),
        ('正在运行的 DoroPet / DoroWhisper 进程', '任务管理器'),
        ('浏览器插件副本', cm.EXTENSION_DST),
        ('桌面 / 开始菜单快捷方式', '桌面、开始菜单、启动文件夹'),
        ('个人配置 / API Key / Live2D 模型（可选）', cm.APP_DIR),
    ]


def user_data_size_text():
    """粗略统计个人数据大小，给确认框一个直观提示（不做递归大扫描）"""
    total = 0
    for root, _, files in os.walk(cm.APP_DIR):
        for name in files:
            try:
                total += os.path.getsize(os.path.join(root, name))
            except OSError:
                pass
        if total > 200 * 1024 * 1024:      # 超过 200MB 就不继续数了
            break
    if total < 1024 * 1024:
        return '%.0f KB' % (total / 1024.0)
    return '%.1f MB' % (total / 1024.0 / 1024.0)


def launch(remove_user=False, remove_ext=True, remove_lnk=True,
           open_extensions=False, wait_pid=None):
    """启动独立卸载器。返回 (ok, 说明/临时目录)。

    调用方在成功后必须立刻退出主程序，让卸载器能删掉 exe。
    """
    if not package_valid():
        return False, ('当前目录不是完整的 Doro 发布包（缺少 .doro_pkg 或 DoroPet.exe）。\n'
                       '为防止误删，卸载已中止。\n'
                       '如果你用的是源码版，请改用发布包里的「一键卸载.bat」。')
    src = worker_script()
    if not src:
        return False, '找不到卸载器脚本 uninstaller.ps1，安装包可能不完整。'

    tmp = tempfile.mkdtemp(prefix='DoroPetUninstall_')
    dst = os.path.join(tmp, 'uninstaller.ps1')
    try:
        shutil.copy2(src, dst)
    except Exception as e:
        return False, '复制卸载器失败：%s' % e

    env = os.environ.copy()
    env.update({
        'DORO_APP_DIR': APP_DIR,
        'DORO_CONFIRMED': '1',                       # 程序内已经确认过
        'DORO_REMOVE_USER': '1' if remove_user else '0',
        'DORO_REMOVE_EXT': '1' if remove_ext else '0',
        'DORO_REMOVE_LNK': '1' if remove_lnk else '0',
        'DORO_OPEN_EXTENSIONS': '1' if open_extensions else '0',
        'DORO_WAIT_PID': str(wait_pid or os.getpid()),
        'DORO_LOG': os.path.join(tmp, 'uninstall.log'),
    })

    # 注意：不能用 DETACHED_PROCESS(0x8)——实测 PowerShell 5.1 在该标志下
    # 会「返回 0 但根本不执行 -File 脚本」，卸载会静默失效。
    # CREATE_NO_WINDOW 才是 GUI 程序里无窗口启动 PowerShell 的正确姿势。
    flags = 0
    breakaway = 0
    if os.name == 'nt':
        flags = 0x08000000 | 0x00000200        # CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP
        breakaway = 0x01000000                 # CREATE_BREAKAWAY_FROM_JOB
    cmd = ['powershell.exe', '-NoProfile', '-STA', '-ExecutionPolicy', 'Bypass',
           '-File', dst]

    def _spawn(f):
        return subprocess.Popen(
            cmd, cwd=tmp, env=env, close_fds=True, creationflags=f,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL)

    try:
        try:
            _spawn(flags | breakaway)
        except OSError:
            # 某些环境不允许脱离作业对象，退回普通无窗口模式
            _spawn(flags)
    except Exception as e:
        return False, '启动卸载器失败：%s' % e
    return True, tmp
