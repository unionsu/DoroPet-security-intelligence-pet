# -*- coding: utf-8 -*-
"""验证旧版 live2d-py（0.5.4，Cubism 3/4 内核）能否加载 moc3 v2 模型。
真 GL 窗口 + faulthandler，单进程跑完即退出。
用法: python test_old_kernel.py <pkg054路径> <model3.json绝对路径>
"""
import faulthandler
import os
import sys

PKG = sys.argv[1]
MODEL = sys.argv[2]
LOG = os.path.join(os.path.dirname(__file__), '_old_kernel.txt')
log = open(LOG, 'a', encoding='utf-8', buffering=1)
faulthandler.enable(log)


def w(s):
    log.write(s + '\n')
    print(s, flush=True)


w('=== old kernel test: %s' % MODEL)
w('    moc3 head: %r' % open(os.path.join(
    os.path.dirname(MODEL), '3a5ee9e53dbe7beac7b93bc54cd7d85e.moc3'), 'rb').read(5)
    if os.path.exists(os.path.join(os.path.dirname(MODEL), '3a5ee9e53dbe7beac7b93bc54cd7d85e.moc3')) else '?')

sys.path.insert(0, PKG)
os.environ.setdefault('QT_OPENGL', 'desktop')

from PyQt5.QtWidgets import QApplication
from PyQt5.QtOpenGL import QGLWidget, QGLFormat

try:
    import live2d.v3.live2d as live2d
except ImportError:
    import live2d
w('    live2d from: %s' % getattr(live2d, '__file__', '?'))

app = QApplication(sys.argv)
host = QGLWidget(QGLFormat())
host.resize(280, 320)
host.show()
host.makeCurrent()
w('    GL context: %s' % host.context().isValid())

live2d.init()
w('    init ok')
live2d.glInit()
w('    glInit ok')

m = live2d.Model()
w('    Model() ok')
m.LoadModelJson(MODEL)
w('    LoadModelJson OK  <-- 关键点：v2 模型能否加载')
m.Resize(280, 320)
for name in ('SetAutoBreathEnable', 'SetAutoBreath'):
    if hasattr(m, name):
        getattr(m, name)(True)
        w('    %s(True) ok' % name)
        break
for name in ('SetAutoBlinkEnable', 'SetAutoBlink'):
    if hasattr(m, name):
        getattr(m, name)(True)
        w('    %s(True) ok' % name)
        break

for i in range(60):
    m.Update()
    m.Draw()
w('    60 frames drawn OK')

# 动作与语音
groups = []
try:
    groups = m.GetMotionGroups() if hasattr(m, 'GetMotionGroups') else []
    w('    motion groups: %r' % (groups,))
except Exception as e:
    w('    GetMotionGroups err: %s' % e)
try:
    m.StartRandomMotion()
    for i in range(30):
        m.Update()
        m.Draw()
    w('    StartRandomMotion + 30 frames OK')
except Exception as e:
    w('    StartRandomMotion err: %s' % e)

w('    CASE PASS')
log.close()
os._exit(0)
