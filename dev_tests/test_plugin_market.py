# -*- coding: utf-8 -*-
"""插件市场核心逻辑单测：目录校验 / 在线拉取 / 状态 / 安装卸载 / 版本比较。

全程用临时配置目录和临时插件目录，不碰用户真实 %APPDATA% / %LOCALAPPDATA%。
"""
import hashlib
import json
import os
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
SRC = os.path.join(ROOT, 'work', 'doro_pet')
WORK = tempfile.mkdtemp(prefix='doropet_market_')
os.environ['DOROPET_CONFIG_DIR'] = os.path.join(WORK, 'cfg')
sys.path.insert(0, SRC)

import plugin_market as pm     # noqa: E402

PASS, FAIL = [], []


def check(name, cond, extra=''):
    (PASS if cond else FAIL).append(name)
    print(('  OK  ' if cond else '  FAIL ') + name +
          (('  -> ' + str(extra)) if extra else ''))


print('=== 1. 内置目录 ===')
cat = pm.load_bundled_catalog()
ids = [e['id'] for e in cat]
check('内置目录能加载', len(cat) >= 2, len(cat))
check('包含 web-risk-guard', 'web-risk-guard' in ids)
wrg = [e for e in cat if e['id'] == 'web-risk-guard'][0]
check('web-risk-guard 类型是 edge_extension', wrg['type'] == 'edge_extension')
check('web-risk-guard 有 summary/risk/version',
      bool(wrg['summary']) and bool(wrg['risk']) and bool(wrg['version']))
check('web-risk-guard 版本与内置 manifest 一致',
      wrg['version'] == json.load(open(os.path.join(SRC, 'extension', 'manifest.json'),
                                       encoding='utf-8'))['version'])
check('内置条目类型都是 builtin', all(e['type'] == 'builtin' for e in cat if e['id'] != 'web-risk-guard'))

print('=== 2. 目录校验 ===')
try:
    pm.normalize_catalog({'schema': 2, 'plugins': []})
    check('schema 不对要报错', False)
except pm.MarketError:
    check('schema 不对要报错', True)
try:
    pm.normalize_catalog({'schema': 1, 'plugins': 'x'})
    check('plugins 不是列表要报错', False)
except pm.MarketError:
    check('plugins 不是列表要报错', True)
entries, skipped = pm.normalize_catalog({'schema': 1, 'plugins': [
    {'id': 'a', 'name': 'A', 'type': 'builtin', 'version': '1.0'},
    {'id': 'a', 'name': 'A2', 'type': 'builtin', 'version': '1.0'},   # 重复
    {'id': '', 'name': 'B', 'type': 'builtin'},                       # 无 id
    {'id': 'c', 'name': 'C', 'type': 'evil_command', 'version': '1'},  # 不支持类型
    'not-a-dict',
    {'id': 'd', 'name': 'D', 'type': 'edge_extension', 'tags': ['x', '', 3]},
]})
check('重复/缺字段/不支持类型都被跳过', [e['id'] for e in entries] == ['a', 'd'] and skipped == 4,
      (len(entries), skipped))
check('tags 规整为字符串并去掉空项', entries[1]['tags'] == ['x', '3'])
check('size 缺省为 0', entries[1]['size'] == 0)

print('=== 3. 目录地址与在线拉取 ===')
check('默认地址是 GitHub raw 的 market/index.json',
      pm.DEFAULT_MARKET_URL == 'https://raw.githubusercontent.com/unionsu/doropet-updates/main/market/index.json')
check('HTTPS 地址通过', pm._check_url('https://example.com/m.json') == 'https://example.com/m.json')
check('本机回环通过', pm._check_url('http://127.0.0.1:9/m.json').startswith('http://127.0.0.1'))
try:
    pm._check_url('http://evil.example/m.json')
    check('非 HTTPS 远程地址被拒', False)
except pm.MarketError:
    check('非 HTTPS 远程地址被拒', True)
os.environ.pop('DOROPET_MARKET_URL', None)
check('catalog_url 读配置', pm.catalog_url({'market_url': 'https://x.test/m.json'}) == 'https://x.test/m.json')
check('catalog_url 缺省回默认', pm.catalog_url({}) == pm.DEFAULT_MARKET_URL)
os.environ['DOROPET_MARKET_URL'] = 'https://y.test/m.json'
check('catalog_url 环境变量优先', pm.catalog_url({'market_url': 'https://x.test/m.json'}) == 'https://y.test/m.json')
os.environ.pop('DOROPET_MARKET_URL', None)


class _H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        if self.path == '/ok.json':
            body = json.dumps({'schema': 1, 'plugins': [
                {'id': 'remote-a', 'name': '远程 A', 'type': 'builtin', 'version': '9.9'}]}).encode()
            self.send_response(200)
        elif self.path == '/bad.json':
            body = b'not json'
            self.send_response(200)
        elif self.path == '/noschema.json':
            body = json.dumps({'plugins': []}).encode()
            self.send_response(200)
        else:
            body = b''
            self.send_response(404)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)


srv = HTTPServer(('127.0.0.1', 0), _H)
port = srv.server_address[1]
threading.Thread(target=srv.serve_forever, daemon=True).start()
base = 'http://127.0.0.1:%d' % port
try:
    r = pm.fetch_catalog(base + '/ok.json', timeout=4)
    check('在线目录能拉取并解析', [e['id'] for e in r] == ['remote-a'], r)
    for path, label in (('/bad.json', '坏 JSON'), ('/noschema.json', '缺 schema'), ('/nope.json', '404')):
        try:
            pm.fetch_catalog(base + path, timeout=4)
            check(label + ' 会抛 MarketError', False)
        except pm.MarketError:
            check(label + ' 会抛 MarketError', True)
finally:
    srv.shutdown()

print('=== 4. 本机安装状态文件 ===')
check('初始状态为空', pm.load_state()['installed'] == {})
check('mark_installed 写成功', pm.mark_installed('web-risk-guard', '1.1.0'))
st = pm.load_state()
check('重新读取能拿到记录', st['installed'].get('web-risk-guard', {}).get('version') == '1.1.0')
check('mark_uninstalled 清掉记录', pm.mark_uninstalled('web-risk-guard') and pm.load_state()['installed'] == {})
with open(pm.state_path(), 'w', encoding='utf-8') as fp:
    fp.write('{broken')
check('状态文件损坏按空处理', pm.load_state()['installed'] == {})

print('=== 5. 插件状态机 ===')
builtin_e = {'id': 'b', 'type': 'builtin'}
check('builtin → builtin', pm.plugin_status(builtin_e)['state'] == 'builtin')
ext_e = {'id': 'web-risk-guard', 'type': 'edge_extension'}
base_st = {'copied': False, 'installed': False, 'enabled': False, 'link_ok': False,
           'dev_mode': False, 'edge_running': False, 'hint': 'h'}
check('没复制 → not_installed',
      pm.plugin_status(ext_e, edge_state=dict(base_st))['state'] == 'not_installed')
s = dict(base_st, copied=True)
check('复制了但浏览器没加载 → copied',
      pm.plugin_status(ext_e, edge_state=s)['state'] == 'copied')
s = dict(base_st, copied=True, installed=True)
check('加载了但停用 → disabled', pm.plugin_status(ext_e, edge_state=s)['state'] == 'disabled')
s = dict(base_st, copied=True, installed=True, enabled=True, link_ok=False)
check('启用了但连不上桌宠 → no_link', pm.plugin_status(ext_e, edge_state=s)['state'] == 'no_link')
s = dict(base_st, copied=True, installed=True, enabled=True, link_ok=True)
r = pm.plugin_status(ext_e, edge_state=s)
check('全通 → ready', r['state'] == 'ready' and r['ready'] and r['installed'])
check('不认识的类型 → unknown', pm.plugin_status({'type': '???'})['state'] == 'unknown')

print('=== 6. 安装 / 卸载（临时目录） ===')
src = os.path.join(WORK, 'src_ext')
os.makedirs(src)
open(os.path.join(src, 'manifest.json'), 'w', encoding='utf-8').write('{"name":"T","version":"1.0"}')
open(os.path.join(src, 'a.js'), 'w', encoding='utf-8').write('// hi')
dst = os.path.join(WORK, 'dst_ext', 'WebRiskGuard')
res = pm.install(wrg, target_dir=dst, src_dir=src)
check('安装成功并返回路径', res['ok'] and res['path'] == dst, res)
check('插件文件已复制', os.path.isfile(os.path.join(dst, 'manifest.json'))
      and os.path.isfile(os.path.join(dst, 'a.js')))
check('安装后状态文件有记录',
      pm.load_state()['installed'].get('web-risk-guard', {}).get('version') == wrg['version'])
res = pm.install(wrg, target_dir=dst, src_dir=src)
check('重复安装会覆盖旧目录', res['ok'] and os.path.isfile(os.path.join(dst, 'manifest.json')))
res = pm.install(wrg, target_dir=os.path.join(WORK, 'x'), src_dir=os.path.join(WORK, 'missing'))
check('内置源缺失时安装失败且不改状态', (not res['ok']) and '缺失' in res['message'])
# 卸载：只删含 manifest.json 的目录
not_ext = os.path.join(WORK, 'not_ext')
os.makedirs(not_ext)
open(os.path.join(not_ext, 'keep.txt'), 'w').write('x')
bad = pm.uninstall(wrg, target_dir=not_ext)
check('目录里没有插件清单时拒绝删除', (not bad['ok']) and os.path.isfile(os.path.join(not_ext, 'keep.txt')))
res = pm.uninstall(wrg, target_dir=dst)
check('卸载移除插件目录并清记录', res['ok'] and res['removed'] and not os.path.exists(dst)
      and 'web-risk-guard' not in pm.load_state()['installed'], res)
check('builtin 不允许卸载', not pm.uninstall(builtin_e)['ok'])
check('install builtin 直接成功', pm.install(builtin_e)['ok'])

print('=== 7. 版本比较与工具函数 ===')
check('版本元组', pm.version_tuple('2.9.7') == (2, 9, 7) and pm.version_tuple('2.9.10') > pm.version_tuple('2.9.7'))
check('has_update 判断', pm.has_update('1.1.0', '1.2.0') and not pm.has_update('1.1.0', '1.1.0')
      and not pm.has_update('2.0.0', '1.9.9'))
check('size_text', pm.size_text(0) == '-' and pm.size_text(59237) == '58 KB'
      and pm.size_text(2 * 1024 * 1024) == '2.0 MB')
tmpf = os.path.join(WORK, 'sha.bin')
open(tmpf, 'wb').write(b'doro')
h = hashlib.sha256(b'doro').hexdigest()
check('verify_sha256 正确/错误/空', pm.verify_sha256(tmpf, h)
      and not pm.verify_sha256(tmpf, '0' * 64) and not pm.verify_sha256(tmpf, ''))
check('verify_sha256 缺文件为 False', not pm.verify_sha256(os.path.join(WORK, 'nope'), h))

print('\n=== 汇总 ===')
print('PASS %d / FAIL %d' % (len(PASS), len(FAIL)))
if FAIL:
    for f in FAIL:
        print('  FAILED:', f)
    sys.exit(1)
print('插件市场测试全部通过')
