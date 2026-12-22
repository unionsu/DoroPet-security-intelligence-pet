# -*- coding: utf-8 -*-
"""插件市场界面离屏冒烟测试：页签 / 卡片 / 在线目录刷新 / 安装卸载（走临时目录）。"""
import copy
import json
import os
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
SRC = os.path.join(ROOT, 'work', 'doro_pet')
WORK = tempfile.mkdtemp(prefix='doropet_marketui_')
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
os.environ['DOROPET_CONFIG_DIR'] = os.path.join(WORK, 'cfg')
sys.path.insert(0, SRC)

from PyQt5.QtWidgets import QApplication, QLabel, QPushButton, QMessageBox  # noqa: E402

app = QApplication(sys.argv)

import config_manager as cm          # noqa: E402
import plugin_market as pm            # noqa: E402
import setup_ui                        # noqa: E402
import doro_pet as dp                  # noqa: E402

PASS, FAIL = [], []


def check(name, cond, extra=''):
    (PASS if cond else FAIL).append(name)
    print(('  OK  ' if cond else '  FAIL ') + name +
          (('  -> ' + str(extra)) if extra else ''))


def pump(pred, timeout=6.0):
    """跑事件循环直到 pred() 为真或超时。"""
    end = time.time() + timeout
    while time.time() < end:
        app.processEvents()
        if pred():
            return True
        time.sleep(0.03)
    app.processEvents()
    return pred()


def labels(dlg):
    return [w.text() for w in dlg.findChildren(QLabel) if w.text()]


def buttons(dlg):
    return [w.text() for w in dlg.findChildren(QPushButton)]


# ---- 本地小型 HTTPServer 当「在线目录」 ----
with open(os.path.join(SRC, 'market', 'index.json'), encoding='utf-8') as fp:
    bundled = json.load(fp)
remote = copy.deepcopy(bundled)
remote['plugins'].append({'id': 'remote-only', 'name': '在线新增插件', 'type': 'builtin',
                          'icon': '🌐', 'version': '1.0.0',
                          'summary': '只存在于在线目录里的条目'})


class _H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        body = json.dumps(remote, ensure_ascii=False).encode('utf-8')
        self.send_response(200)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)


srv = HTTPServer(('127.0.0.1', 0), _H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
market_url = 'http://127.0.0.1:%d/index.json' % srv.server_address[1]

# 隔离：保存配置不落真实目录；外部动作打桩
cm.save_config = lambda cfg: None
sent = {}
setup_ui.open_extensions_page = lambda browser='edge': sent.setdefault('browser', browser) or True
msgs = []
# 隔离：别让测试读到本机真实已安装的插件副本
cm.EXTENSION_DST = os.path.join(WORK, 'not_installed_ext', 'WebRiskGuard')
setup_ui.QMessageBox.information = staticmethod(lambda *a, **k: msgs.append(('info', a[1], a[2])))
setup_ui.QMessageBox.warning = staticmethod(lambda *a, **k: msgs.append(('warn', a[1], a[2])))
setup_ui.QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.Yes)

cfg = copy.deepcopy(dp.CFG)
cfg['market_url'] = market_url
dlg = setup_ui.SettingsDialog(cfg, tab=2)

print('=== 1. 页签与内置目录 ===')
check('页签数量仍为 11', dlg.tabs.count() == 11, dlg.tabs.count())
check('插件页签改叫插件市场', dlg.tabs.tabText(2) == '🛒 插件市场', dlg.tabs.tabText(2))
check('插件市场页构建成功', dlg._tab_ok.get(2) is True)
check('默认先展示内置目录', dlg._market_src_kind == '内置目录', dlg._market_src_kind)
texts = labels(dlg)
check('卡片含 浏览风险卫士', any('浏览风险卫士' in t for t in texts))
check('卡片含 文件管家', any('文件管家' in t for t in texts))
check('风险提示有展示', any('权限与风险' in t for t in texts))
check('未安装时显示「可安装」徽标', any(t.strip() == '可安装' for t in texts))
check('有 一键安装到 Edge 按钮', '一键安装到 Edge' in buttons(dlg))
check('有 我装好了，帮我检查 按钮', any('我装好了' in b for b in buttons(dlg)))
check('有 自动打开「开发人员模式」按钮', any('开发人员模式' in b for b in buttons(dlg)))

print('=== 2. 在线目录后台刷新 ===')
ok = pump(lambda: dlg._market_src_kind == '在线目录')
check('在线目录拉取后替换列表', ok and dlg._market_src_kind == '在线目录', dlg._market_src_kind)
check('目录来源条显示在线目录与数量',
      '在线目录' in dlg.l_market_src.text() and str(len(remote['plugins'])) in dlg.l_market_src.text(),
      dlg.l_market_src.text())
check('在线新增条目出现在界面', any('在线新增插件' in t for t in labels(dlg)))

print('=== 3. 安装（临时目标目录） ===')
dst = os.path.join(WORK, 'installed_ext', 'WebRiskGuard')
cm.EXTENSION_DST = dst                     # 把安装目标指到临时目录（前面用的是另一个不存在目录）
entry = [e for e in dlg._market_catalog if e['id'] == 'web-risk-guard'][0]
dlg._market_install(entry, 'edge')
check('安装后文件落盘', os.path.isfile(os.path.join(dst, 'manifest.json')))
check('安装后打开了 Edge 扩展页', sent.get('browser') == 'edge', sent)
check('安装后弹了说明框', any(k == 'info' and '加载解压缩的扩展' in str(m) for k, _, m in msgs))
check('安装后状态文件有记录',
      'web-risk-guard' in pm.load_state()['installed'])
texts = labels(dlg)
check('安装后徽标变为「待浏览器加载」（未真装进 Edge）',
      any(t.strip() == '待浏览器加载' for t in texts), [t.strip() for t in texts if '加载' in t])
check('安装后出现「卸载」按钮', '卸载' in buttons(dlg))

print('=== 4. 检查 / 卸载 ===')
msgs.clear()
dlg._market_check()
check('检查状态弹框（未就绪 → warning）', bool(msgs) and msgs[0][0] == 'warn'
      and '未在' in str(msgs[0][2]) or '还没' in str(msgs[0][2]) or '未' in str(msgs[0][2]))
check('检查后卡片仍可构建', any('浏览风险卫士' in t for t in labels(dlg)))
msgs.clear()
dlg._market_uninstall(entry)
check('卸载后临时目录被移除', not os.path.exists(dst))
check('卸载后状态记录清空', 'web-risk-guard' not in pm.load_state()['installed'])
check('卸载提示要提到浏览器里手动移除', any('移除' in str(m) for k, _, m in msgs))
check('卸载后徽标回到「可安装」', any(t.strip() == '可安装' for t in labels(dlg)))

print('=== 5. 注册信息与向导按钮 ===')
check('设置页注册的是插件市场构建器',
      '🛒 插件市场' in open(os.path.join(SRC, 'setup_ui.py'), encoding='utf-8').read())
check('向导页仍有检查/开发人员模式方法',
      hasattr(setup_ui.PluginPage, '_check_plugin')
      and hasattr(setup_ui.PluginPage, '_enable_dev_mode'))
check('edge_ext 已并入', setup_ui.edge_ext is not None)

srv.shutdown()
print('\n=== 汇总 ===')
print('PASS %d / FAIL %d' % (len(PASS), len(FAIL)))
if FAIL:
    for f in FAIL:
        print('  FAILED:', f)
    sys.exit(1)
print('插件市场界面冒烟测试全部通过')
