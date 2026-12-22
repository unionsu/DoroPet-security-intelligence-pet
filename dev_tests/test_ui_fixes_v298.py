# -*- coding: utf-8 -*-
"""v2.9.8 用户反馈 5 项修复的回归测试（离屏，配置隔离，不碰真实 %APPDATA%）。

覆盖：
1. 不透明度滑块对像素形象生效（apply_appearance 统一应用 live2d_opacity）
2. 单实例保护改用 /ping 严格校验 doro-alive，非 Doro 占用不拦启动
3. 设置中心 / 初始化向导 / 卸载对话框三个窗口不再置顶（聊天框仍置顶）
4. 边缘拖动抽搐：吸附动画期间冻结 place_bubble，动画结束回调解冻
5. open_extensions_page 优先用浏览器绝对路径直接拉起
"""
import os
import sys
import tempfile

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
SRC = os.path.join(ROOT, 'work', 'doro_pet')
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
os.environ.setdefault('DOROPET_CONFIG_DIR', tempfile.mkdtemp(prefix='doropet_v298_'))
sys.path.insert(0, SRC)

PASS, FAIL = [], []


def check(name, cond, extra=''):
    (PASS if cond else FAIL).append(name)
    print(('  OK   ' if cond else '  FAIL ') + name +
          (('  -> ' + str(extra)) if extra else ''))


def read_src(fn):
    with open(os.path.join(SRC, fn), encoding='utf-8') as fp:
        return fp.read()


pet_src = read_src('doro_pet.py')
ui_src = read_src('setup_ui.py')

print('=== 1. 透明度对像素形象生效 ===')
# apply_appearance 里：像素分支(else)之后必须有统一的 setWindowOpacity(CFG['live2d_opacity'])
check('像素分支不再写死 setWindowOpacity(1.0)',
      'self.setWindowOpacity(1.0)\n        else:\n            self.apply_scale()' not in pet_src)
check('统一应用 live2d_opacity 的修复块存在',
      "self.setWindowOpacity(max(0.2, min(1.0, _op)))" in pet_src
      and "CFG.get('live2d_opacity', 1.0)" in pet_src)

print('=== 2. 单实例 /ping 严格校验 ===')
check('用 /ping + doro-alive 校验对端',
      "f'http://127.0.0.1:{_port}/ping'" in pet_src
      and "'doro-alive' in _resp.read()" in pet_src)
check('不再用单纯 connect_ex 判定占用',
      "_probe.connect_ex(('127.0.0.1', int(CFG['alert_port'])))" not in pet_src)
check('明确占用时也弹窗提示而非静默退出',
      pet_src.count("QMessageBox.information(\n                None, 'Doro 已在运行'") >= 1)

print('=== 3. 三个对话框取消置顶，聊天框仍置顶 ===')
# 三个对话框的 setWindowFlag 置顶已删除
check('设置中心不置顶',
      "self.setWindowTitle('Doro 设置中心')\n        # 不置顶" in ui_src)
check('初始化向导不置顶',
      "self.setButtonText(QWizard.HelpButton, '帮助')\n        # 不置顶" in ui_src)
check('卸载对话框不置顶',
      "self.setWindowTitle('卸载 Doro 智能安全桌宠')\n        self.setMinimumSize" in ui_src)
# 聊天框/告警卡/气泡类保留置顶
chat_top = sum(1 for line in pet_src.splitlines()
               if 'WindowStaysOnTopHint' in line)
check('聊天框等顶部窗口仍置顶（>=4 处）', chat_top >= 4, 'count=%d' % chat_top)

print('=== 4. 边缘拖动抽搐修复 ===')
check('place_bubble 冻结判断存在',
      'if self.dragging or getattr(self, \'_freeze_bubble\', False):' in pet_src)
check('吸附动画连接结束回调',
      'self.anim.finished.connect(self._on_snap_anim_finished)' in pet_src)
check('定义了解冻回调',
      'def _on_snap_anim_finished(self):' in pet_src)
check('exit_peek 手动解冻',
      'self._freeze_bubble = False   # stop() 不触发 finished' in pet_src)
check('end_group_drag 解冻',
      '拖动结束先解冻' in pet_src)

print('=== 5. 浏览器绝对路径拉起 ===')
check('open_extensions_page 先找绝对路径',
      'os.path.isfile(path)' in ui_src
      and 'subprocess.Popen([path, page])' in ui_src)

print('\n=== 汇总：PASS %d / FAIL %d ===' % (len(PASS), len(FAIL)))
if FAIL:
    for f in FAIL:
        print('  未通过:', f)
    sys.exit(1)
print('全部通过')
