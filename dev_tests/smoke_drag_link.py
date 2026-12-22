# -*- coding: utf-8 -*-
"""离屏 Qt 冒烟：对话改尺寸真的生效 + 聊天框/演示卡/桌宠三者联动拖动 + 聊天框吸附。

不发真实鼠标键盘、不开事件循环、不碰用户真实配置（DOROPET_CONFIG_DIR 隔离）。
v2.9.7 起聊天框默认吸附在桌宠身上：拖它 = 拖整组，桌宠走它跟着；
点 📌 脱离后才是独立窗口。
"""
import os
import sys
import tempfile

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
SRC = os.path.join(ROOT, 'work', 'doro_pet')
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
os.environ.setdefault('DOROPET_CONFIG_DIR', tempfile.mkdtemp(prefix='doropet_dragtest_'))
sys.path.insert(0, SRC)

from PyQt5.QtWidgets import QApplication, QWidget          # noqa: E402
from PyQt5.QtCore import QPoint, QEvent, Qt                # noqa: E402
from PyQt5.QtGui import QMouseEvent                        # noqa: E402

app = QApplication(sys.argv)

import config_manager as cm       # noqa: E402
import doro_pet as dp             # noqa: E402

PASS, FAIL = [], []


def check(name, cond, extra=''):
    (PASS if cond else FAIL).append(name)
    print(('  PASS ' if cond else '  FAIL ') + name +
          (('  -> ' + str(extra)) if extra else ''))


class SpeakerStub:
    enabled = False

    def speak(self, *a, **k):
        pass


class MuteStub:
    def blockSignals(self, on):
        return False

    def setChecked(self, on):
        pass


class LinkPet(QWidget):
    """只挂联动所需的真实方法，其余外部依赖全部打桩。"""

    def __init__(self):
        super().__init__()
        self.resize(120, 120)
        self.move(200, 200)
        self.base_y = self.y()
        self.drag_off_y = 0
        self.dragging = False
        self._group_drag = None
        self.last_active = 0
        self.mode = 'normal'
        self.l2d = None
        self.last_sys_alert = None
        self.speaker = SpeakerStub()
        self.a_mute = MuteStub()
        self.bubble = dp.ChatBubble(self)
        self.demo_card = dp.DemoCard(self)
        for name in ('_drag_group', 'begin_group_drag', 'update_group_drag',
                     'end_group_drag', 'remember_group_pos', 'place_bubble',
                     'model_rect', 'mousePressEvent', 'mouseReleaseEvent',
                     'mouseMoveEvent'):
            setattr(self, name, getattr(dp.Pet, name).__get__(self, dp.Pet))

    def apply_settings(self):
        # 真实 Pet.apply_settings 里对聊天框做的那一步
        self.bubble.apply_scale()

    def _log_err(self, tag, e):
        pass

    def _maybe_snap_edge(self):
        pass


def mouse(kind, x, y):
    """6 参重载：第三个位置是 screenPos，globalPos() 才会返回真实全局坐标。"""
    p = QPoint(x, y)
    if kind == 'press':
        return QMouseEvent(QEvent.MouseButtonPress, p, p,
                           Qt.LeftButton, Qt.LeftButton, Qt.NoModifier)
    if kind == 'move':
        return QMouseEvent(QEvent.MouseMove, p, p,
                           Qt.NoButton, Qt.LeftButton, Qt.NoModifier)
    return QMouseEvent(QEvent.MouseButtonRelease, p, p,
                       Qt.LeftButton, Qt.NoButton, Qt.NoModifier)


def drag(widget, dx, dy, base=100):
    """把一组鼠标事件发给装了 eventFilter 的控件。"""
    QApplication.sendEvent(widget, mouse('press', base, base))
    QApplication.sendEvent(widget, mouse('move', base + dx // 2, base + dy // 2))
    QApplication.sendEvent(widget, mouse('move', base + dx, base + dy))
    QApplication.sendEvent(widget, mouse('release', base + dx, base + dy))


print('=== 对话改设置：聊天框尺寸真的变 ===')
pet = LinkPet()
pet.show(); pet.bubble.show(); pet.demo_card.show()
pet.move(200, 200); pet.bubble.move(300, 100); pet.demo_card.move(600, 200)

before = (pet.bubble.frame.width(), pet.bubble.frame.height())
pet.bubble.input.setText('可以把聊天框改小一点吗')
pet.bubble.send()
after = (pet.bubble.frame.width(), pet.bubble.frame.height())
check('输入框发出的是本地设置指令（不送大模型）',
      len(pet.bubble.history) == 0, pet.bubble.history)
check('聊天框实测变窄变矮', after[0] < before[0] and after[1] < before[1],
      '%s -> %s' % (before, after))
check('bubble_scale 真的落到配置里',
      abs(float(dp.CFG.get('bubble_scale', 1.0)) - 0.9) < 1e-6,
      dp.CFG.get('bubble_scale'))
check('本地执行痕迹出现在聊天记录里',
      '本地设置指令' in pet.bubble.view.toPlainText())
check('缩小后窗口宽度真的跟着变（快捷按钮换行而不是撑宽）',
      pet.bubble.width() <= after[0] + 2, (pet.bubble.width(), after[0]))

# 省略主语但没上下文：护栏必须拦下，绝不让大模型编「已帮你改好」
pet.bubble._last_setting_key = None
pet.bubble.input.setText('缩到最小')
n_hist = len(pet.bubble.history)
pet.bubble.send()
check('未解析的设置指令不送大模型', len(pet.bubble.history) == n_hist,
      pet.bubble.history)
check('本地提示给出可照抄的说法',
      '这句我拿不准' in pet.bubble.view.toPlainText()
      and '聊天框' in pet.bubble.view.toPlainText())

print('')
print('=== 吸附：聊天框贴着桌宠，尾巴指向它 ===')
# 离屏屏幕只有 800x600：把弹窗缩到 70%，位置才放得下
dp.CFG['bubble_scale'] = 0.7
pet.bubble.apply_scale()
pet.bubble.attached = True
pet.bubble.user_moved = False
pet.bubble.offset = None
pet.move(340, 380)
pet.place_bubble()
r = pet.model_rect()
check('默认吸在桌宠正上方', pet.bubble.y() + pet.bubble.height() <= r.top() + 4,
      (pet.bubble.y(), pet.bubble.height(), r.top()))
check('水平居中对齐桌宠',
      abs(pet.bubble.x() + pet.bubble.width() // 2 - r.center().x()) <= 2,
      (pet.bubble.x(), pet.bubble.width(), r.center().x()))
check('尾巴朝下指向桌宠', pet.bubble.tail == 'down', pet.bubble.tail)
check('尾巴对准桌宠中心',
      abs(pet.bubble.tail_x - (r.center().x() - pet.bubble.x())) <= 2,
      pet.bubble.tail_x)
# 桌宠走到哪，聊天框跟到哪
pet.move(200, 380)
pet.place_bubble()
check('桌宠移动后聊天框跟着走',
      abs(pet.bubble.x() + pet.bubble.width() // 2 - pet.model_rect().center().x()) <= 2,
      (pet.bubble.x(), pet.model_rect().center().x()))
check('换到左边后尾巴仍然指向桌宠',
      abs(pet.bubble.tail_x - (pet.model_rect().center().x() - pet.bubble.x())) <= 2,
      pet.bubble.tail_x)

print('')
print('=== 联动拖动：拖任意一个，其余按同一位移一起走 ===')


def place_all():
    pet.move(200, 200)
    pet.bubble.move(300, 100)
    pet.demo_card.move(600, 200)
    pet.bubble.attached = True
    pet.bubble.user_moved = False
    pet.bubble.offset = None
    pet.demo_card.user_moved = False
    pet._group_drag = None
    return {w: (w.x(), w.y()) for w in (pet, pet.bubble, pet.demo_card)}


def all_moved(pos0, dx, dy):
    return all((w.x(), w.y()) == (pos0[w][0] + dx, pos0[w][1] + dy)
               for w in (pet, pet.bubble, pet.demo_card))


# 1) 拖聊天框标题栏
p0 = place_all()
drag(pet.bubble.title, 60, 40)
check('拖聊天框 → 桌宠/演示卡同位移 (60,40)', all_moved(p0, 60, 40),
      [(w.x(), w.y()) for w in (pet, pet.bubble, pet.demo_card)])
check('拖动后聊天框仍然吸附，并记住新的相对位置',
      pet.bubble.attached and pet.bubble.offset is not None
      and (pet.bubble.offset.x(), pet.bubble.offset.y())
      == (pet.bubble.x() - pet.x(), pet.bubble.y() - pet.y()),
      pet.bubble.offset)
check('演示卡标记为用户摆过', pet.demo_card.user_moved)

# 自动摆放保持「相对位置」跟着桌宠走，而不是拽回正上方
pet.move(50, 120)
pet.place_bubble()
scr = app.desktop().availableGeometry(pet)
off = pet.bubble.offset
check('place_bubble 保持相对偏移跟着桌宠',
      pet.bubble.x() == max(scr.left() + 8,
                            min(pet.x() + off.x(), scr.right() - pet.bubble.width() - 8))
      and pet.bubble.y() == max(scr.top() + 8,
                                min(pet.y() + off.y(),
                                    scr.bottom() - pet.bubble.height() - 8)),
      (pet.bubble.x(), pet.bubble.y(), off))

# 2) 拖演示卡
p0 = place_all()
drag(pet.demo_card.frame, 30, 25)
check('拖演示卡 → 桌宠/聊天框同位移 (30,25)', all_moved(p0, 30, 25),
      [(w.x(), w.y()) for w in (pet, pet.bubble, pet.demo_card)])

# 3) 拖桌宠本体（直接调用其鼠标事件）
p0 = place_all()
pet.mousePressEvent(mouse('press', 100, 100))
pet.mouseMoveEvent(mouse('move', 140, 160))
pet.mouseReleaseEvent(mouse('release', 140, 160))
check('拖桌宠 → 聊天框/演示卡同位移 (40,60)', all_moved(p0, 40, 60),
      [(w.x(), w.y()) for w in (pet, pet.bubble, pet.demo_card)])
check('桌宠浮动基准跟着更新', pet.base_y == pet.y() + pet.drag_off_y,
      (pet.base_y, pet.y(), pet.drag_off_y))

# 4) 单击不算拖动：不写盘、不改 user_moved
place_all()
pet.mousePressEvent(mouse('press', 100, 100))
pet.mouseReleaseEvent(mouse('release', 100, 100))
check('单纯点击不触发位置记忆', not pet.bubble.user_moved and not pet.demo_card.user_moved)

# 5) 位置记忆写进配置
place_all()
drag(pet.bubble.title, 12, 8)
check('pet_pos / chat_pos / demo_pos 都已记住',
      all(isinstance(dp.CFG.get(k), list) and len(dp.CFG[k]) == 2
          for k in ('pet_pos', 'chat_pos', 'demo_pos')),
      {k: dp.CFG.get(k) for k in ('pet_pos', 'chat_pos', 'demo_pos')})
check('吸附状态与偏移也记住了',
      dp.CFG.get('chat_attach') is True and isinstance(dp.CFG.get('chat_offset'), list),
      {k: dp.CFG.get(k) for k in ('chat_attach', 'chat_offset')})

print('')
print('=== 脱离：点 📌 之后聊天框是独立窗口 ===')
place_all()
pet.bubble.toggle_pin()
check('点图钉后脱离', not pet.bubble.attached and pet.bubble.user_moved)
keep = (pet.bubble.x(), pet.bubble.y())
pet.move(50, 50)
pet.place_bubble()
check('脱离后 place_bubble 不再动它', (pet.bubble.x(), pet.bubble.y()) == keep,
      (pet.bubble.x(), pet.bubble.y()))
# 脱离时拖聊天框：只有它自己动
pet.bubble.move(60, 60)
p0 = {w: (w.x(), w.y()) for w in (pet, pet.bubble, pet.demo_card)}
drag(pet.bubble.title, 25, 15)
check('脱离时拖聊天框只动它自己',
      (pet.bubble.x(), pet.bubble.y()) == (p0[pet.bubble][0] + 25, p0[pet.bubble][1] + 15)
      and (pet.x(), pet.y()) == p0[pet],
      [(w.x(), w.y()) for w in (pet, pet.bubble)])
# 再点一次吸回去
pet.bubble.toggle_pin()
check('再点图钉吸回桌宠', pet.bubble.attached and not pet.bubble.user_moved)

print('')
print('=== 汇总 %d PASS / %d FAIL ===' % (len(PASS), len(FAIL)))
if FAIL:
    print('FAIL:', FAIL)
    sys.exit(1)
print('全部通过')

