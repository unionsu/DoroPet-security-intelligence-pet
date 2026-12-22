# -*- coding: utf-8 -*-
"""v2.9.1 界面回归：更新按钮显示 + 设置中心懒加载 + 告警卡按钮可点。

运行：QT_QPA_PLATFORM=offscreen python test_ui_fixes_v291.py
"""
import os
import sys

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, '..', 'doro_pet'))
sys.path.insert(0, ROOT)

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QPalette
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication, QDialog, QHBoxLayout, QPushButton, QScrollArea, QWidget

# 测试隔离：配置只写临时目录，绝不碰用户真实的 %APPDATA%\DoroPet
import os as _os, tempfile as _tf
_os.environ.setdefault('DOROPET_CONFIG_DIR', _tf.mkdtemp(prefix='doropet_cfgtest_'))
import setup_ui

app = QApplication.instance() or QApplication(sys.argv)
PASS, FAIL = [], []


def check(name, ok, detail=''):
    (PASS if ok else FAIL).append(name)
    print(('  OK  ' if ok else '  FAIL') + '  ' + name + (('  -> ' + str(detail)) if detail else ''))


# ---- 1. 滚动区 viewport 的样式作用域：按钮不能被冲成白底白字 ----
dlg = QDialog()
dlg.setStyleSheet(setup_ui.STYLE)
area = QScrollArea()
area.setWidgetResizable(True)
page = QWidget()
row = QHBoxLayout(page)
btn = QPushButton('🔍 检查更新')
row.addWidget(btn)
area.setWidget(page)
area.viewport().setStyleSheet('QWidget#qt_scrollarea_viewport { background:white; }')
lay = QHBoxLayout(dlg)
lay.addWidget(area)
dlg.show()
app.processEvents()
check('更新按钮背景仍是粉色', btn.palette().color(QPalette.Button).name() == '#e074a0',
      btn.palette().color(QPalette.Button).name())
check('更新按钮保留完整文字', btn.text() == '🔍 检查更新')

bad = QScrollArea()
bad.setWidgetResizable(True)
bad_page = QWidget()
bad_btn = QPushButton('🔍 检查更新')
QHBoxLayout(bad_page).addWidget(bad_btn)
bad.setWidget(bad_page)
bad.viewport().setStyleSheet('background:white;')
lay.addWidget(bad)
app.processEvents()
check('裸 background 规则确实会冲掉粉色（回归对照）',
      bad_btn.palette().color(QPalette.Button).name() == '#ffffff',
      bad_btn.palette().color(QPalette.Button).name())
dlg.close()

# ---- 2. 设置中心懒加载：打开快、按钮在、保存不丢未访问页的设置 ----
cfg = {
    'ui_scale': 1.0, 'proactive_enabled': False, 'sys_guard_enabled': False,
    'task_agent_enabled': False, 'site_learn_enabled': False,
}
d = setup_ui.SettingsDialog(cfg, None, None, 7)
d.show()
app.processEvents()
check('打开时只构建当前页', sorted(d._built_tabs) == [7], sorted(d._built_tabs))
b = d.b_upd_check
check('检查更新按钮可见且有文字', b.isVisible() and '检查更新' in b.text(), b.text())
check('检查更新按钮有粉色底色', b.palette().color(QPalette.Button).name() == '#e074a0',
      b.palette().color(QPalette.Button).name())
d.accept()
check('未访问页的设置保存时不被覆盖',
      not cfg['proactive_enabled'] and not cfg['sys_guard_enabled']
      and not cfg['task_agent_enabled'] and not cfg['site_learn_enabled'], cfg)

# ---- 3. 告警卡按钮：模态窗口会吞掉点击，非模态设置中心不会 ----
class FakePet:
    def __init__(self):
        self.alerting = False

    def place_alert(self):
        pass

    def set_alert(self, on):
        self.alerting = bool(on)

    def mark_false_positive(self, data):
        pass


import doro_pet  # noqa: E402
pet = FakePet()
alert = doro_pet.AlertCard(pet)
alert.show_alert({'kind': 'sys', 'title': 'CPU 占用高', 'subject': 'python.exe',
                  'score': 60, 'level': 'high', 'findings': [], 'advice': '稍后观察'})
app.processEvents()
check('告警卡「我知道了」存在', alert.b_close2.text() == '我知道了', alert.b_close2.text())

# 旧实现用 exec_() 模态窗口，Qt 会禁止同进程其他窗口收输入；改用 show()。
import re  # noqa: E402
src = open(os.path.join(ROOT, 'doro_pet.py'), encoding='utf-8').read()
m = re.search(r'def open_settings\(self, tab=0\):(.*?)(?=\n    def )', src, re.S)
body = m.group(1) if m else ''
check('设置中心改为非模态打开', 'dlg.show()' in body and 'dlg.exec_()' not in body)

# 非模态（当前实现）：点击生效
settings = setup_ui.SettingsDialog(dict(cfg), None, None, 7)
settings.show()
app.processEvents()
QTest.mouseClick(alert.b_close2, Qt.LeftButton)
app.processEvents()
check('非模态设置中心下告警按钮可点击', not alert.isVisible() and not pet.alerting)

print('\n=== v2.9.1 界面回归 %d PASS / %d FAIL ===' % (len(PASS), len(FAIL)))
if FAIL:
    print('失败项：' + '；'.join(FAIL))
sys.exit(1 if FAIL else 0)
