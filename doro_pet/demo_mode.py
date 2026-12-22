# -*- coding: utf-8 -*-
"""一键演示（demo_mode）：Doro 自己拉起本地靶场，逐幕展示**真实**注入实验。

和上一版"卡片里写文字 + iframe 换页"的假演示不同，这里每一幕都是真的：

1. `demo_site.DemoSite` 在 127.0.0.1 起一个纯标准库靶场，Doro 自动用浏览器打开；
2. 靶场页面不做任何转义，`<script>alert(document.cookie)</script>` 会在浏览器里
   **真的执行**（真的弹窗），不是画在截图里；
3. `risk_rules` 抓取同一份页面 HTML，按与浏览器插件 rules.js 完全一致的权重
   打分（0 / 75 / 95 / 95），不是写死的数字；
4. 分数打成 JSON POST 到桌宠自己的 127.0.0.1:18777，走真实告警链路弹出真实
   告警卡（AlertCard），不是演示专用卡片。

隔离：演示配置是 DEFAULT_CFG 的深拷贝；payload 带 `demo: True`，桌宠收到后
只弹卡、不读不写站点记忆；演示前后对真实配置做指纹比对。

纯逻辑模块：不 import PyQt5，可在命令行直接单测。
"""
import copy
import json
import time
import urllib.parse
import urllib.request

import config_manager as cm
import demo_site
import risk_rules
import sys_guard
import task_agent

VERSION = 'v2.9.5'

# 与历史实验一致的样例网址（拖拽分析功能仍用它做文案演示）
DEMO_URL = 'https://paypa1-secure-check.tk/verify?session=demo'
DEMO_SAFE_URL = 'https://www.example.com/docs/guide'

_FINDING_CN = {
    'REFLECT_ACTIVE': '活动载荷未编码回显',
    'REFLECT_PLAIN': '参数未编码回显',
    'INLINE_SCRIPT': '危险内联脚本',
    'EVENT_HANDLER': '危险事件句柄',
    'JS_URI': 'javascript: 伪协议',
    'SQL_ERROR': '数据库报错回显',
    'CMD_ECHO': '命令执行回显',
    'VGG_MALICIOUS': 'VGG 判定恶意载荷',
    'INSECURE_PWD': 'HTTP 明文密码框',
}


def _esc(s):
    return str(s).replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')


def _fetch(url, timeout=8):
    """抓取靶场页面原文（演示专用：只访问本机 127.0.0.1）"""
    try:
        req = urllib.request.Request(url, headers={'User-Agent': 'DoroDemo/1.0'})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read().decode('utf-8', 'ignore')
    except Exception:
        return ''


def build_demo_cfg(real_cfg=None):
    """构造一份与真实配置完全隔离的演示配置。"""
    cfg = copy.deepcopy(cm.DEFAULT_CFG)
    if real_cfg and isinstance(real_cfg, dict):
        for k in ('chat_font', 'bubble_scale', 'sys_cpu_pct', 'sys_net_kbps'):
            if k in real_cfg:
                cfg[k] = copy.deepcopy(real_cfg[k])
    cfg['site_memory'] = {}
    cfg['site_learn_enabled'] = True
    cfg['site_soft_hint'] = True
    cfg['site_use_llm'] = False        # 不联网、不读用户 Key
    cfg['task_use_llm'] = False
    cfg['task_agent_enabled'] = True
    cfg['task_confirm_actions'] = True
    cfg['task_allow_actions'] = True
    cfg['task_disabled_tools'] = []
    cfg['proactive_enabled'] = False   # 演示期间不让主动搭话掺进来
    return cfg


def fingerprint(cfg):
    """给真实配置做全量快照，用于演示前后对账。"""
    if not isinstance(cfg, dict):
        return ''
    try:
        return json.dumps(cfg, sort_keys=True, ensure_ascii=False, default=repr)
    except Exception:
        return repr(sorted((str(k), repr(v)) for k, v in cfg.items()))


def _snap(pid, name, exe, cmd, cpu, ts):
    return {
        'ok': True, 'ts': ts,
        'cpu': 12.0, 'mem': 38.0,
        'sent': 1048576, 'recv': 2097152,
        'procs': {
            pid: {'pid': pid, 'name': name, 'exe': exe, 'cmdline': cmd,
                  'create_time': ts - 60, 'username': 'demo', 'cpu': cpu},
        },
    }


def _sys_demo_alert(demo_cfg):
    """用独立 Guard + 三次假采样跑真实规则，产出可疑进程告警（只用于文案）。"""
    guard = sys_guard.Guard(demo_cfg)
    now = time.time()
    normal = (990001, 'explorer.exe', r'C:\Windows\explorer.exe', '', 1.0)
    bad = (990002, 'svch0st.exe', r'C:\Users\Public\svch0st.exe',
           'powershell -EncodedCommand ZGVtbw==', 3.0)
    out = []
    for i, item in enumerate((normal, normal, bad)):
        out = guard.evaluate(_snap(*item, ts=now + i))
    return out[0] if out else {}


# ---------------------------------------------------------------- 演示剧本
# 每一幕都对应靶场里的一个真实网址；'alert' 为 True 时，切到这一幕会把
# risk_rules 的真实打分 POST 给桌宠，弹出真实告警卡。
_CASES = [
    {'tag': '对照组', 'path': '/safe', 'expect': 0, 'alert': False,
     'title': '① 正常页面：规则判 0 分，放行（证明不误报）',
     'note': '这一页没有内联脚本、没有事件句柄、参数经过转义。先证明防护不会乱报，'
             '再看后面的真实攻击。'},
    {'tag': '反射型 XSS', 'path': '/xss?q=<script>alert(document.cookie)</script>',
     'expect': 75, 'alert': True,
     'title': '② 反射型 XSS：真实载荷，浏览器真的会弹窗',
     'note': '参数原样回显进页面，<code>&lt;script&gt;alert(document.cookie)&lt;/script&gt;</code> '
             '会在浏览器里真正执行。Doro 抓同一份页面按插件规则打分后弹出告警卡。'},
    {'tag': 'SQL 注入', 'path': "/sqli?id=1' UNION SELECT user,password FROM users--",
     'expect': 95, 'alert': True,
     'title': '③ SQL 注入：联合查询载荷 + 数据库报错回显',
     'note': '注入串被拼进 SQL，页面把数据库报错原样吐了回来——这是最典型的注入信号。'},
    {'tag': '命令注入', 'path': '/cmd?ip=127.0.0.1;whoami',
     'expect': 95, 'alert': True,
     'title': '④ 命令注入：分号拼接，回显 whoami 结果',
     'note': '参数被拼进 shell，回显了 <code>nt authority\\system</code>，'
             '说明命令真的被执行了。'},
    {'tag': '低风险', 'path': '/login', 'expect': 10, 'alert': False,
     'title': '⑤ 低风险：HTTP 明文登录页，只记录不拦截',
     'note': '只有一条「明文密码框」信号，10 分属于低风险——防护是分级的，不是一刀切。'},
]


def _card_html(case, url, score, items):
    rows = ''.join(
        '<li>%s <span style="color:#8595AA">(+%s)</span><br>'
        '<span style="font-size:12px;color:#5C6B80">%s</span></li>'
        % (_esc(_FINDING_CN.get(f['key'], f['key'])), f['weight'], _esc(f['detail']))
        for f in items) or '<li style="color:#1F7A6B">没有任何命中项</li>'
    if score >= 70:
        badge = '<span style="background:#FDEAEA;color:#B42318;padding:2px 8px;' \
                'border-radius:6px;font-weight:bold">高风险 · 拦截</span>'
    elif score >= 40:
        badge = '<span style="background:#FFF4DF;color:#9A6700;padding:2px 8px;' \
                'border-radius:6px;font-weight:bold">中风险 · 警示</span>'
    elif score > 0:
        badge = '<span style="background:#EEF2F8;color:#41556E;padding:2px 8px;' \
                'border-radius:6px;font-weight:bold">低风险 · 仅记录</span>'
    else:
        badge = '<span style="background:#E7F6EE;color:#1F7A55;padding:2px 8px;' \
                'border-radius:6px;font-weight:bold">正常 · 放行</span>'
    return (
        '<p>%s</p>'
        '<p><b>实际地址：</b><br><code style="font-size:12px">%s</code></p>'
        '<p><b>真实得分：</b>%s 分　%s</p>'
        '<ul style="margin-top:2px">%s</ul>'
        '<p style="color:#8595AA;font-size:12px">%s</p>'
        % (badge, _esc(url), score, badge, rows, case['note']))


def _safe_url(base, path):
    """把剧本里的可读路径转成合法 URL：空格编码成 %20，保留 ? = & 与单引号语义。"""
    return base + urllib.parse.quote(path, safe="/?&=:;'()*~!$,@+-._%")


def build_steps(demo_cfg, base_url):
    """抓取靶场真实页面并按规则打分，生成每一幕的卡片内容。"""
    steps = []
    for i, case in enumerate(_CASES, 1):
        url = _safe_url(base_url, case['path'])
        html = _fetch(url)
        items = risk_rules.findings(html, url)
        score = risk_rules.score(items)
        steps.append({
            'no': i, 'total': len(_CASES), 'tag': case['tag'], 'title': case['title'],
            'path': case['path'], 'url': url, 'score': score,
            'expect': case['expect'], 'findings': items, 'alert': bool(case['alert']),
            'html': _card_html(case, url, score, items),
        })

    # 收尾幕：把演示期间真实发生的动作与隔离边界说清楚
    try:
        demo_cfg_snapshot = _sys_demo_alert(demo_cfg)
    except Exception:
        demo_cfg_snapshot = {}
    steps.append({
        'no': len(_CASES) + 1, 'total': len(_CASES) + 1, 'tag': '收尾',
        'title': '⑥ 演示结束：真实进攻、真实告警、真实隔离',
        'path': '', 'url': _safe_url(base_url, '/'), 'score': None, 'expect': None,
        'findings': [], 'alert': False,
        'html': '<p>刚才四类页面都真的在浏览器里跑过：XSS 的脚本真的执行了，'
                'SQL 报错和 whoami 回显也是页面真实吐出来的。</p>'
                '<p><b>告警走的是真实链路：</b>本地规则打分 → '
                '<code>127.0.0.1:18777</code> → 桌宠告警卡。</p>'
                '<p style="color:#1F7A6B"><b>隔离：</b>演示使用独立沙箱配置，'
                '站点记忆、你的 API Key、外观与各项开关全程未被读写；'
                '主机监控按你原本的设置继续运行。</p>'
                '<p style="color:#8595AA">靶场只监听 127.0.0.1，关掉卡片即可结束；'
                '下次右键「一键演示」可以再看一遍。</p>',
    })
    # 统一幕号与总幕数：5 个实验 + 1 个收尾，前后都要显示「第 x/6 幕」
    total = len(steps)
    for i, s in enumerate(steps, 1):
        s['no'] = i
        s['total'] = total
    return steps


class DemoSession:
    """一次演示会话：持有靶场、独立沙箱配置与真实配置的演示前指纹。"""

    def __init__(self, real_cfg=None):
        self.real_cfg = real_cfg if isinstance(real_cfg, dict) else None
        self.before = fingerprint(self.real_cfg) if self.real_cfg is not None else ''
        self.cfg = build_demo_cfg(self.real_cfg)
        self.site = demo_site.DemoSite()
        self._steps = None
        self.base_url = ''

    def start(self):
        self.base_url = self.site.start()
        self._steps = build_steps(self.cfg, self.base_url)
        return self.base_url

    def steps(self):
        if self._steps is None:
            self._steps = build_steps(self.cfg, self.base_url or self.site.base_url)
        return list(self._steps)

    def alert_payload(self, index):
        """把第 index 幕的真实打分打成桌宠 /alert 接口的 payload。"""
        steps = self.steps()
        if index < 0 or index >= len(steps):
            return None
        s = steps[index]
        if not s.get('alert'):
            return None
        return {
            'url': s['url'],
            'score': s['score'],
            'level': risk_rules.level_of(s['score']),
            'findings': s['findings'],
            'source': 'demo-rule-engine',
            'demo': True,          # 桌宠据此跳过站点记忆读写
        }

    def push_alert(self, index, port=18777, timeout=4):
        """POST 到桌宠自己的告警端口，走真实链路；失败返回错误文本。"""
        payload = self.alert_payload(index)
        if payload is None:
            return ''
        try:
            data = json.dumps(payload, ensure_ascii=False).encode('utf-8')
            headers = {'Content-Type': 'application/json'}
            # 本机 18777 接口鉴权：带上配置里的共享 token（真实配置里那份；
            # 测试里 real_cfg 不带 token 就不发头，测试桩也不校验）
            tok = ''
            try:
                if isinstance(self.real_cfg, dict):
                    tok = str(self.real_cfg.get('http_token') or '').strip()
            except Exception:
                tok = ''
            if tok:
                headers['X-Doro-Token'] = tok
            req = urllib.request.Request(
                'http://127.0.0.1:%d/' % int(port), data=data,
                headers=headers)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                r.read()
            return ''
        except Exception as e:
            return str(e)[:120]

    def intact(self):
        if self.real_cfg is None:
            return True
        return fingerprint(self.real_cfg) == self.before

    def stop(self):
        try:
            self.site.stop()
        except Exception:
            pass


DEMO_MENU_LABEL = '🎬 一键演示（真靶场·手动推进）'
DEMO_STOP_LABEL = '⏹ 结束演示（恢复原状）'
