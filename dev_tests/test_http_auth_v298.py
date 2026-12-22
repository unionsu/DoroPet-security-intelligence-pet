# -*- coding: utf-8 -*-
"""v2.9.8 安全修复：本机 18777 HTTP 接口鉴权 + CORS 收窄（隔离配置，不碰真实 %APPDATA%）。

覆盖：
1. 配置自动生成 http_token（32 位 hex）并持久化；不在 /settings 白名单里
2. 未带 token 且非扩展来源：/status /settings /site-decision / POST /alert 一律 401
3. 普通网页 Origin（https://evil.example）：401 且响应不带 Access-Control-Allow-Origin（不是 *）
4. 浏览器扩展 Origin（chrome-extension://...）：兼容放行旧插件，并回显该 Origin 的 CORS 头
5. 正确 X-Doro-Token：放行；错误 token：401
6. /ping 探活保持公开（单实例探测 / 弹窗自检用）
7. 插件 background.js / mcp_bridge / demo_mode 都带上 X-Doro-Token；
   sync_extension_token 能把 token 写进已安装插件副本的 token.js
"""
import json
import os
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
SRC = os.path.join(ROOT, 'work', 'doro_pet')
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
_CFG_DIR = tempfile.mkdtemp(prefix='doropet_auth298_')
os.environ['DOROPET_CONFIG_DIR'] = _CFG_DIR
sys.path.insert(0, SRC)

from PyQt5.QtWidgets import QApplication  # noqa: E402

app = QApplication(sys.argv)

import config_manager as cm          # noqa: E402
import doro_pet as dp                 # noqa: E402
import mcp_bridge as mb               # noqa: E402

PASS, FAIL = [], []


def check(name, cond, extra=''):
    (PASS if cond else FAIL).append(name)
    print(('  OK   ' if cond else '  FAIL ') + name +
          (('  -> ' + str(extra)) if extra else ''))


print('=== 1. 配置自动生成 http_token ===')
# 模块导入时 load_config 已跑过：应为 32 位 hex 且落盘
tok = str(dp.CFG.get('http_token') or '')
check('CFG 生成了 32 位 hex token', len(tok) == 32 and all(c in '0123456789abcdef' for c in tok), tok[:8] + '…')
disk = json.load(open(cm.CONFIG_PATH, encoding='utf-8'))
check('token 已落盘', disk.get('http_token') == tok)
again = cm.load_config()
check('再次 load_config 不换 token', again.get('http_token') == tok)
check('token 不在 /settings 公共白名单里', 'http_token' not in dp._MCP_PUBLIC_KEYS
      and 'http_token' not in mb._PUBLIC_KEYS)
check('/settings 输出里不含 token 原文', tok not in json.dumps(dp.mcp_public_settings()))

print('\n=== 2. 起真实 AlertHandler 服务做 HTTP 验证 ===')
srv = ThreadingHTTPServer(('127.0.0.1', 0), dp.AlertHandler)
port = srv.server_address[1]
threading.Thread(target=srv.serve_forever, daemon=True).start()
BASE = f'http://127.0.0.1:{port}'


def req(method, path, headers=None, body=None):
    data = json.dumps(body).encode('utf-8') if body is not None else None
    h = dict(headers or {})
    if data is not None:
        h.setdefault('Content-Type', 'application/json')
    r = urllib.request.Request(BASE + path, data=data, method=method, headers=h)
    try:
        with urllib.request.urlopen(r, timeout=5) as resp:
            return resp.status, resp.read().decode('utf-8', 'ignore'), resp.headers
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode('utf-8', 'ignore'), e.headers


def no_acao(headers):
    v = (headers.get('Access-Control-Allow-Origin') or '').strip()
    return v == ''


# 2.1 未鉴权（无 Origin 无 token）
for p in ('/status', '/settings', '/site-decision'):
    code, body, hd = req('GET', p)
    check(f'GET {p} 无凭据 -> 401', code == 401, code)
code, body, hd = req('POST', '/alert', body={'score': 99, 'level': 'high'})
check('POST /alert 无凭据 -> 401', code == 401, code)
code, body, hd = req('GET', '/ping')
check('GET /ping 保持公开 -> 200 doro-alive', code == 200 and 'doro-alive' in body, (code, body[:20]))

# 2.2 普通网页来源：401 且不回 CORS 头（不能是 *）
EVIL = {'Origin': 'https://evil.example'}
code, body, hd = req('GET', '/settings', EVIL)
check('网页 Origin 读 /settings -> 401', code == 401, code)
check('网页 Origin 响应不带 ACAO（非 *）', no_acao(hd), hd.get('Access-Control-Allow-Origin'))
code, body, hd = req('POST', '/alert', EVIL, {'score': 99, 'level': 'high'})
check('网页 Origin 伪造 /alert -> 401', code == 401, code)
code, body, hd = req('OPTIONS', '/settings', EVIL)
check('网页 Origin 预检不回 ACAO', no_acao(hd), hd.get('Access-Control-Allow-Origin'))

# 2.3 扩展来源：兼容旧插件（不带 token）
EXT = {'Origin': 'chrome-extension://abcdefghijklmnopabcdefghijklmnop'}
code, body, hd = req('GET', '/settings', EXT)
check('扩展 Origin 读 /settings -> 200', code == 200, code)
check('扩展 Origin 回显自己的 ACAO', hd.get('Access-Control-Allow-Origin') == EXT['Origin'],
      hd.get('Access-Control-Allow-Origin'))
check('扩展 Origin 响应带 Vary: Origin', 'Origin' in (hd.get('Vary') or ''))
code, body, hd = req('OPTIONS', '/settings', EXT)
check('扩展 Origin 预检允许 X-Doro-Token 头',
      code == 204 and 'X-Doro-Token' in (hd.get('Access-Control-Allow-Headers') or ''),
      (code, hd.get('Access-Control-Allow-Headers')))
code, body, hd = req('POST', '/alert', EXT, {'score': 88, 'level': 'high', 'demo': True})
check('扩展 Origin 推 /alert -> 200（旧插件不断）', code == 200, code)

# 2.4 token 鉴权
code, body, hd = req('GET', '/settings', {'X-Doro-Token': tok})
check('正确 token 读 /settings -> 200', code == 200, code)
code, body, hd = req('GET', '/status', {'X-Doro-Token': tok})
check('正确 token 读 /status -> 200', code == 200, code)
code, body, hd = req('POST', '/alert', {'X-Doro-Token': tok}, {'score': 66, 'level': 'high', 'demo': True})
check('正确 token 推 /alert -> 200', code == 200, code)
code, body, hd = req('GET', '/settings', {'X-Doro-Token': 'wrong-token'})
check('错误 token -> 401', code == 401, code)
code, body, hd = req('POST', '/alert', {'X-Doro-Token': 'wrong-token'}, {'score': 1})
check('错误 token 推 /alert -> 401', code == 401, code)
# token 来源（无 Origin 的本地程序，如 MCP 桥）也不应拿到 CORS 头
check('token 来源响应不带 ACAO', no_acao(hd), hd.get('Access-Control-Allow-Origin'))

srv.shutdown()
srv.server_close()

print('\n=== 3. 静态核对：插件 / MCP 桥 / 演示推送 / 插件 token 同步 ===')


def read(fn):
    return open(os.path.join(SRC, fn), encoding='utf-8').read()


bg = read(os.path.join('extension', 'background.js'))
check('background.js 带 X-Doro-Token 头', "'X-Doro-Token'" in bg and 'doroHeaders()' in bg)
check('background.js 读 token.js 且容错', "importScripts('token.js')" in bg and 'catch' in bg)
check('mcp_bridge 带 X-Doro-Token 头', "'X-Doro-Token'" in read('mcp_bridge.py'))
check('demo_mode.push_alert 带 http_token', "'X-Doro-Token'" in read('demo_mode.py')
      and "get('http_token')" in read('demo_mode.py'))
check('install_extension 会同步 token.js', 'sync_extension_token' in read('setup_ui.py'))
check('env_doctor 修复插件时也同步 token.js', 'sync_extension_token' in read('env_doctor.py'))
check('启动时同步已安装插件 token.js', 'cm.sync_extension_token()' in read('doro_pet.py'))
check('CORS 不再有通配 *', "'Access-Control-Allow-Origin', '*'" not in read('doro_pet.py'))

# sync_extension_token 行为验证
edst = tempfile.mkdtemp(prefix='doropet_extdst_')
ok = cm.sync_extension_token(edst)
tj = os.path.join(edst, 'token.js')
check('sync_extension_token 写出了 token.js', ok and os.path.exists(tj))
if os.path.exists(tj):
    txt = open(tj, encoding='utf-8').read()
    check('token.js 内容是 self.DORO_TOKEN = "<token>"',
          'self.DORO_TOKEN' in txt and tok in txt)

print('\n=== 汇总 %d PASS / %d FAIL ===' % (len(PASS), len(FAIL)))
if FAIL:
    print('FAILED:', FAIL)
sys.exit(1 if FAIL else 0)
