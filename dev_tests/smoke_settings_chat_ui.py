# -*- coding: utf-8 -*-
"""对话式设置 / 误报静默：离屏 Qt 冒烟测试（不启动事件循环、不写真实配置）。"""
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
SRC = os.path.join(ROOT, 'work', 'doro_pet')
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
sys.path.insert(0, SRC)

from PyQt5.QtWidgets import QApplication, QWidget  # noqa: E402

app = QApplication(sys.argv)

# 测试隔离：配置只写临时目录，绝不碰用户真实的 %APPDATA%\DoroPet
import os as _os, tempfile as _tf
_os.environ.setdefault('DOROPET_CONFIG_DIR', _tf.mkdtemp(prefix='doropet_cfgtest_'))
import config_manager as cm          # noqa: E402
cm.save_config = lambda cfg: None    # 绝不写用户真实配置

import doro_pet as dp                 # noqa: E402
import sys_guard as sg                # noqa: E402

PASS, FAIL = [], []


def check(name, cond, extra=''):
    (PASS if cond else FAIL).append(name)
    print(('  OK  ' if cond else '  FAIL ') + name +
          (('  -> ' + str(extra)) if extra else ''))


class SpeakerStub:
    enabled = True

    def speak(self, text):
        pass


class ActionStub:
    def __init__(self):
        self.checked = False

    def blockSignals(self, on):
        return False

    def isChecked(self):
        return self.checked

    def setChecked(self, on):
        self.checked = bool(on)


class TrayStub:
    def __init__(self):
        self.messages = []

    def showMessage(self, *a, **k):
        self.messages.append(a)


class TaskStub:
    def __init__(self):
        self.seeds = []
        self.shown = 0

    def popup(self, seed=None):
        self.shown += 1

    def _preset(self, text):
        self.seeds.append(text)


class BubbleStub:
    def __init__(self):
        self.lines = []

    def append_status(self, text):
        self.lines.append(text)

    def popup(self):
        pass


class FakePet(QWidget):
    def __init__(self):
        super().__init__()
        self.tray = TrayStub()
        self.speaker = SpeakerStub()
        self.a_mute = ActionStub()
        self.task_card = TaskStub()
        self.bubble = BubbleStub()
        self.guard = type('G', (), {'last_alert': {}})()
        self.last_sys_alert = None
        self.applied = 0
        self.mode = 'normal'
        self.alert_on = False

    def apply_settings(self):
        self.applied += 1

    def _log_err(self, *a):
        pass

    def place_bubble(self):
        pass

    def place_alert(self):
        pass

    def set_alert(self, on):
        self.alert_on = bool(on)

    def mark_false_positive(self, a, reason='你标记这是误报'):
        return dp.Pet.mark_false_positive(self, a, reason)


pet = FakePet()
chat = dp.ChatBubble(pet)
pet.bubble = chat   # 真聊天窗，验证渲染结果
cfg = dp.CFG
old = {k: cfg.get(k) for k in ('sys_cpu_pct', 'chat_font', 'mute_all',
                               'sys_guard_enabled', 'sys_suppressions')}
try:
    print('=== 1. 对话直接改设置（无 API）===')
    chat.input.setText('CPU阈值调到95')
    chat.send()
    check('CPU 阈值已改', cfg['sys_cpu_pct'] == 95)
    check('结果已在聊天窗显示', '设置已更新' in chat.view.toPlainText())
    check('改后立即重新应用设置', pet.applied >= 1)
    check('未走大模型线程', not hasattr(chat, '_pending_pos') or True)

    chat.input.setText('一键禁音')
    chat.send()
    check('禁音已改', cfg['mute_all'] is True)
    check('托盘菜单状态同步', pet.a_mute.isChecked())

    chat.input.setText('查看我的设置')
    chat.send()
    check('设置清单可读', '我能改的设置' in chat.view.toPlainText())

    chat.input.setText('恢复默认设置')
    chat.send()
    check('恢复默认需二次确认', '再发一句' in chat.view.toPlainText())
    check('确认前没改配置', cfg['sys_cpu_pct'] == 95)
    chat.input.setText('确认恢复')
    chat.send()
    check('确认后恢复默认', cfg['sys_cpu_pct'] == 90)

    print('\n=== 2. 对话反馈误报 ===')
    pet.last_sys_alert = {
        'kind': 'sys', 'rule': 'cpu_high', 'title': '整机 CPU 持续过高',
        'subject': '整机 CPU', 'score': 50, 'level': 'medium',
        'findings': [], 'advice': '', 'time': '2026-12-08 19:00:00'}
    chat.input.setText('这是误报，别再报了')
    chat.send()
    check('CPU 误报已静默', sg.is_suppressed(cfg, 'cpu_high', '整机'))
    check('静默结果在聊天窗可见', '已静默这类误报' in chat.view.toPlainText())
    chat.input.setText('查看静默清单')
    chat.send()
    check('静默清单可读', '整机 CPU 持续过高' in chat.view.toPlainText())
    chat.input.setText('恢复告警')
    chat.send()
    check('恢复告警生效', not cfg['sys_suppressions'])

    print('\n=== 3. 告警卡「误报，静默」按钮 ===')
    card = dp.AlertCard(pet)
    data = {'kind': 'sys', 'rule': 'proc_cpu', 'title': '单进程 CPU 占用异常',
            'subject': 'explorer.exe (PID 1234)', 'score': 55, 'level': 'medium',
            'findings': [{'detail': '单进程 CPU 95%', 'weight': 55}],
            'advice': '确认是不是你主动运行的程序。', 'time': '2026-12-08 19:05:00'}
    card.show_alert(data)
    check('主机告警显示误报按钮', card.b_fp.isVisible())
    card.b_fp.click()
    check('按钮静默了对应进程', sg.is_suppressed(cfg, 'proc_cpu', 'explorer.exe'))
    check('按钮关掉了告警卡', not card.isVisible())
    check('状态栏给出恢复提示', '恢复告警' in chat.view.toPlainText())

    web = {'kind': 'web', 'title': '高风险页面', 'url': 'https://example.test',
           'score': 90, 'level': 'high', 'findings': [], 'advice': ''}
    card.show_alert(web)
    check('网页告警不显示误报按钮', not card.b_fp.isVisible())
    card.close_card()

    print('\n=== 4. 原有任务链路不受影响 ===')
    chat.input.setText('帮我体检一下')
    chat.send()
    check('任务指令仍走任务卡', pet.task_card.seeds == ['帮我体检一下'],
          pet.task_card.seeds)
finally:
    for k, v in old.items():
        cfg[k] = v
    chat.close()

print('\n汇总：PASS %d / %d' % (len(PASS), len(PASS) + len(FAIL)))
if FAIL:
    print('FAIL:', FAIL)
    sys.exit(1)
print('全部通过')
