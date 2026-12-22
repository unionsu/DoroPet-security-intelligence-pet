# -*- coding: utf-8 -*-
"""一键演示（真靶场版）逻辑回归：没有 PyQt 也能跑。

验的是用户最在意的那句：「我要的是最开始那种真 XSS 攻击实验，而且正常触发
桌宠报错」。所以这里逐条确认：
- 靶场页面里的载荷是原文输出（浏览器会真的执行）；
- 分数由 risk_rules 抓真实 HTML 算出来，和插件规则一致（0/75/95/95/10）；
- 只有高风险幕才产生告警 payload，且 payload 能 POST 到桌宠告警端口；
- 演示不改真实配置（指纹不变）。
"""
import copy
import json
import os
import sys
import threading
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', 'doro_pet'))

import config_manager as cm          # noqa: E402
import demo_mode                     # noqa: E402
import demo_site                     # noqa: E402
import risk_rules                    # noqa: E402

PASS, FAIL = [], []


def check(name, cond, detail=''):
    (PASS if cond else FAIL).append(name)
    print(('  PASS ' if cond else '  FAIL ') + name + ('' if cond else '  << %s' % detail))


print('=== 1. 靶场页面：载荷原文输出（浏览器会真执行） ===')
site = demo_site.DemoSite()
base = site.start()
check('靶场起在 127.0.0.1', base.startswith('http://127.0.0.1:'), base)

xss_url = base + '/xss?' + urllib.parse.urlencode(
    {'q': '<script>alert(document.cookie)</script>'})
xss_html = urllib.request.urlopen(xss_url, timeout=10).read().decode('utf-8')
check('XSS 页面含未转义 <script>alert(document.cookie)</script>',
      '<script>alert(document.cookie)</script>' in xss_html)

sqli_url = base + '/sqli?' + urllib.parse.urlencode(
    {'id': "1' UNION SELECT user,password FROM users--"})
sqli_html = urllib.request.urlopen(sqli_url, timeout=10).read().decode('utf-8')
check('SQLi 页面回显数据库报错', 'You have an error in your SQL syntax' in sqli_html)

cmd_html = urllib.request.urlopen(base + '/cmd?ip=127.0.0.1;whoami', timeout=10).read().decode('utf-8')
check('命令注入页面回显 whoami 结果', 'nt authority\\system' in cmd_html)

print('\n=== 2. 真实规则打分：与插件 rules.js 权重一致 ===')
cases = [
    ('/safe', {}, 0),
    ('/safe', {'id': '42'}, 0),
    ('/xss', {'q': '<script>alert(document.cookie)</script>'}, 75),
    ('/sqli', {'id': "1' UNION SELECT user,password FROM users--"}, 95),
    ('/cmd', {'ip': '127.0.0.1;whoami'}, 95),
    ('/login', {}, 10),
]
for path, q, expect in cases:
    url = base + path + ('?' + urllib.parse.urlencode(q) if q else '')
    html = urllib.request.urlopen(url, timeout=10).read().decode('utf-8')
    a = risk_rules.build_alert(url, html)
    check('%s%s → %d 分' % (path, json.dumps(q, ensure_ascii=False) if q else '', expect),
          a['score'] == expect, '实得 %s' % a['score'])

print('\n=== 2b. 网页防护：整面拦截页 / 顶端警示条（按真实得分） ===')


def _get(path):
    return urllib.request.urlopen(base + path, timeout=10).read().decode('utf-8')


hi_pages = {
    '/xss?q=%3Cscript%3Ealert(document.cookie)%3C%2Fscript%3E': 75,
    "/sqli?id=1'%20UNION%20SELECT%20user,password%20FROM%20users--": 95,
    '/cmd?ip=127.0.0.1%3Bwhoami': 95,
}
for path, sc in hi_pages.items():
    h = _get(path)
    check('%s 出现整页拦截层' % path.split('?')[0],
          'id="doro-block-overlay"' in h, 'no overlay')
    check('%s 拦截页写明实测分 %d' % (path.split('?')[0], sc),
          ('风险分 %d/100' % sc) in h)
    check('%s 拦截页无内联 on* 事件（不改变得分）' % path.split('?')[0],
          'onclick' not in h)

for path in ('/safe', '/login', '/', '/safe?id=42'):
    h = _get(path)
    check('%s 不拦截也不警示' % path, 'doro-block-overlay' not in h and 'doro-warnbar' not in h)

mid = _get('/echo?q=hello%20world')
check('中风险页出现顶部警示条', 'id="doro-warnbar"' in mid and 'doro-block-overlay' not in mid)
check('警示条写明实测分 30', '分 30' in mid)

js = urllib.request.urlopen(base + '/_guard.js', timeout=10)
check('/_guard.js 可取到', js.status == 200)
check('/_guard.js 是 JS', 'javascript' in (js.headers.get('Content-Type') or ''))
check('防护层脚本含插件共存逻辑', 'wrg-block-overlay' in js.read().decode('utf-8'))

print('\n=== 3. DemoSession：幕次、告警 payload、指纹 ===')
real_cfg = copy.deepcopy(cm.DEFAULT_CFG)
real_cfg['api_key'] = 'sentinel-not-a-real-key'
real_cfg['pet_scale'] = 1.33

s = demo_mode.DemoSession(real_cfg)
s.start()
steps = s.steps()
check('共 6 幕（5 个实验 + 收尾）', len(steps) == 6, len(steps))
check('只有第 2/3/4 幕带告警', [i for i, st in enumerate(steps) if st.get('alert')] == [1, 2, 3],
      [i for i, st in enumerate(steps) if st.get('alert')])
check('第 2 幕 XSS 得分 75', steps[1]['score'] == 75, steps[1]['score'])
check('第 3 幕 SQLi 得分 95', steps[2]['score'] == 95, steps[2]['score'])
check('第 4 幕命令注入得分 95', steps[3]['score'] == 95, steps[3]['score'])
check('正常页不产生告警 payload', s.alert_payload(0) is None)
p = s.alert_payload(1)
check('XSS 告警 payload 结构正确',
      bool(p) and p['score'] == 75 and p['level'] == 'high' and p['demo'] is True, p)
check('payload 含可解释的 findings', bool(p) and any(
    f['key'] == 'REFLECT_ACTIVE' for f in p['findings']))
check('演示不改真实配置', s.intact())
check('真实配置的 Key 未被读取/改写', real_cfg['api_key'] == 'sentinel-not-a-real-key')

print('\n=== 4. 真实链路：POST 到 127.0.0.1 告警端口 ===')
received = []


class H(BaseHTTPRequestHandler):
    def do_POST(self):
        n = int(self.headers.get('Content-Length', 0))
        received.append(json.loads(self.rfile.read(n).decode('utf-8')))
        self.send_response(200)
        self.send_header('Content-Length', '2')
        self.end_headers()
        self.wfile.write(b'ok')

    def log_message(self, *a):
        pass


srv = ThreadingHTTPServer(('127.0.0.1', 0), H)
port = srv.server_address[1]
threading.Thread(target=srv.serve_forever, daemon=True).start()
err = s.push_alert(1, port=port)
check('push_alert 发送成功', err == '', err)
check('端口收到一条 XSS 告警', len(received) == 1 and received[0]['score'] == 75, received)
check('低风险幕不发送', s.push_alert(0, port=port) == '' and len(received) == 1)
srv.shutdown(); srv.server_close()

print('\n=== 5. 收尾：端口释放、沙箱隔离 ===')
s.stop()
check('stop 后端口归零', s.site.port == 0, s.site.port)
check('重复 stop 不报错', s.stop() is None)
check('指纹仍然一致', s.intact())

print('\n=== 汇总 %d PASS / %d FAIL ===' % (len(PASS), len(FAIL)))
if FAIL:
    print('FAILED:', FAIL)
sys.exit(1 if FAIL else 0)
