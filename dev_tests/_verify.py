# -*- coding: utf-8 -*-
"""自测：进程内起靶场 → 抓页面 → 用规则引擎打分（不依赖浏览器）"""
import json
import os
import subprocess
import threading
import socketserver
import urllib.request
import urllib.parse
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import demo_server as ds

# 屏蔽代理，直连本机
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

socketserver.ThreadingTCPServer.allow_reuse_address = True
srv = socketserver.ThreadingTCPServer(('127.0.0.1', 8901), ds.Handler)
threading.Thread(target=srv.serve_forever, daemon=True).start()

CASES = [
    ('正常首页', '/'),
    ('正常页面', '/safe'),
    ('正常数字参数', '/safe?id=42'),
    ('正常中文参数', '/safe?kw=' + urllib.parse.quote('安全提示')),
    ('反射型 XSS', '/xss?q=%3Cscript%3Ealert(document.cookie)%3C/script%3E'),
    ('SQL 注入（联合查询）', '/sqli?id=1%27%20UNION%20SELECT%20user,password%20FROM%20users--'),
    ('SQL 注入（恒真）', '/sqli?id=1%27%20or%20%271%27%3D%271'),
    ('命令注入', '/cmd?ip=127.0.0.1;whoami'),
    ('明文密码表单', '/login'),
]

out = []
for name, path in CASES:
    url = 'http://127.0.0.1:8901' + path
    html = opener.open(url, timeout=5).read().decode('utf-8', 'replace')
    out.append({'name': name, 'url': url, 'html': html})

with open('_cases.json', 'w', encoding='utf-8') as f:
    json.dump(out, f, ensure_ascii=False)
srv.shutdown()

print(subprocess.run(['node', 'score_check.js', '_cases.json'],
                     capture_output=True, text=True, encoding='utf-8').stdout)
