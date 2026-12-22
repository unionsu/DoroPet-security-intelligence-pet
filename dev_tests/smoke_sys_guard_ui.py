# -*- coding: utf-8 -*-
"""主机安全监控（v2.5）离屏 Qt 冒烟测试：不启动事件循环、不模拟鼠标键盘。

重点验证：
  1. 设置中心第 10 个页签「🛡 主机监控」可构造，且 accept() 把开关/阈值/白名单一路写回 cfg；
  2. Guard.reload() 让新阈值即时生效；
  3. 告警卡对 kind='sys' 走主机文案（对象 + 建议），不再显示「页面」；
  4. 托盘开关 / 体检 / 演示告警链路不抛异常；
  5. 无 psutil 时优雅降级（用 monkeypatch 模拟）。
"""
import os
import sys
import time

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
SRC = os.path.join(ROOT, 'work', 'doro_pet')
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
sys.path.insert(0, SRC)

from PyQt5.QtWidgets import QApplication, QWidget  # noqa: E402

app = QApplication(sys.argv)

# 测试隔离：配置只写临时目录，绝不碰用户真实的 %APPDATA%\DoroPet
import os as _os, tempfile as _tf
_os.environ.setdefault('DOROPET_CONFIG_DIR', _tf.mkdtemp(prefix='doropet_cfgtest_'))
import config_manager as cm       # noqa: E402
import doro_pet as dp             # noqa: E402
import setup_ui                   # noqa: E402
import sys_guard                  # noqa: E402

cm.save_config = lambda cfg: None     # 不写用户真实配置

PASS, FAIL = [], []


def check(name, cond, extra=''):
    (PASS if cond else FAIL).append(name)
    print(('  OK  ' if cond else '  FAIL ') + name + (('  -> ' + str(extra)) if extra else ''))


class TrayStub:
    def showMessage(self, *a, **k):
        pass


class FakePet(QWidget):
    def __init__(self):
        super().__init__()
        self.tray = TrayStub()
        self.resize(220, 220)
        self.move(200, 200)

    def place_alert(self):
        pass

    def set_alert(self, on):
        pass


print('=== 主机安全监控 离屏 Qt 冒烟测试 ===')

# ---------------------------------------------------------------- 1. 纯逻辑可用
check('psutil 可用（真实环境）', sys_guard.available())
g = sys_guard.Guard(dp.CFG)
s = g.status()
check('Guard.status() 真实采集成功', s.get('ok') is True, s.get('error', ''))
if s.get('ok'):
    check('体检含 CPU / 进程数 / Top 进程 / 流量',
          all(k in s for k in ('cpu', 'proc_count', 'top', 'sent_mb', 'recv_mb', 'cpu_limit')))
    check('CPU 数值合理 0~100', 0 <= s['cpu'] <= 100, s['cpu'])

demo = g.demo_alert()
check('demo_alert 结构完整（kind=sys）',
      demo.get('kind') == 'sys' and all(
          k in demo for k in ('title', 'subject', 'score', 'level', 'findings', 'advice', 'time')),
      demo.get('title'))
check('format_brief 生成托盘文案',
      isinstance(sys_guard.format_brief(demo), str) and len(sys_guard.format_brief(demo)) > 10)
sys_guard.RECENT_ALERTS.clear()
sys_guard.note_alert(demo)
check('note_alert 写入 RECENT_ALERTS', len(sys_guard.RECENT_ALERTS) == 1)

# ---------------------------------------------------------------- 2. 告警卡兼容
pet = FakePet()
card = dp.AlertCard(pet)
card.show_alert(demo)
check('主机告警：标题改为主机安全监控', '主机安全监控' in card.head.text(), card.head.text())
check('主机告警：显示「对象」而非「页面」',
      card.url.text().startswith('对象：') and '页面：' not in card.url.text(), card.url.text())
check('主机告警：详情含建议与本机采集说明',
      '建议' in card.detail.toHtml() and '数据不出这台电脑' in card.detail.toHtml())
check('主机告警：关闭按钮文案为「我知道了」', card.b_close2.text() == '我知道了')
# 切回网页告警，验证不串味
card.show_alert({'url': 'http://x/?q=1', 'score': 88, 'level': 'high',
                 'findings': [{'detail': 'x', 'weight': 20}]})
check('网页告警：恢复「页面」与阻断文案',
      card.url.text().startswith('页面：') and card.b_close2.text() == '我知道了，别访问了')
card.close()

# ---------------------------------------------------------------- 3. 设置中心
dlg = setup_ui.SettingsDialog(dp.CFG, tab=9)
check('设置中心共 11 个页签', dlg.tabs.count() == 11, dlg.tabs.count())
check('托盘 tab=9 正确定位到主机监控页', dlg.tabs.currentIndex() == 9)
check('监控控件齐全（开关/阈值/白名单/日志）',
      all(hasattr(dlg, k) for k in (
          'c_guard_enabled', 'c_guard_cpu', 'c_guard_proc', 'c_guard_net',
          'sp_guard_cpu', 'sp_guard_hold', 'sp_guard_proc_cpu', 'sp_guard_net',
          'sp_guard_interval', 'sp_guard_cooldown',
          'c_guard_voice', 'c_guard_tray', 'c_guard_new',
          'guard_allow_list', 'guard_log')))
check('页签初始读到了配置值',
      dlg.sp_guard_cpu.value() == int(dp.CFG.get('sys_cpu_pct', 90)))

# ---- accept() 回写：这是本轮补的关键闭环 ----
dlg.c_guard_enabled.setChecked(False)
dlg.c_guard_cpu.setChecked(False)
dlg.c_guard_new.setChecked(True)
dlg.sp_guard_cpu.setValue(77)
dlg.sp_guard_net.setValue(9999)
dlg.sp_guard_interval.setValue(9)
dlg.c_guard_voice.setChecked(False)
dlg.sp_guard_cooldown.setValue(321)
dlg.ed_guard_allow.setText('IDEA64.EXE')
dlg._guard_add_allow()
cfg_before = dict(dp.CFG)
dlg.accept()
check('accept() 回写 sys_guard_enabled', dp.CFG.get('sys_guard_enabled') is False)
check('accept() 回写 sys_watch_cpu', dp.CFG.get('sys_watch_cpu') is False)
check('accept() 回写 sys_alert_new_proc', dp.CFG.get('sys_alert_new_proc') is True)
check('accept() 回写 sys_cpu_pct', dp.CFG.get('sys_cpu_pct') == 77)
check('accept() 回写 sys_net_kbps', dp.CFG.get('sys_net_kbps') == 9999)
check('accept() 回写 sys_interval_sec', dp.CFG.get('sys_interval_sec') == 9)
check('accept() 回写 sys_notify_voice', dp.CFG.get('sys_notify_voice') is False)
check('accept() 回写 sys_cooldown_sec', dp.CFG.get('sys_cooldown_sec') == 321)
check('accept() 回写白名单（转小写）', dp.CFG.get('sys_allowlist') == ['idea64.exe'],
      dp.CFG.get('sys_allowlist'))
check('accept() 未污染其它配置', dp.CFG.get('pet_scale', None) == cfg_before.get('pet_scale'))
dlg.close()

# ---- Guard.reload 让阈值即时生效 ----
g2 = sys_guard.Guard(dp.CFG)
check('reload 前 rules 读旧阈值', g2.rules['cpu_pct'] == 77)  # 构造时已用改后的 cfg
dp.CFG['sys_cpu_pct'] = 42
g2.reload(dp.CFG)
check('reload 后新阈值即时生效', g2.rules['cpu_pct'] == 42, g2.rules['cpu_pct'])
dp.CFG['sys_cpu_pct'] = 90

# ---- 白名单判定 ----
dp.CFG['sys_allowlist'] = ['idea64.exe']
check('白名单命中不参与判定', sys_guard._is_allowlisted('IDEA64.EXE', ['idea64.exe']))
check('白名单未命中正常判定', not sys_guard._is_allowlisted('evil.exe', ['idea64.exe']))
dp.CFG['sys_allowlist'] = []

# ---------------------------------------------------------------- 4. 无 psutil 降级
_orig = sys_guard.available
sys_guard.available = lambda: False
try:
    check('无 psutil 时 available()=False', sys_guard.available() is False)
    dlg2 = setup_ui.SettingsDialog(dp.CFG, tab=9)
    check('无 psutil 时设置页仍可构造', dlg2.tabs.count() == 11)
    dlg2.close()
finally:
    sys_guard.available = _orig

app.quit()
print('\nPASS %d / FAIL %d' % (len(PASS), len(FAIL)))
if FAIL:
    for f in FAIL:
        print('  FAILED:', f)
    sys.exit(1)
print('主机安全监控离屏冒烟测试全部通过')
