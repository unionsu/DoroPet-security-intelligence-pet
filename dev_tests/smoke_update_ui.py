# -*- coding: utf-8 -*-
"""联网更新 v2.8 离屏 Qt 冒烟测试：不联网、不启动事件循环、不模拟鼠标键盘。"""
import copy
import os
import sys
import types

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
SRC = os.path.join(ROOT, 'work', 'doro_pet')
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
sys.path.insert(0, SRC)

from PyQt5.QtWidgets import QApplication, QLabel  # noqa: E402

app = QApplication(sys.argv)

# 测试隔离：配置只写临时目录，绝不碰用户真实的 %APPDATA%\DoroPet
import os as _os, tempfile as _tf
_os.environ.setdefault('DOROPET_CONFIG_DIR', _tf.mkdtemp(prefix='doropet_cfgtest_'))
import config_manager as cm          # noqa: E402
import setup_ui                      # noqa: E402
import doro_pet as dp                 # noqa: E402
import update_client as upd           # noqa: E402

cm.save_config = lambda cfg: None    # 绝不写用户真实配置

PASS, FAIL = [], []


def check(name, cond, extra=''):
    (PASS if cond else FAIL).append(name)
    print(('  OK  ' if cond else '  FAIL ') + name +
          (('  -> ' + str(extra)) if extra else ''))


print('=== 联网更新 v2.8 离屏 Qt 冒烟测试 ===')

cfg = copy.deepcopy(dp.CFG)
cfg['upd_url'] = 'https://example.com/update.json'
cfg['upd_enabled'] = True
cfg['upd_check_on_start'] = True
cfg['upd_auto_download'] = False
dlg = setup_ui.SettingsDialog(cfg, tab=7)
check('设置中心仍是 11 个页签', dlg.tabs.count() == 11, dlg.tabs.count())
check('tab=7 定位到关于页', dlg.tabs.currentIndex() == 7)
check('更新控件齐全', all(hasattr(dlg, k) for k in (
    'e_update_url', 'c_upd_enabled', 'c_upd_start', 'c_upd_auto',
    'b_upd_check', 'b_upd_install', 'b_upd_rollback', 'l_update_status')))
check('更新源回填', dlg.e_update_url.text() == cfg['upd_url'])
check('下载按钮初始禁用', not dlg.b_upd_install.isEnabled())

# ---- 回调模拟：发现新版 → 可以下载；下载完成 → 提示下次启动生效 ----
dlg._on_update_finished({'mode': 'check', 'ok': True, 'available': True,
                         'version': '2.9', 'released': '2026-12-09',
                         'notes': '测试更新', 'version_code': 293,
                         'exe_url': 'https://example.com/a.exe',
                         'sha256': '0' * 64, 'size': 10})
check('发现新版文案', '发现新版本 v2.9' in dlg.l_update_status.text(),
      dlg.l_update_status.text())
check('发现新版后可下载', dlg.b_upd_install.isEnabled())

dlg._on_update_finished({'mode': 'download', 'ok': True, 'version': '2.9',
                         'msg': '新版已下载，下次启动自动安装'})
check('下载完成文案含下次启动', '下次启动' in dlg.l_update_status.text(),
      dlg.l_update_status.text())

dlg._on_update_finished({'mode': 'check', 'ok': False, 'error': '证书错误'})
check('失败文案不泄漏 Key', '证书错误' in dlg.l_update_status.text()
      and 'api' not in dlg.l_update_status.text().lower())

# ---- accept() 回写更新配置 ----
dlg.e_update_url.setText('https://example.com/new.json')
dlg.c_upd_enabled.setChecked(False)
dlg.c_upd_start.setChecked(False)
dlg.c_upd_auto.setChecked(True)
dlg.accept()
check('accept 回写更新源', cfg['upd_url'] == 'https://example.com/new.json')
check('accept 回写三个开关',
      cfg['upd_enabled'] is False and cfg['upd_check_on_start'] is False
      and cfg['upd_auto_download'] is True)

# ---- Worker 直接跑一遍本地清单，确认信号载荷结构 ----
import tempfile  # noqa: E402
import json  # noqa: E402
import hashlib  # noqa: E402
d = tempfile.mkdtemp(prefix='doropet_upd_ui_')
try:
    mp = os.path.join(d, 'u.json')
    with open(mp, 'w', encoding='utf-8') as f:
        json.dump({'version': '3.0', 'version_code': 300, 'notes': '测试',
                   'exe_url': 'https://example.com/a.exe', 'sha256': '0' * 64,
                   'size': 10}, f)
    url = 'file:///' + mp.replace('\\', '/')
    got = {}
    w = setup_ui.UpdateWorker('check', {'upd_url': url}, allow_file=True)
    w.finished.connect(lambda r: got.update(r))
    w.run()
    check('Worker 检查返回结构', got.get('ok') and got.get('available')
          and got.get('version_code') == 300, got.get('error', ''))
finally:
    import shutil  # noqa: E402
    shutil.rmtree(d, ignore_errors=True)

# ---- 托盘入口：无更新源 / 关闭更新时只提示，不起线程 ----
class TrayStub:
    def __init__(self):
        self.messages = []

    def showMessage(self, *a, **k):
        self.messages.append(a)


class BubbleStub:
    def __init__(self):
        self.lines = []

    def append_status(self, s):
        self.lines.append(s)


stub = types.SimpleNamespace(_upd_thread=None, tray=TrayStub(),
                             bubble=BubbleStub(), last_active=0)
old_cfg = dict(dp.CFG)
try:
    dp.CFG['upd_url'] = ''
    dp.CFG['upd_enabled'] = True
    dp.Pet.check_update(stub, manual=True)
    check('无更新源只提示不起线程', stub._upd_thread is None
          and any('更新源' in str(m) for m in stub.tray.messages))
    dp.CFG['upd_url'] = 'https://example.com/u.json'
    dp.CFG['upd_enabled'] = False
    dp.Pet.check_update(stub, manual=True)
    check('关闭更新不检查', stub._upd_thread is None
          and any('未开启' in str(m) for m in stub.tray.messages))
finally:
    dp.CFG.clear()
    dp.CFG.update(old_cfg)

check('版本号已是 v2.9.9', upd.CURRENT_VERSION == '2.9.9')
check('关于页显示 v2.9.9', any('v2.9.9' in x.text()
                            for x in dlg.findChildren(QLabel)))

print('\n=== 汇总 %d PASS / %d FAIL ===' % (len(PASS), len(FAIL)))
if FAIL:
    print('失败项：' + '；'.join(FAIL))
sys.exit(1 if FAIL else 0)
