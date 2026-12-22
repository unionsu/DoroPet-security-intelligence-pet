# -*- coding: utf-8 -*-
"""组装 v2.9.5 发布包（演示恢复整页拦截警示 / 演示不再自己结束 / 演示卡可拖动），并重新生成两个交付用 zip。

用法：python assemble_release_v6.py [--zip-only]
"""
import json
import os
import re
import shutil
import sys
import zipfile

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
WORK = os.path.join(ROOT, 'work')
SRC = os.path.join(WORK, 'doro_pet')
DIST = os.path.join(SRC, 'dist_v31', 'DoroPet')
REL = os.path.join(WORK, 'release', 'Doro智能安全桌宠')
TPL = os.path.join(WORK, 'release_template')
URES = os.path.join(SRC, 'uninstall_res')
OUT = os.path.join(ROOT, 'outputs')
PORTABLE = os.path.join(OUT, 'Doro智能安全桌宠_便携版.zip')
SOURCE = os.path.join(OUT, 'Doro智能安全桌宠_源码.zip')


def log(*a):
    print(*a, flush=True)


# ---------------------------------------------------------------- 发布前体检
# 只要发布目录里出现本机用户名 / 真实密钥特征，就直接中止打包。
SECRET_PATTERNS = [
    (re.compile(rb'enc:v1:[A-Za-z0-9+/=]{16,}'), '加密后的真实 Key'),
    (re.compile(rb'eyJhbGciOi[A-Za-z0-9._-]{20,}'), 'JWT 格式 API Key 明文'),
    (re.compile(rb'(?<![A-Za-z0-9])sk-[A-Za-z0-9_-]{20,}'), 'sk- 开头 API Key 明文（含 sk-api-- 新格式）'),
    (re.compile(rb'C:\\+Users\\+34212', re.I), '本机用户名绝对路径'),
    (re.compile(rb'C:/Users/34212', re.I), '本机用户名绝对路径'),
]
TEXT_EXT = {'.json', '.txt', '.md', '.py', '.ini', '.cfg', '.bat', '.cmd',
            '.ps1', '.spec', '.js', '.html', '.css', '.yaml', '.yml'}
SCAN_MAX = 8 * 1024 * 1024


def assert_no_secret(root):
    """扫描发布目录文本文件，发现密钥或本机路径即抛错。返回被扫文件数。"""
    problems = []
    n = 0
    for base, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d != '__pycache__']
        for name in files:
            ext = os.path.splitext(name)[1].lower()
            if ext not in TEXT_EXT:
                continue
            p = os.path.join(base, name)
            try:
                if os.path.getsize(p) > SCAN_MAX:
                    continue
                data = open(p, 'rb').read()
            except OSError:
                continue
            n += 1
            for rx, tag in SECRET_PATTERNS:
                m = rx.search(data)
                if m:
                    problems.append('%s :: %s :: %r' % (
                        os.path.relpath(p, root), tag,
                        data[max(0, m.start() - 20):m.start() + 30]))
    # 出厂配置必须彻底空白
    cfg_p = os.path.join(root, 'config.json')
    if os.path.isfile(cfg_p):
        cfg = json.load(open(cfg_p, encoding='utf-8'))
        if cfg.get('api_key'):
            problems.append('config.json :: api_key 非空 → 出厂配置必须为空')
        if cfg.get('base_url'):
            problems.append('config.json :: base_url 非空 → 出厂配置必须为空')
        # 出厂包必须自带可用的更新源，否则同伴解压后得手动填网址
        _u = str(cfg.get('upd_url') or '').strip()
        if not _u:
            problems.append('config.json :: upd_url 为空 → 同伴解压后无法联网更新')
        elif 'sharecode=' not in _u:
            problems.append('config.json :: upd_url 缺 sharecode → 匿名访问会拿到「链接不完整」页')

    log('\n[体检] 已扫描 %d 个文本文件' % n)
    if problems:
        log('[体检] 发现 %d 处问题：' % len(problems))
        for s in problems:
            log('   ! ' + s)
        raise SystemExit('发布中止：发布目录中存在密钥或本机隐私信息')
    log('[体检] 通过：无密钥明文、无加密残留、无本机路径')
    return n


def assemble():
    exe = os.path.join(DIST, 'DoroPet.exe')
    internal = os.path.join(DIST, '_internal')
    assert os.path.isfile(exe), '找不到新打包的 DoroPet.exe: ' + exe
    assert os.path.isfile(os.path.join(internal, 'uninstall', 'uninstaller.ps1')), \
        '打包结果里缺少 _internal/uninstall/uninstaller.ps1'
    os.makedirs(REL, exist_ok=True)

    # 只替换 PyInstaller 产出的两部分，用户数据/插件/靶场/说明等保持原样
    log('替换 DoroPet.exe ...')
    shutil.copy2(exe, os.path.join(REL, 'DoroPet.exe'))
    # 直接覆盖，不整目录删除：既避开批量删除保护，也避免误删用户目录内容。
    # v6/v7 的 _internal 文件清单一致，只是 PYZ / base_library.zip 内容不同。
    old_internal = os.path.join(REL, '_internal')
    log('覆盖 _internal ...')
    shutil.copytree(internal, old_internal, dirs_exist_ok=True)

    for name in ('一键卸载.bat', '.doro_pkg'):
        shutil.copy2(os.path.join(URES, name), os.path.join(REL, name))
        log('加入', name)
    shutil.copy2(os.path.join(TPL, '使用说明.txt'), os.path.join(REL, '使用说明.txt'))
    log('更新 使用说明.txt')

    # 出厂 config.json 必须是空白模板，绝不能带个人 Key
    shutil.copy2(os.path.join(TPL, 'config.json'), os.path.join(REL, 'config.json'))
    shutil.copy2(os.path.join(TPL, 'update_manifest.example.json'),
                 os.path.join(REL, 'update_manifest.example.json'))
    log('加入 update_manifest.example.json（服务端清单模板）')

    log('\n发布目录顶层文件：')
    for n in sorted(os.listdir(REL)):
        p = os.path.join(REL, n)
        log('  %-32s %s' % (n, 'DIR' if os.path.isdir(p) else '%.1f MB' % (os.path.getsize(p) / 1048576.0)))

    assert_no_secret(REL)


def make_portable_zip():
    tmp = PORTABLE + '.tmp'
    log('\n打包便携版 zip ...')
    with zipfile.ZipFile(tmp, 'w', zipfile.ZIP_DEFLATED, compresslevel=5,
                         allowZip64=True) as z:
        for base, dirs, files in os.walk(REL):
            dirs[:] = [d for d in dirs if d != '__pycache__']
            for name in files:
                # 运行期日志一律不进包
                if name == 'doro_crash.log' or name.endswith('.log'):
                    continue
                p = os.path.join(base, name)
                arc = os.path.join('Doro智能安全桌宠', os.path.relpath(p, REL))
                z.write(p, arc)
    os.replace(tmp, PORTABLE)
    log('完成: %.1f MB' % (os.path.getsize(PORTABLE) / 1048576.0))


# 源码包里不该出现的开发残留（构建日志、临时草稿、测试大图）
SOURCE_DROP = re.compile(
    r'^(DoroPet源码/(mini[a-z0-9_]*\.(py|spec)|.*_log\.txt|main_log\.txt|'
    r'build_log[0-9]*\.txt|pet_test3\.png))$')


def make_source_zip():
    """以旧源码包为基础，覆盖改动文件并加入卸载相关新文件"""
    if not os.path.exists(SOURCE):
        log('源码包不存在，跳过')
        return
    override = {}
    for name in ('doro_pet.py', 'setup_ui.py', 'build.spec', 'config_manager.py',
                 'live2d_view.py', 'live2d_audio.py', 'lpk_import.py',
                 'test_lpk_compat.py', 'site_learning.py', 'sys_guard.py',
                 'task_agent.py', 'settings_chat.py', 'demo_mode.py',
                 'update_client.py', 'llm_client.py', '启动Doro桌宠.bat'):
        p = os.path.join(SRC, name)
        if os.path.isfile(p):
            override['DoroPet源码/' + name] = p
    override['DoroPet源码/发布说明/使用说明.txt'] = os.path.join(TPL, '使用说明.txt')
    override['DoroPet源码/发布说明/update_manifest.example.json'] = \
        os.path.join(TPL, 'update_manifest.example.json')
    # 测试证据：v2.5 主机监控 + v2.6 桌面智能体 + v2.7 演示 + v2.8 联网更新 + v2.9 对话设置
    for arc, name in (
        ('DoroPet源码/主机监控测试/test_sys_guard.py', 'test_sys_guard.py'),
        ('DoroPet源码/主机监控测试/smoke_sys_guard_ui.py', 'smoke_sys_guard_ui.py'),
        ('DoroPet源码/桌面智能体测试/test_task_agent.py', 'test_task_agent.py'),
        ('DoroPet源码/桌面智能体测试/smoke_task_ui.py', 'smoke_task_ui.py'),
        ('DoroPet源码/模型适配测试/test_model_migration.py', 'test_model_migration.py'),
        ('DoroPet源码/一键演示测试/test_demo_mode.py', 'test_demo_mode.py'),
        ('DoroPet源码/一键演示测试/smoke_demo_ui.py', 'smoke_demo_ui.py'),
        ('DoroPet源码/联网更新测试/test_update_client.py', 'test_update_client.py'),
        ('DoroPet源码/联网更新测试/smoke_update_ui.py', 'smoke_update_ui.py'),
        ('DoroPet源码/对话设置测试/test_settings_chat.py', 'test_settings_chat.py'),
        ('DoroPet源码/对话设置测试/smoke_settings_chat_ui.py', 'smoke_settings_chat_ui.py'),
    ):
        p = os.path.join(WORK, 'dev_tests', name)
        if os.path.isfile(p):
            override[arc] = p
    extra = {
        'DoroPet源码/uninstall.py': os.path.join(SRC, 'uninstall.py'),
        'DoroPet源码/uninstall_res/uninstaller.ps1': os.path.join(URES, 'uninstaller.ps1'),
        'DoroPet源码/uninstall_res/一键卸载.bat': os.path.join(URES, '一键卸载.bat'),
        'DoroPet源码/uninstall_res/.doro_pkg': os.path.join(URES, '.doro_pkg'),
        'DoroPet源码/卸载器测试/test_uninstall.py': os.path.join(WORK, 'dev_tests', 'test_uninstall.py'),
        'DoroPet源码/卸载器测试/test_uninstall_gui.py': os.path.join(WORK, 'dev_tests', 'test_uninstall_gui.py'),
        'DoroPet源码/卸载器测试/test_uninstall_launch.py': os.path.join(WORK, 'dev_tests', 'test_uninstall_launch.py'),
        'DoroPet源码/卸载器测试/test_uninstall_bat.py': os.path.join(WORK, 'dev_tests', 'test_uninstall_bat.py'),
        'DoroPet源码/语音与界面测试/test_live2d_voice_ui.py': os.path.join(WORK, 'dev_tests', 'test_live2d_voice_ui.py'),
        'DoroPet源码/更新发布工具/make_update_manifest.py': os.path.join(SRC, '..', 'scripts', 'make_update_manifest.py'),
    }
    tmp = SOURCE + '.tmp'
    old = zipfile.ZipFile(SOURCE, 'r')
    names = set(old.namelist())
    dropped = []
    with zipfile.ZipFile(tmp, 'w', zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for item in old.infolist():
            if SOURCE_DROP.match(item.filename):
                dropped.append(item.filename)
                continue
            data = open(override[item.filename], 'rb').read() if item.filename in override \
                else old.read(item.filename)
            z.writestr(item.filename, data)
        # override 里如果出现了旧包没有的新文件（如 live2d_audio.py），也要写进去
        for arc, path in override.items():
            if arc not in names and os.path.isfile(path):
                z.write(path, arc)
        for arc, path in extra.items():
            if arc in names or not os.path.isfile(path):
                continue
            z.write(path, arc)
    old.close()
    os.replace(tmp, SOURCE)
    log('源码包剔除开发残留 %d 个：%s' % (len(dropped), ', '.join(
        os.path.basename(x) for x in dropped) or '(无)'))
    log('源码包完成: %.2f MB' % (os.path.getsize(SOURCE) / 1048576.0))


def audit_zips():
    """打包后再从 zip 层面复检一遍，防止漏网。"""
    sys.path.insert(0, os.path.join(WORK, 'dev_tests'))
    bad = 0
    for path in (PORTABLE, SOURCE):
        if not os.path.isfile(path):
            continue
        log('\n[复检] %s' % os.path.basename(path))
        with zipfile.ZipFile(path) as z:
            for i in z.infolist():
                if i.is_dir():
                    continue
                ext = os.path.splitext(i.filename)[1].lower()
                if ext not in TEXT_EXT or i.file_size > SCAN_MAX:
                    continue
                data = z.read(i)
                for rx, tag in SECRET_PATTERNS:
                    m = rx.search(data)
                    if m:
                        bad += 1
                        log('   ! %s :: %s' % (i.filename, tag))
    if bad:
        raise SystemExit('复检未通过，存在 %d 处可疑内容' % bad)
    log('\n[复检] 通过：两个 zip 均无密钥与本机路径残留')


if __name__ == '__main__':
    if '--zip-only' not in sys.argv:
        assemble()
    make_portable_zip()
    make_source_zip()
    audit_zips()
    log('\n全部完成')
