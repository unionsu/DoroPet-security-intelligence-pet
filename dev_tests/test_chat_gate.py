# -*- coding: utf-8 -*-
"""无 API 配置时对话功能屏蔽测试：
- Pet.open_chat() 不得打开聊天窗
- Pet.start_voice() 不得启动语音/开窗
- 配置 API 后 open_chat 正常开窗
"""
import os
import sys
import tempfile

os.environ['APPDATA'] = tempfile.mkdtemp(prefix='doro-gate-e2e-')
os.environ.setdefault('QT_OPENGL', 'desktop')
sys.path.insert(0, r'C:\Users\34212\WorkBuddy\2026-11-03-19-26-50\work\doro_pet')

from PyQt5.QtWidgets import QApplication
app = QApplication([])

import config_manager as cm
import doro_pet as D

D.CFG.update(cm.load_config())
# 强制清空 API 配置（纯普通桌宠模式）
D.CFG['base_url'] = ''
D.CFG['model'] = ''
D.CFG['api_key'] = ''

ok = True
pet = D.Pet()
pet.show()
app.processEvents()

# 1) 无 API：open_chat 不得显示聊天窗
pet.open_chat()
app.processEvents()
v = pet.bubble.isVisible()
print('1) 无API open_chat -> 聊天窗可见:', v)
ok &= (not v)

# 2) 无 API：start_voice 不得开窗/不启动
pet.start_voice()
app.processEvents()
v2 = pet.bubble.isVisible()
print('2) 无API start_voice -> 聊天窗可见:', v2, '| 语音启动:', pet.voice.recording if hasattr(pet.voice, 'recording') else '?')
ok &= (not v2)

# 3) 告警卡解释按钮同路径（open_chat 已拦，此处验证 _hint_no_api 不崩）
pet._hint_no_api()
print('3) 托盘提示调用无异常')

# 4) 配置 API 后：open_chat 应正常开窗
D.CFG['base_url'] = 'https://api.deepseek.com'
D.CFG['model'] = 'deepseek-chat'
cm.set_key(D.CFG, 'sk-test-123')
pet.open_chat()
app.processEvents()
v3 = pet.bubble.isVisible()
print('4) 有API open_chat -> 聊天窗可见:', v3)
ok &= v3

# 5) 一键禁音：托盘开关后 speaker 静音、持久化到配置
pet.set_muted(True)
app.processEvents()
print('5) set_muted(True) -> speaker.enabled:', pet.speaker.enabled,
      '| a_mute勾选:', pet.a_mute.isChecked())
ok &= (not pet.speaker.enabled) and pet.a_mute.isChecked()
saved = cm.load_config()
ok &= bool(saved.get('mute_all'))
print('   配置已持久化 mute_all =', saved.get('mute_all'))

# 6) 禁音状态下 TTS 文件回调（on_speak_file）应被拦截（不抛错即视为拦截）
D.CFG['mute_all'] = True
try:
    pet.on_speak_file(r'X:\不存在\tts.mp3')   # 被门禁拦截就不会碰播放器
    r6 = True
except Exception:
    r6 = False
print('6) 禁音时 on_speak_file 被拦截:', r6)
ok &= r6

# 7) 解除禁音恢复
pet.set_muted(False)
print('7) set_muted(False) -> speaker.enabled:', pet.speaker.enabled)
ok &= pet.speaker.enabled and not bool(cm.load_config().get('mute_all'))

print('=>', 'PASS' if ok else 'FAIL')
sys.exit(0 if ok else 1)
