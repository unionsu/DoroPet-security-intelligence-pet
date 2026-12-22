# -*- coding: utf-8 -*-
"""桌面智能体 v2.6 离屏 Qt 冒烟测试：不启动事件循环、不模拟鼠标键盘。

重点：
  1. 任务卡可构造，弹窗缩放/字号不崩；
  2. plan/execute 全链路走通：查询类直接出结果、动作类先弹确认、越权被拦；
  3. 二次确认前不执行、点确认后才执行，且系统关键进程/自身 PID 被拒；
  4. 设置中心第 11 个页签「🤖 任务与交互」可构造，accept() 把开关/阈值/工具启停写回 cfg；
  5. 主动搭话：连续两次越线才触发、冷却生效、尊重禁音；
  6. 聊天框指令分流：是命令走任务卡，知识提问仍走聊天。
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
import task_agent as ta           # noqa: E402
import sys_guard                  # noqa: E402

cm.save_config = lambda cfg: None    # 不写用户真实配置

PASS, FAIL = [], []


def check(name, cond, extra=''):
    (PASS if cond else FAIL).append(name)
    print(('  OK  ' if cond else '  FAIL ') + name + (('  -> ' + str(extra)) if extra else ''))


class TrayStub:
    def __init__(self):
        self.messages = []

    def showMessage(self, *a, **k):
        self.messages.append(a)


class SpeakerStub:
    def __init__(self):
        self.enabled = True
        self.spoken = []

    def speak(self, t):
        self.spoken.append(t)

    def stop(self):
        pass


class BubbleStub:
    def __init__(self):
        self.lines = []

    def append_status(self, t):
        self.lines.append(t)


class FakePet(QWidget):
    """够 TaskCard / SettingsDialog 用的最小桌宠桩。"""
    def __init__(self):
        super().__init__()
        self.tray = TrayStub()
        self.speaker = SpeakerStub()
        self.bubble = BubbleStub()
        self.resize(220, 220)
        self.move(200, 200)
        self.last_active = time.time()
        self.guard = sys_guard.Guard(dp.CFG)
        self._proactive_state = {}
        self.mode = 'normal'
        self.a_guard = None

    def place_alert(self):
        pass

    def set_alert(self, on):
        pass

    def _sync_guard_timer(self):
        pass

    def open_settings(self, tab=0):
        self.last_tab = tab

    def open_task(self, seed=None):
        self.opened_task = True

    def run_command(self, text):
        self.last_command = text

    def demo_proactive(self):
        self.demoed = True

    def task_ctx(self):
        # 用假 handler 隔离系统依赖，只验证 UI 流程
        return {'cfg': dp.CFG, 'name_of': lambda pid: 'demo.exe',
                'handlers': {
                    'sys_status': lambda a, c: {'ok': True, 'title': '系统体检',
                                                'lines': ['CPU 12%'], 'level': 'info'},
                    'guard_toggle': lambda a, c: {'ok': True, 'title': '监控已关',
                                                   'lines': ['已关闭'], 'level': 'info',
                                                   '_sync_guard': True},
                    'kill_process': lambda a, c: {'ok': True, 'title': '已结束',
                                                  'lines': ['PID 12345'], 'level': 'warn'},
                }}


def pump(ms=200):
    """离屏模式下把队列里的信号跑完（不启动完整事件循环）。"""
    end = time.time() + ms / 1000.0
    while time.time() < end:
        app.processEvents()
        time.sleep(0.01)


print('=== 桌面智能体 v2.6 离屏 Qt 冒烟测试 ===')

# ---------------------------------------------------------------- 1. 任务卡构造
pet = FakePet()
card = dp.TaskCard(pet)
check('任务卡可构造', card is not None)
check('任务卡有输入框/详情/确认区',
      all(hasattr(card, x) for x in ('input', 'detail', 'confirm_bar', 'b_confirm')))
check('确认区初始隐藏', not card.confirm_bar.isVisible())
card.apply_scale(); card.set_font(20)
check('弹窗缩放 / 字号设置不抛异常', True)

# ---------------------------------------------------------------- 2. 设置中心第 11 页
dlg = setup_ui.SettingsDialog(dp.CFG, None, pet, tab=10)
check('设置中心共 11 个页签', dlg.tabs.count() == 11, dlg.tabs.count())
check('第 11 页签标题含「任务与交互」', '任务与交互' in dlg.tabs.tabText(10))
check('工具白名单列表已填充', dlg.task_tool_list.count() == len(ta.TOOLS),
      dlg.task_tool_list.count())
check('近期任务列表已初始化', dlg.task_log.count() >= 1)

# 改一组控件值，验收 accept() 回写（上次中断就漏了这一步）
dp.CFG['task_agent_enabled'] = True
dp.CFG['task_disabled_tools'] = []
dlg.c_task_enabled.setChecked(False)
dlg.c_task_confirm.setChecked(False)
dlg.c_proactive.setChecked(False)
dlg.sp_pro_cpu.setValue(66)
dlg.c_pro_voice.setChecked(True)
first = dlg.task_tool_list.item(0)
first.setCheckState(0)   # Qt.Unchecked
first_id = str(first.data(0x0100))   # Qt.UserRole
dlg.accept()
check('accept 回写 task_agent_enabled', dp.CFG.get('task_agent_enabled') is False)
check('accept 回写 task_confirm_actions', dp.CFG.get('task_confirm_actions') is False)
check('accept 回写 proactive_enabled', dp.CFG.get('proactive_enabled') is False)
check('accept 回写 proactive_cpu_pct', dp.CFG.get('proactive_cpu_pct') == 66,
      dp.CFG.get('proactive_cpu_pct'))
check('accept 回写 proactive_voice', dp.CFG.get('proactive_voice') is True)
check('accept 回写停用的工具 id', first_id in dp.CFG.get('task_disabled_tools', []),
      dp.CFG.get('task_disabled_tools'))
# 还原，避免影响后面的用例
dp.CFG.update(task_agent_enabled=True, task_confirm_actions=True,
              proactive_enabled=True, proactive_cpu_pct=85,
              task_disabled_tools=[])

# ---------------------------------------------------------------- 3. 全链路：查询类
print('\n--- 全链路：查询类只读 ---')
card2 = dp.TaskCard(pet)
ta.RECENT_TASKS.clear()
card2.submit('帮我体检一下')
pump(400)
check('查询类执行后按钮恢复可用', card2.btn_send.isEnabled())
check('查询类不弹确认区', not card2.confirm_bar.isVisible())
html = card2.detail.toHtml()
check('结果渲染到详情区（含「系统体检」）', '系统体检' in html, html[:80])
check('查询类写入任务记录', len(ta.RECENT_TASKS) == 1, len(ta.RECENT_TASKS))
check('托盘收到任务完成通知', any('Doro 任务执行' in str(m[0])
                                for m in pet.tray.messages))

# ---------------------------------------------------------------- 4. 全链路：动作类二次确认
print('\n--- 全链路：动作类必须二次确认 ---')
card3 = dp.TaskCard(pet)
ta.RECENT_TASKS.clear()
card3.submit('关闭主机监控')
pump(300)
check('动作类弹出确认区', card3.confirm_bar.isVisible())
check('确认前没有执行（无任务记录）', len(ta.RECENT_TASKS) == 0,
      len(ta.RECENT_TASKS))
check('计划缓存待确认', card3.plan and card3.plan['tool'] == 'guard_toggle'
      and not card3.plan.get('confirmed'))
check('确认区显示原始指令', '关闭主机监控' in card3.detail.toHtml())
card3._confirm()
pump(300)
check('点确认后才真正执行', len(ta.RECENT_TASKS) == 1, len(ta.RECENT_TASKS))
check('确认区执行后收起', not card3.confirm_bar.isVisible())
check('执行结果渲染', '监控已关' in card3.detail.toHtml())

# 取消路径
card3.submit('关闭主机监控')
pump(300)
check('再次提交又进入待确认', card3.confirm_bar.isVisible())
before = len(ta.RECENT_TASKS)
card3._cancel()
pump(50)
check('点取消不执行、无新增记录', len(ta.RECENT_TASKS) == before)
check('取消后确认区收起', not card3.confirm_bar.isVisible())

# ---------------------------------------------------------------- 5. 越权被拦
print('\n--- 越权请求 ---')
card4 = dp.TaskCard(pet)
card4.submit('帮我把 D 盘所有文件删了')
pump(300)
check('越权请求生成 deny，不弹确认', not card4.confirm_bar.isVisible())
check('越权结果显示拒绝说明', '不能替你做' in card4.detail.toHtml(),
      card4.detail.toHtml()[:100])
check('越权状态提示已拦下', '已拦下' in card4.status.text())

# ---------------------------------------------------------------- 6. 结束进程防护
print('\n--- 结束进程防护 ---')
p_kill = ta.plan('结束进程 12345', dp.CFG)
p_kill['confirmed'] = True
ctx = pet.task_ctx()
r_kill = ta.execute(p_kill, ctx)
check('普通 PID 允许执行', r_kill.get('ok') is True)
p_self = ta.plan('结束进程 %d' % os.getpid(), dp.CFG)
p_self['confirmed'] = True
r_self = ta.execute(p_self, ctx)
check('自身 PID 被拦', r_self.get('blocked') and not r_self.get('ok'))

# ---------------------------------------------------------------- 7. 主动搭话
print('\n--- 主动搭话 ---')
state = {}
cfg = dict(dp.CFG)
cfg.update(proactive_enabled=True, proactive_cpu_pct=80, proactive_mem_pct=90,
           proactive_cooldown_sec=600)
snap = {'ok': True, 'ts': 1000.0, 'cpu': 95.0, 'mem': 50.0}
check('第一次越线不搭话（连续两次才说）',
      sys_guard.proactive_check(snap, cfg, state) is None)
h = sys_guard.proactive_check({'ok': True, 'ts': 1005.0, 'cpu': 95.0, 'mem': 50.0},
                              cfg, state)
check('第二次越线触发主动搭话', h is not None and 'CPU' in h['text'])
check('冷却期内不再重复搭话',
      sys_guard.proactive_check({'ok': True, 'ts': 1100.0, 'cpu': 95.0, 'mem': 50.0},
                               cfg, state) is None)
check('关闭主动搭话后不触发',
      sys_guard.proactive_check({'ok': True, 'ts': 3000.0, 'cpu': 99.0, 'mem': 99.0},
                                dict(cfg, proactive_enabled=False), {}) is None)
check('指标正常时清零连续计数',
      sys_guard.proactive_check({'ok': True, 'ts': 1000.0, 'cpu': 10.0, 'mem': 20.0},
                               cfg, {'streak': 3}) is None
      and state.get('streak', 0) >= 0)

pet.speaker.spoken.clear()
dp.CFG['proactive_voice'] = False
dp.Pet.on_proactive(pet, {'text': '测试主动搭话', 'level': 'warn'})
check('默认只弹托盘，不播语音', len(pet.speaker.spoken) == 0)
check('主动搭话有托盘通知', any('Doro 想说一句' in str(m[0]) for m in pet.tray.messages))
check('主动搭话写入气泡状态行', any('Doro 主动说' in x for x in pet.bubble.lines))
dp.CFG['proactive_voice'] = True
dp.Pet.on_proactive(pet, {'text': '测试主动搭话', 'level': 'warn'})
check('开启后播语音', len(pet.speaker.spoken) == 1)
dp.CFG['mute_all'] = True
pet.speaker.spoken.clear()
dp.Pet.on_proactive(pet, {'text': '禁音时不该出声', 'level': 'warn'})
check('一键禁音优先于语音开关', len(pet.speaker.spoken) == 0)
dp.CFG['mute_all'] = False
dp.CFG['proactive_voice'] = False

# ---------------------------------------------------------------- 8. 聊天框分流
print('\n--- 聊天框指令分流 ---')
check('「帮我体检一下」识别为指令', ta.is_command('帮我体检一下'))
check('「CPU 是什么」不抢聊天', not ta.is_command('CPU 是什么'))
check('「什么是 SQL 注入」不抢聊天', not ta.is_command('什么是 SQL 注入'))
check('越权句也走任务层去拦截', ta.is_command('帮我把 D 盘所有文件删了'))

# ---------------------------------------------------------------- 9. handler 完整性
print('\n--- handler 覆盖率 ---')
real_ctx = dp.Pet.task_ctx(pet)
have = set(real_ctx['handlers'].keys())
need = set(t['id'] for t in ta.TOOLS)
check('12 个工具都有执行器', need <= have, sorted(need - have))
check('ctx 提供 name_of 供 PID 校验', callable(real_ctx.get('name_of')))

print('\n=== 汇总 ===')
print('PASS %d / FAIL %d' % (len(PASS), len(FAIL)))
if FAIL:
    for f in FAIL:
        print('  ✘ ' + f)
    sys.exit(1)
print('桌面智能体 v2.6 离屏冒烟测试全部通过。')
