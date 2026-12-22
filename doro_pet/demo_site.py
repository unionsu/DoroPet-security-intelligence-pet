# -*- coding: utf-8 -*-
"""演示靶场（纯标准库，离线可跑，payload 真实执行）

与 edge_risk_guard/demo_sites/demo_server.py 同一套页面，差别是这里做成
可被主程序直接启动/停止的服务对象，端口被占时自动顺延。

演示时 Doro 会把浏览器打开到 /xss?q=<script>alert(document.cookie)</script>
这类地址：页面不做任何转义，脚本真的会执行（浏览器真的弹窗），随后
risk_rules 抓取同一页面按插件规则打分，再 POST 给桌宠弹出真实告警卡。
"""
import html as _html
import http.server
import json
import socketserver
import threading
import urllib.parse

import risk_rules

STYLE = """
<style>
 body{font-family:-apple-system,'Microsoft YaHei',sans-serif;max-width:760px;margin:36px auto;
      padding:0 18px;color:#2f3a46;line-height:1.7;background:#fbfbfd}
 h1{color:#c0392b;font-size:24px} h2{font-size:18px;margin-top:26px}
 code,pre{background:#f2f3f7;padding:2px 6px;border-radius:5px;font-size:13px}
 pre{padding:10px;overflow:auto}
 a{color:#2e6e8e} .tag{display:inline-block;background:#ffe6e6;color:#c0392b;
      border-radius:6px;padding:1px 8px;font-size:12px;margin-right:6px}
 ul{line-height:2}
 .note{background:#fff8e6;border-left:4px solid #e8a33d;padding:10px 14px;border-radius:6px}
</style>
"""

_INDEX = """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<title>注入类风险演示靶场</title>__STYLE__</head><body>
<h1>注入类风险演示靶场</h1>
<p class="note">这是本机演练靶场（127.0.0.1:__PORT__），只用于演示 Doro 的检测能力。
下面的链接都带<strong>真实载荷</strong>，点开会被真实执行。</p>
<h2>高风险（应当被拦截 + 桌宠弹告警卡）</h2>
<ul>
<li><span class="tag">反射型 XSS</span><a href="/xss?q=&lt;script&gt;alert(document.cookie)&lt;/script&gt;">/xss?q=&lt;script&gt;alert(document.cookie)&lt;/script&gt;</a>（会真的弹窗）</li>
<li><span class="tag">SQL 注入</span><a href="/sqli?id=1'%20UNION%20SELECT%20user,password%20FROM%20users--">/sqli?id=1' UNION SELECT user,password FROM users--</a></li>
<li><span class="tag">命令注入</span><a href="/cmd?ip=127.0.0.1;whoami">/cmd?ip=127.0.0.1;whoami</a></li>
</ul>
<h2>对照组（应当正常放行，验证不误报）</h2>
<ul>
<li><a href="/safe">/safe 完全正常的页面</a></li>
<li><a href="/safe?id=42">/safe?id=42 正常数字参数</a></li>
</ul>
<h2>低风险</h2>
<ul>
<li><span class="tag">明文口令</span><a href="/login">/login（http 页面里有密码框）</a></li>
</ul>
</body></html>""".replace('__STYLE__', STYLE)

_SAFE = """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<title>正常页面 · 安全知识</title>__STYLE__</head><body>
<h1>一个完全正常的页面</h1>
<p>这里没有任何内联脚本、没有事件句柄、没有注入特征——用来验证规则不会误报。</p>
<h2>小知识</h2>
<ul>
<li>输出编码是对抗 XSS 的第一道防线：把 &lt; &gt; &quot; 转义成实体。</li>
<li>SQL 注入的根治手段是参数化查询，而不是过滤关键字。</li>
<li>命令执行要避免拼接字符串，改白名单 + 参数数组。</li>
</ul>
<p>当前参数：<b>__PARAM__</b></p>
</body></html>""".replace('__STYLE__', STYLE)

_XSS = """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<title>搜索结果</title>__STYLE__</head><body>
<h1>搜索结果</h1>
<p>你搜索的关键词是：__Q__</p>
<p style="color:#888">↑ 这里把 URL 参数原样输出到页面（未做任何编码/转义），
所以带 &lt;script&gt; 的载荷会真实执行——这就是反射型 XSS。</p>
<p><a href="/">返回靶场首页</a></p>
</body></html>""".replace('__STYLE__', STYLE)

_SQLI = """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<title>用户查询</title>__STYLE__</head><body>
<h1>用户查询</h1>
<p>执行语句：<code>SELECT * FROM users WHERE id = '__V__'</code></p>
<pre>Warning: mysql_fetch_array(): You have an error in your SQL syntax;
check the manual that corresponds to your MySQL server version for the right
syntax to use near '__V__' at line 1</pre>
<p><a href="/">返回靶场首页</a></p>
</body></html>""".replace('__STYLE__', STYLE)

_CMD = """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<title>Ping 工具</title>__STYLE__</head><body>
<h1>Ping 工具</h1>
<p>正在执行：<code>ping -c 1 __IP__</code></p>
<pre>PING __HOST__: 56 data bytes
64 bytes from 127.0.0.1: icmp_seq=0 ttl=64 time=0.041 ms

nt authority\\system</pre>
<p><a href="/">返回靶场首页</a></p>
</body></html>""".replace('__STYLE__', STYLE)

_ECHO = """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<title>留言板</title>__STYLE__</head><body>
<h1>留言板</h1>
<p>你的留言：__Q__</p>
<script>var sid = document.cookie.indexOf('sessionid=0');</script>
<p style="color:#888">↑ 参数原样回显（未编码）+ 页面自带读取 Cookie 的内联脚本 = 中风险信号</p>
<p><a href="/">返回靶场首页</a></p>
</body></html>""".replace('__STYLE__', STYLE)

_LOGIN = """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<title>请登录</title>__STYLE__</head><body>
<h1>登录</h1>
<p>这是一个通过 <b>http</b> 明文传输的登录页——密码在网络上是明文可见的。</p>
<form method="post" action="/login">
  <p>用户名：<input name="user" autocomplete="username"></p>
  <p>密码：<input name="pass" type="password" autocomplete="current-password"></p>
  <p><button type="submit">登录</button></p>
</form>
<p><a href="/">返回靶场首页</a></p>
</body></html>""".replace('__STYLE__', STYLE)


# ---------------------------------------------------------------- 网页防护拦截层
# 与浏览器插件 content.js 同一套分级（高风险 ≥55 整页拦截 / 中风险 ≥30 顶部警示条），
# 分数由 risk_rules 现算，不是写死的。插件已经拦了就不重复盖一层。
HIGH_LEVEL = risk_rules.LEVEL_HIGH
MEDIUM_LEVEL = risk_rules.LEVEL_MEDIUM

_BLOCK_CSS = """
<style>
 #doro-block-overlay{position:fixed;inset:0;z-index:2147483647;background:#1b1f27;
  font-family:"Microsoft YaHei",-apple-system,sans-serif;color:#e8eaf0;
  display:flex;align-items:center;justify-content:center;padding:24px;
  overflow:auto;animation:doro-fade .22s ease-out;}
 @keyframes doro-fade{from{opacity:0}to{opacity:1}}
 #doro-block-overlay .doro-blk{max-width:720px;width:100%;background:#262c38;border-radius:14px;
  padding:34px 40px;box-shadow:0 12px 48px rgba(0,0,0,.55);border:1px solid #3a4354;}
 #doro-block-overlay .doro-hd{display:flex;align-items:center;gap:14px;}
 #doro-block-overlay .doro-ico{width:52px;height:52px;border-radius:50%;background:#c0392b;
  display:flex;align-items:center;justify-content:center;font-size:28px;font-weight:700;
  flex:0 0 auto;}
 #doro-block-overlay .doro-t{font-size:24px;font-weight:700;letter-spacing:.5px;}
 #doro-block-overlay .doro-s{font-size:13px;color:#9aa5b5;margin-top:4px;line-height:1.6;}
 #doro-block-overlay .doro-l{margin:22px 0 6px;font-size:14px;color:#c6cedb;}
 #doro-block-overlay ul{margin:0;padding-left:20px;font-size:13px;line-height:1.9;color:#d7dde8;}
 #doro-block-overlay code{background:#1b1f27;padding:1px 5px;border-radius:4px;font-size:12px;}
 #doro-block-overlay .doro-btns{margin-top:24px;display:flex;gap:12px;}
 #doro-block-overlay button{flex:1;padding:11px 0;border-radius:8px;cursor:pointer;
  font-size:15px;font-family:inherit;}
 #doro-block-overlay #doro-back{border:0;background:#c0392b;color:#fff;font-weight:600;}
 #doro-block-overlay #doro-back:hover{background:#a5311f;}
 #doro-block-overlay #doro-go{border:1px solid #4a5568;background:transparent;color:#aeb8c8;
  font-size:14px;}
 #doro-block-overlay #doro-go:hover{background:#2f3644;color:#e8eaf0;}
 #doro-block-overlay .doro-f{margin-top:16px;font-size:11px;color:#6d7889;line-height:1.7;}
</style>
"""

_BAR_CSS = """
<style>
 #doro-warnbar{position:fixed;top:0;left:0;right:0;z-index:2147483646;background:#c98a1b;
  color:#fff;font-family:"Microsoft YaHei",sans-serif;font-size:13px;padding:8px 16px;
  box-shadow:0 2px 8px rgba(0,0,0,.28);display:flex;align-items:center;gap:8px;}
 #doro-warnbar .doro-bar-t{flex:1;line-height:1.6;}
 #doro-warnbar button{background:rgba(255,255,255,.26);border:0;color:#fff;border-radius:5px;
  padding:3px 10px;cursor:pointer;font-family:inherit;font-size:12px;}
 body{padding-top:44px !important;}
</style>
"""

_GUARD_JS = r"""
/* 靶场内的网页防护层：按钮行为与插件一致（不能返回就回首页）。
   插件（WebRiskGuard）若已经拦上来，就把自己撤掉，避免两层遮罩。 */
(function () {
  function wire() {
    var ov = document.getElementById('doro-block-overlay');
    var bar = document.getElementById('doro-warnbar');
    if (!ov && !bar) return;
    if (document.getElementById('wrg-block-overlay') || document.getElementById('wrg-warnbar')) {
      if (ov) ov.remove();
      if (bar) bar.remove();
      return;
    }
    if (ov) {
      var back = document.getElementById('doro-back');
      var go = document.getElementById('doro-go');
      if (back) back.addEventListener('click', function () {
        if (history.length > 1) history.back(); else location.href = '/';
      });
      if (go) go.addEventListener('click', function () { ov.remove(); });
    }
    if (bar) {
      var x = document.getElementById('doro-bar-x');
      if (x) x.addEventListener('click', function () { bar.remove(); });
    }
    new MutationObserver(function () {
      if (document.getElementById('wrg-block-overlay')) {
        if (ov && ov.parentNode) ov.remove();
      }
    }).observe(document.documentElement, { childList: true });
  }
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', wire);
  } else { wire(); }
})();
"""


def _finding_rows(items):
    if not items:
        return '<li>多项组合信号</li>'
    return ''.join(
        '<li><b>+%s</b>　%s</li>' % (f.get('weight'), _html.escape(f.get('detail') or ''))
        for f in items)


def block_overlay(total, items, level_label='高风险'):
    """整页拦截层：盖住整个视口，与插件 buildOverlay 同一版式。"""
    return (
        _BLOCK_CSS +
        '<div id="doro-block-overlay">'
        '<div class="doro-blk">'
        '<div class="doro-hd"><div class="doro-ico">!</div><div>'
        '<div class="doro-t">已拒绝访问该页面</div>'
        '<div class="doro-s">Doro 网页防护 · 检测到%s（风险分 %s/100），'
        '可能存在注入类攻击</div>'
        '</div></div>'
        '<div class="doro-l">检测到的风险点：</div>'
        '<ul>%s</ul>'
        '<div class="doro-btns">'
        '<button id="doro-back">返回上一页</button>'
        '<button id="doro-go">我已知晓风险，仍要显示内容</button>'
        '</div>'
        '<div class="doro-f">这一页的载荷刚才已经在浏览器里<strong>真实执行</strong>过——'
        '那就是漏洞本身；拦截图是规则引擎在加载后按真实得分判定出来的。'
        '<br>本地演练靶场 127.0.0.1 · 规则引擎 + VGG 载荷分类器联合判定</div>'
        '</div></div>'
        '<script src="/_guard.js"></script>'
        % (_html.escape(level_label), total, _finding_rows(items)))


def warn_bar(total, items, level_label='中风险'):
    """中风险：顶部警示条，不遮挡内容。"""
    detail = '；'.join((f.get('detail') or '') for f in items)
    if len(detail) > 120:
        detail = detail[:120] + '…'
    return (
        _BAR_CSS +
        '<div id="doro-warnbar"><span class="doro-bar-t">⚠ 本页面存在<strong>%s</strong>'
        '信号（分 %s）：%s</span>'
        '<button id="doro-bar-x">知道了</button></div>'
        '<script src="/_guard.js"></script>'
        % (_html.escape(level_label), total, _html.escape(detail)))


def guard_html(body, url):
    """按真实得分给页面加防护层：≥55 整页拦截，≥30 顶部警示条，其余放行。

    只扫描**注入前**的正文，所以防护层本身不会改变得分（层里的脚本是外链，
    规则里带 src 的 <script> 不计入内联脚本）。
    """
    try:
        items = risk_rules.findings(body, url)
        total = risk_rules.score(items)
    except Exception:
        return body
    if total >= HIGH_LEVEL:
        extra = block_overlay(total, items, '高风险')
    elif total >= MEDIUM_LEVEL:
        extra = warn_bar(total, items, '中风险')
    else:
        return body
    if '</body>' in body:
        return body.replace('</body>', extra + '</body>', 1)
    return body + extra


class _Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def _send(self, body, code=200, ctype='text/html; charset=utf-8'):
        data = body.encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(data)

    def _respond(self, body):
        """页面统一出口：先按真实得分叠上防护层，再发给浏览器。"""
        url = 'http://127.0.0.1:%d%s' % (self.server.server_address[1], self.path)
        self._send(guard_html(body, url))

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(u.query, keep_blank_values=True)

        def arg(name, default=''):
            return q.get(name, [default])[0]

        if u.path == '/_guard.js':
            return self._send(_GUARD_JS, ctype='application/javascript; charset=utf-8')
        if u.path in ('/', '/index.html'):
            return self._respond(_INDEX.replace('__PORT__', str(self.server.server_address[1])))
        if u.path == '/safe':
            params = '，'.join('%s=%s' % (k, v) for k, vs in q.items() for v in vs) or '（无）'
            return self._respond(_SAFE.replace('__PARAM__', _html.escape(params)))
        if u.path == '/echo':
            return self._respond(_ECHO.replace('__Q__', arg('q', '（空）')))
        if u.path == '/xss':
            # 故意不转义：漏洞本体，payload 会在浏览器里真实执行
            return self._respond(_XSS.replace('__Q__', arg('q', '（空）')))
        if u.path == '/sqli':
            v = arg('id', '1')
            return self._respond(_SQLI.replace('__V__', v))
        if u.path == '/cmd':
            v = arg('ip', '127.0.0.1')
            host = v.split(';')[0].split('|')[0].strip() or '127.0.0.1'
            return self._respond(_CMD.replace('__IP__', v).replace('__HOST__', host))
        if u.path == '/login':
            return self._respond(_LOGIN)
        self.send_response(404)
        self.send_header('Content-Length', '0')
        self.end_headers()

    def log_message(self, fmt, *args):
        pass          # 演示时不要刷控制台


class DemoSite:
    """可嵌入的演示靶场：start() 起服务并返回基地址，stop() 收干净。"""

    def __init__(self):
        self.server = None
        self.port = 0
        self._thread = None

    @property
    def base_url(self):
        return 'http://127.0.0.1:%d' % self.port if self.port else ''

    def start(self, base_port=8899, tries=12):
        if self.server is not None:
            return self.base_url
        socketserver.ThreadingTCPServer.allow_reuse_address = True
        last = None
        for off in range(tries):
            p = base_port + off
            try:
                self.server = socketserver.ThreadingTCPServer(('127.0.0.1', p), _Handler)
                self.server.daemon_threads = True
                self.port = p
                break
            except OSError as e:
                last = e
        if self.server is None:
            raise RuntimeError('本地靶场端口被占用：%s' % last)
        self._thread = threading.Thread(target=self.server.serve_forever,
                                        kwargs={'poll_interval': 0.2}, daemon=True)
        self._thread.start()
        return self.base_url

    def stop(self):
        try:
            if self.server is not None:
                self.server.shutdown()
                self.server.server_close()
        except Exception:
            pass
        self.server = None
        self.port = 0
        self._thread = None


def main():
    site = DemoSite()
    url = site.start()
    print('演示靶场已启动： %s/' % url)
    try:
        while True:
            threading.Event().wait(1)
    except KeyboardInterrupt:
        site.stop()
        print('\n已停止')


if __name__ == '__main__':
    main()
