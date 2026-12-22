"""复现用户闪退：单用例单进程，分别加载不同路径的同一模型，记录退出码。
用法: python diag_load_model.py <模型绝对路径>
"""
import os, sys, faulthandler

path = sys.argv[1]
LOG = r'C:\Users\34212\WorkBuddy\2026-11-03-19-26-50\work\preview\diag_single.txt'
log = open(LOG, 'a', encoding='utf-8', buffering=1)
faulthandler.enable(log)

def w(s):
    log.write(s + '\n')

w('=== case: %s' % path)
w('    exists=%s' % os.path.exists(path))

sys.path.insert(0, r'C:\Users\34212\WorkBuddy\2026-11-03-19-26-50\work\doro_pet')
from PyQt5.QtWidgets import QApplication
from PyQt5.QtOpenGL import QGLWidget, QGLFormat
import live2d

app = QApplication(sys.argv)
host = QGLWidget(QGLFormat())
host.resize(216, 205)
host.show()
host.makeCurrent()
w('    GL context: %s' % host.context().isValid())
live2d.init()
w('    init ok')
live2d.glInit()
w('    glInit ok')
m = live2d.Model()
w('    Model() ok')
m.LoadModelJson(path)
w('    LoadModelJson OK')
m.Resize(216, 205)
m.SetAutoBreath(True)
m.SetAutoBlink(True)
w('    setup ok')
for i in range(30):
    m.Update()
    m.Draw()
w('    30 frames drawn OK')
w('    CASE PASS')
log.close()
os._exit(0)
