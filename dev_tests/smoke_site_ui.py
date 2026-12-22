# -*- coding: utf-8 -*-
"""站点学习的离屏 Qt 冒烟测试：不启动事件循环、不模拟鼠标键盘。

验证新窗口类能在真实 PyQt5 下构造、分析线程能把结果送回主线程、
小窗能弹出、设置中心第 9 个 tab 与站点记忆列表正常。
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

cm.save_config = lambda cfg: None     # 不写用户真实配置

PASS, FAIL = [], []


def check(name, cond, extra=''):
    (PASS if cond else FAIL).append(name)
    print(('  ✔ ' if cond else '  ✘ ') + name + (('  -> ' + str(extra)) if extra else ''))


class TrayStub:
    def showMessage(self, *a, **k):
        pass


class FakePet(QWidget):
    def __init__(self):
        super().__init__()
        self.tray = TrayStub()
        self.resize(220, 220)
        self.move(200, 200)


print('=== 离屏 Qt 冒烟测试 ===')
pet = FakePet()
size = dp.popup_size('site')
check('popup_size(site) 返回合理尺寸', len(size) == 2 and size[0] >= 320 and size[1] >= 260, size)

card = dp.SiteCard(pet)
hint = dp.MiniHint(pet)
check('SiteCard 构造成功', card.frame.width() == size[0])
check('MiniHint 构造成功', hint.frame.width() == 372)

# 强制走本地规则（不依赖任何 API），验证工作线程 -> 信号 -> UI 回填
dp.CFG['base_url'] = ''
dp.CFG['model'] = ''
dp.CFG['site_use_llm'] = False
card.analyze('https://example.com/?q=1')
t0 = time.time()
while card.result is None and time.time() - t0 < 8:
    app.processEvents()
    time.sleep(0.02)
r = card.result
check('分析线程把结果送回主线程', r is not None, None if not r else r['source'])
if r:
    check('无 API 时如实标注本地规则', r['source'] == 'local' and '本地规则' in card.badge.text(),
          card.badge.text())
    check('分析卡显示了理由与建议', '判断理由' in card.detail.toHtml())

hint.show_hint({'url': 'https://example.com/a', 'score': 85}, {'hits': 3})
check('小窗能弹出且带域名/分数', hint.isVisible() and '85' in hint.sub.text(),
      hint.sub.text().replace('\n', ' / '))

# 设置中心：站点学习为第 9 个 tab（索引 8）；v2.5 主机监控第 10 个，v2.6 任务与交互第 11 个
dlg = setup_ui.SettingsDialog(dp.CFG, tab=8)
check('设置中心共 11 个页签', dlg.tabs.count() == 11, dlg.tabs.count())
check('站点学习页可定位到 tab=8', dlg.tabs.currentIndex() == 8)
check('站点记忆列表存在', hasattr(dlg, 'site_list') and dlg.site_list.count() >= 1,
      dlg.site_list.count())
check('三个开关都读到了配置',
      all(hasattr(dlg, k) for k in ('c_site_enabled', 'c_site_soft', 'c_site_llm')))
dlg._refresh_sites()
check('刷新记忆列表不抛异常', True)
dlg.close()

app.quit()
print('\nPASS %d / FAIL %d' % (len(PASS), len(FAIL)))
if FAIL:
    for f in FAIL:
        print('  FAILED:', f)
    sys.exit(1)
print('离屏冒烟测试全部通过 ✔')
