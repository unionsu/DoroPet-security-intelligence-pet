# -*- mode: python ; coding: utf-8 -*-
"""Doro 桌宠主程序打包配置：python -m PyInstaller build.spec --noconfirm

注意：语音识别（ctranslate2）与 PyQt5 打在同一个包里会段错误，
所以识别链路拆到独立的 DoroWhisper.exe（见 worker.spec），主程序只带界面+语音播报。
"""
import os
from PyInstaller.utils.hooks import collect_all

datas, binaries, hiddenimports = [], [], []

# 素材 + 语音模型 + 内置浏览器插件（设置中心一键装载的就是这份）
datas += [('assets', 'assets'),
          ('models/faster-whisper-small', 'models/faster-whisper-small'),
          ('extension', 'extension'),
          ('market', 'market'),           # 插件市场目录（内置 index.json）
          ('uninstall_res', 'uninstall')]     # 一键卸载器（独立 ps1 + bat + 标记）

for pkg in ('edge_tts', 'sounddevice', 'live2d', 'OpenGL'):
    try:
        d, b, h = collect_all(pkg)
        datas += d
        binaries += b
        hiddenimports += h
    except Exception as e:
        print('collect_all 跳过', pkg, e)

hiddenimports += [
    'PyQt5.QtMultimedia', 'PyQt5.QtNetwork', 'PyQt5.QtSvg', 'PyQt5.sip',
    'voice_io', 'numpy',
    'config_manager', 'llm_client', 'setup_ui', 'live2d_view', 'live2d_audio',
    'env_doctor', 'lpk_import', 'uninstall', 'site_learning', 'sys_guard',
    'task_agent',                   # 桌面智能体：受限白名单工具执行
    'settings_chat',                # 对话式设置 + 误报静默（本地白名单）
    'demo_mode',                    # 一键演示：独立沙箱，不读写真实站点记忆
    'demo_site',                    # 演示靶场：127.0.0.1 起真实可执行载荷的页面
    'risk_rules',                   # 与插件 rules.js 等价的本地规则引擎（演示真打分）
    'update_client',                # 联网更新：HTTPS 清单 + SHA256 + 下次启动替换
    'file_assistant',               # 文件管家：找文件 / 清理 / 标注 / 备忘录 / 查毒
    'file_ui',                      # 文件管家界面：体检卡 + 管家面板
    'edge_ext',                     # 浏览器插件安装助手：开发人员模式 / 装没装上
    'plugin_market',                # 插件市场：目录 / 安装 / 卸载 / 状态
    'doro_plus',                    # 增强包：整理 / 撤销 / 周报 / 记忆 / 保险箱 / 离线 TTS
    'doro_plus_ui',                 # 增强包界面（独立面板，不改设置中心页签）
    'doro_rivals',                  # 竞品功能移植：代理监视 / 脱敏 / 防漏 / 隐私守护
    'psutil',                       # 主机安全监控 + 任务工具：进程 / CPU / 流量采集
    'OpenGL.GL', 'OpenGL.platform.win32', 'live2d',
]

a = Analysis(
    ['doro_pet.py'],
    pathex=[os.path.abspath('.')],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    runtime_hooks=[],
    excludes=['faster_whisper', 'ctranslate2', 'av', 'tokenizers', 'onnxruntime',
              'torch', 'transformers', 'matplotlib', 'pandas', 'tkinter',
              'PyQt5.QtWebEngineWidgets', 'IPython', 'pytest', 'notebook',
              'sympy', 'networkx'],
    noarchive=False,
)
pyz = PYZ(a.pure, a.zipped_data)

exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name='DoroPet',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,          # 无控制台窗口
    icon='assets/doro.ico',
)

coll = COLLECT(
    exe, a.binaries, a.zipfiles, a.datas,
    strip=False, upx=False, upx_exclude=[],
    name='DoroPet',
)
