# -*- coding: utf-8 -*-
"""一键演示（真靶场版）离屏 Qt 冒烟：不启动事件循环、不模拟鼠标键盘。

这一版用**真** DemoSite + 真 DemoSession，只把「打开浏览器」和「POST 告警」
两处外部动作换成记录桩：既验证靶场真的起来了、页面真的抓了、分数真的算了，
又不会在测试机上弹浏览器或把告警推给用户正在跑的桌宠。
"""
import copy
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
SRC = os.path.join(ROOT, 'work', 'doro_pet')
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
sys.path.insert(0, SRC)

from PyQt5.QtWidgets import QApplication, QAction, QWidget  # noqa: E402
from PyQt5.QtCore import QPoint, QEvent, Qt                 # noqa: E402
from PyQt5.QtGui import QMouseEvent                         # noqa: E402

app = QApplication(sys.argv)

# 测试隔离：配置只写临时目录，绝不碰用户真实的 %APPDATA%\DoroPet
import os as _os, tempfile as _tf
_os.environ.setdefault('DOROPET_CONFIG_DIR', _tf.mkdtemp(prefix='doropet_cfgtest_'))
import config_manager as cm          # noqa: E402
import doro_pet as dp                 # noqa: E402
import demo_mode as dm                # noqa: E402

cm.save_config = lambda cfg, **k: None    # 绝不写用户真实配置

# --- 外部动作打桩：不开浏览器、不把告警推给用户真实桌宠 ---
opened = []
dp.QDesktopServices.openUrl = lambda url: (opened.append(url.toString()), True)[1]
pushed = []
_orig_push = dm.DemoSession.push_alert
dm.DemoSession.push_alert = lambda self, i, port=18777, timeout=4: (
    pushed.append(i) or '')

PASS, FAIL = [], []


def check(name, cond, extra=''):
    (PASS if cond else FAIL).append(name)
    print(('  PASS ' if cond else '  FAIL ') + name +
          (('  -> ' + str(extra)) if extra else ''))


class TrayStub:
    def __init__(self):
        self.messages = []

    def showMessage(self, *a, **k):
        self.messages.append(a)


class TimerStub:
    def __init__(self):
        self.running = False
        self.ms = 0

    def isActive(self):
        return self.running

    def start(self, ms=0):
        self.running = True
        self.ms = ms

    def stop(self):
        self.running = False


class GuardActionStub:
    def __init__(self):
        self.checked = True

    def blockSignals(self, on):
        return False

    def isChecked(self):
        return self.checked

    def setChecked(self, on):
        self.checked = bool(on)


class CardStub(QWidget):
    def __init__(self):
        super().__init__()
        self.data = None
        self.shown_with = []

    def show_alert(self, data):
        self.data = data
        self.shown_with.append(data)
        self.show()
        self.raise_()


class FakePet(QWidget):
    def __init__(self):
        super().__init__()
        self.resize(220, 220)
        self.move(200, 200)
        self.tray = TrayStub()
        self.guard_timer = TimerStub()
        self.a_guard = GuardActionStub()
        self.a_demo = QAction(dm.DEMO_MENU_LABEL, self)
        self.alert_card = CardStub()
        self.mini_hint = CardStub()
        self.site_card = CardStub()
        self.task_card = CardStub()
        self.bubble = CardStub()
        self.bubble.lines = []
        self.bubble.append_status = lambda t: self.bubble.lines.append(t)
        self.demo_card = dp.DemoCard(self)
        self.demo_timer = TimerStub()
        self.demo = None
        self.demo_site = None
        self.demo_prev = None
        self.demo_steps = []
        self.demo_step_idx = 0
        self.mode = 'normal'
        self.last_active = 0
        self.last_alert = None
        self.dragging = False
        self._group_drag = None
        self.base_y = self.y()
        self.drag_off_y = 0
        for name in ('start_demo', 'stop_demo', 'demo_show', 'demo_open',
                     'demo_next', 'demo_previous', 'toggle_demo',
                     '_drag_group', 'begin_group_drag', 'update_group_drag',
                     'end_group_drag', 'remember_group_pos'):
            setattr(self, name, getattr(dp.Pet, name).__get__(self, dp.Pet))

    def place_bubble(self):
        pass

    def place_alert(self):
        pass

    def set_alert(self, on):
        self.last_alert = on

    def _sync_guard_timer(self):
        self.guard_timer.running = True

    def _log_err(self, tag, e):
        pass

    def _log_demo(self, tag, detail=''):
        pass

    def exit_peek(self):
        self.mode = 'normal'


print('=== 一键演示（真靶场）离屏冒烟 ===')
before_cfg = copy.deepcopy(dp.CFG)
pet = FakePet()

# ---------------------------------------------------------------- 1. 入口
check('托盘入口文案存在', pet.a_demo.text() == dm.DEMO_MENU_LABEL)
check('演示卡有 打开/上一幕/下一幕/结束，且没有决策按钮',
      hasattr(pet.demo_card, 'b_open') and hasattr(pet.demo_card, 'b_prev')
      and hasattr(pet.demo_card, 'b_next') and hasattr(pet.demo_card, 'b_stop')
      and not hasattr(pet.demo_card, '_decide'))
pet.demo_card.apply_scale(); pet.demo_card.set_font(20)
check('缩放 / 字号设置不抛异常', True)

# ---------------------------------------------------------------- 2. 开始演示
pet.guard_timer.start(5000)
pet.mini_hint.show()
pet.toggle_demo()
check('toggle_demo 开始演示', pet.demo is not None)
check('演示卡可见', pet.demo_card.isVisible())
check('第 1 幕已渲染', '第 1/6 幕' in pet.demo_card.head.text(),
      pet.demo_card.head.text())
check('托盘入口变成结束', pet.a_demo.text() == dm.DEMO_STOP_LABEL)
check('真实轮询已暂停', not pet.guard_timer.isActive())
check('真实弹窗已收起', not pet.mini_hint.isVisible())
check('不再自动跳幕', not pet.demo_timer.isActive())
check('第一幕禁止点上一幕', not pet.demo_card.b_prev.isEnabled())

site = pet.demo_site
check('真靶场已启动并监听 127.0.0.1', site is not None and site.port > 0,
      site.port if site else None)
check('浏览器被打开到靶场首页', any('127.0.0.1' in u for u in opened), opened)
check('第 1 幕是正常页且 0 分', pet.demo_steps[0]['score'] == 0,
      pet.demo_steps[0]['score'])
check('第 1 幕不推告警', pushed == [])
check('开场提示已发到托盘', any('一键演示开始' in str(m) for m in pet.tray.messages))

# ---------------------------------------------------------------- 3. 逐幕推进
seen = [pet.demo_card.head.text()]
for expected in range(2, 7):
    pet.demo_card.b_next.click()
    seen.append(pet.demo_card.head.text())
check('六幕全部渲染', len(seen) == 6 and all('第 %d/6 幕' % (i + 1) in seen[i]
                                              for i in range(6)), seen)
check('高风险幕（2/3/4）各推了一次真实告警', pushed == [1, 2, 3], pushed)
check('XSS 幕真实得分 75', pet.demo_steps[1]['score'] == 75, pet.demo_steps[1]['score'])
check('SQLi 幕真实得分 95', pet.demo_steps[2]['score'] == 95, pet.demo_steps[2]['score'])
check('最后一幕按钮变完成', pet.demo_card.b_next.text().endswith('完成'))

pet.demo_card.b_prev.click()
check('上一幕按钮生效', '第 5/6 幕' in pet.demo_card.head.text(),
      pet.demo_card.head.text())
check('回看不重复开页面/弹告警', len(pushed) == 3 and len(opened) <= 7,
      (len(pushed), len(opened)))

pet.demo_card.b_open.click()
check('「打开这一幕」能重开当前页面', len(opened) == 8, len(opened))

pet.demo_next()                       # 第 5 幕 -> 收尾幕
check('第 6 幕是收尾', '第 6/6 幕' in pet.demo_card.head.text(),
      pet.demo_card.head.text())
pet.demo_next()                       # 收尾幕再推进 -> 自动结束
check('演示自动结束', pet.demo is None)
check('演示卡已隐藏', not pet.demo_card.isVisible())
check('本地靶场已停止并释放端口', pet.demo_site is None and site.port == 0, site.port)
check('轮询已恢复', pet.guard_timer.isActive())
check('托盘文案还原', pet.a_demo.text() == dm.DEMO_MENU_LABEL)
check('迷你提示窗已恢复', pet.mini_hint.isVisible())

# ---------------------------------------------------------------- 4. 中途结束 + 告警卡恢复
alarm = {'kind': 'sys', 'rule': 'suspect_proc', 'title': '演示前就开着的告警',
         'subject': 'real.exe', 'score': 80, 'level': 'high', 'findings': [],
         'time': '2026-01-01', 'advice': ''}
pet.alert_card.show_alert(alarm)
pet.guard_timer.stop()
pet.start_demo()
check('第二次演示可启动', pet.demo is not None)
check('真实告警卡已收起', not pet.alert_card.isVisible())
check('真实告警卡数据仍在', pet.alert_card.data == alarm)
pet.stop_demo()
check('中途结束后演示会话清空', pet.demo is None)
check('真实告警卡按原数据恢复', pet.alert_card.isVisible()
      and pet.alert_card.shown_with[-1] == alarm)
check('原本关闭的轮询不会被误打开', not pet.guard_timer.isActive())

# ---------------------------------------------------------------- 5. 演示不会自己退出
pet.start_demo()
_n = len(pet.demo_steps)
pet.demo_next = lambda: (_ for _ in ()).throw(RuntimeError('boom'))
pet.demo_card.next_step()             # 推进异常只提示，不能把演示弄没
check('推进异常不结束演示', pet.demo is not None)
check('异常在卡片上给出提示', '没能推进' in pet.demo_card.effect.text(),
      pet.demo_card.effect.text())
pet.demo_next = dp.Pet.demo_next.__get__(pet, dp.Pet)

pet.demo_card.close()                 # 系统/焦点变化把窗口关掉
check('窗口被关掉也不结束演示', pet.demo is not None)
check('只是隐藏，会话还在', not pet.demo_card.isVisible())
pet.demo_card.show()

pet.demo_show(999)                    # 越界下标
check('越界下标不会结束演示，夹到最后一幕',
      pet.demo is not None and pet.demo_step_idx == _n - 1, pet.demo_step_idx)
pet.demo_previous()
check('还能回看上一幕', pet.demo_step_idx == _n - 2, pet.demo_step_idx)
pet.stop_demo()
check('显式结束后才真正收尾', pet.demo is None)

# ---------------------------------------------------------------- 6. 演示卡可拖动
pet.start_demo()
card = pet.demo_card
card.show()
start = card.pos()
gp = card.head.mapToGlobal(QPoint(40, 12))


def _mev(kind, gpos):
    return QMouseEvent(kind, card.head.mapFromGlobal(gpos), gpos,
                       Qt.LeftButton, Qt.LeftButton, Qt.NoModifier)


QApplication.sendEvent(card.head, _mev(QEvent.MouseButtonPress, gp))
QApplication.sendEvent(card.head, _mev(QEvent.MouseMove, gp + QPoint(60, 40)))
QApplication.sendEvent(card.head, _mev(QEvent.MouseButtonRelease, gp + QPoint(60, 40)))
moved = start + QPoint(60, 40)
check('按住标题能拖动卡片', card.pos() == moved, (start, card.pos()))
check('拖动后标记为用户定位', card.user_moved is True)
check('拖动位置已记住', dp.CFG.get('demo_pos') == [card.x(), card.y()],
      dp.CFG.get('demo_pos'))

card.show_step(pet.demo_steps[1])
check('翻幕后不再把卡片拉回桌宠旁边', card.pos() == moved, card.pos())
pet.stop_demo()
for _k in ('demo_pos', 'chat_pos', 'pet_pos'):
    # 这些键在 DEFAULT_CFG 里本来就有（值为 None），要还原成原值而不是直接删掉
    if _k in before_cfg:
        dp.CFG[_k] = before_cfg[_k]
    else:
        dp.CFG.pop(_k, None)

# ---------------------------------------------------------------- 7. 配置零变化
check('真实配置前后逐字段一致', dp.CFG == before_cfg)
check('演示未新增任何站点记忆',
      set(dp.CFG.get('site_memory', {})) == set(before_cfg.get('site_memory', {})))
check('静音开关未被演示改动', dp.CFG.get('mute_all') == before_cfg.get('mute_all'))

dm.DemoSession.push_alert = _orig_push
print('\n=== 汇总 %d PASS / %d FAIL ===' % (len(PASS), len(FAIL)))
for f in FAIL:
    print('  FAILED:', f)
sys.exit(1 if FAIL else 0)
