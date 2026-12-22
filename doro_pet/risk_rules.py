# -*- coding: utf-8 -*-
"""本地风险规则引擎 —— 与 extension/rules.js 逐条等价的 Python 实现。

为什么要有这份：
一键演示要给出「真实分数」，不能写死 75/95。演示时由本模块抓取靶场真实
页面 HTML，按与浏览器插件完全相同的规则加权打分，再把结果 POST 到桌宠的
127.0.0.1:18777，从而弹出真实的告警卡（而不是演示专用的假卡片）。

规则权重与 extension/rules.js 保持一致，改动时两边必须同步。
"""
import re
import urllib.parse

W = {
    'REFLECT_ACTIVE': 60,
    'REFLECT_PLAIN': 15,
    'INLINE_SCRIPT': 15,
    'EVENT_HANDLER': 15,
    'JS_URI': 15,
    'SQL_ERROR': 35,
    'CMD_ECHO': 35,
    'VGG_MALICIOUS': 20,
    'INSECURE_PWD': 10,
}

# 分级阈值与插件 content.js 的 levelOf() 一致：≥55 高风险（整页拦截）、
# ≥30 中风险（顶部警示条）、>0 低风险（仅记录）。
LEVEL_HIGH = 55
LEVEL_MEDIUM = 30

_ACTIVE_PAYLOAD = [re.compile(p, re.I) for p in (
    r'<script',
    r'\bon(error|load|click|mouseover|focus|toggle)\s*=',
    r'javascript\s*:',
    r"\b(?:or|and)\b\s*['\"]?\s*\d+\s*['\"]?\s*=\s*['\"]?\s*\d+",
    r'union\s+(?:all\s+)?select',
    r';\s*(?:whoami|ls|cat|id|dir|ping)\b',
    r'&&\s*(?:whoami|ls|cat|id|dir|ping)\b',
    r'\|\s*(?:whoami|ls|cat|id|dir|ping)\b',
    r'\|\|\s*(?:whoami|ls|cat|id|dir|ping)\b',
    r'`[^`]*\b(?:whoami|id|cat)\b',
)]

_SQL_ERRORS = [re.compile(p, re.I) for p in (
    r'you have an error in your sql syntax',
    r'warning:.*\bmysql_',
    r'unclosed quotation mark',
    r'sqlite3?::query\(\)|sqlstate',
    r'ora-\d{5}',
    r'postgresql.*error',
)]

_CMD_ECHO = [re.compile(p, re.I) for p in (
    r'\buid=\d+\(.*?\)\s+gid=\d+',
    r'\bPING\s+\S+\s*\(\d+\.\d+\.\d+\.\d+\)',
    r'nt\s*authority\\system',
    r'C:\\Users\\[^\s<]+',
)]

_BENIGN = re.compile(r'^[a-zA-Z0-9_\-\u4e00-\u9fa5]+$')
_INLINE_SUSPICIOUS = re.compile(
    r'alert\s*\(|document\.cookie|atob\s*\(|String\.fromCharCode|<script|on(error|load)\s*=',
    re.I)
_HANDLER_SUSPICIOUS = re.compile(
    r'alert\s*\(|eval\s*\(|document\.(cookie|write)|location\.href\s*=|'
    r'window\.location|String\.fromCharCode|atob\s*\(|fetch\s*\(', re.I)


def _strip_quotes(s):
    return re.sub(r'["\']', '', s or '')


def findings(html, url, vgg_hit=None):
    """返回与 rules.js findings() 结构一致的列表 [{key, weight, detail}]"""
    out = []

    def push(key, detail):
        out.append({'key': key, 'weight': W[key], 'detail': detail})

    html = html or ''
    norm_html = _strip_quotes(html)

    # 1. 反射检测：URL 参数是否未编码回显
    try:
        query = urllib.parse.urlsplit(url).query
        if query and len(query) > 1:
            for k, v in urllib.parse.parse_qsl(query, keep_blank_values=True):
                if not v or len(v) < 2:
                    continue
                if _strip_quotes(v) in norm_html:
                    active = any(p.search(v) for p in _ACTIVE_PAYLOAD)
                    benign = bool(_BENIGN.match(v))
                    if active:
                        push('REFLECT_ACTIVE',
                             '参数 %s=%s（含活动载荷） 未编码回显' % (k, v[:60]))
                    elif not benign:
                        push('REFLECT_PLAIN', '参数 %s=%s 未编码回显' % (k, v[:60]))
    except Exception:
        pass

    # 2. 内联脚本（只算短小且含危险调用的，避免正常站点误报）
    scripts = re.findall(r'<script\b[^>]*>[\s\S]{0,4000}?</script>', html, re.I)
    inline = [s for s in scripts if not re.search(r'\bsrc\s*=', s, re.I)]
    bad_inline = [s for s in inline if len(s) < 600 and _INLINE_SUSPICIOUS.search(s)]
    if bad_inline:
        push('INLINE_SCRIPT', '发现 %d 段含载荷特征的内联脚本' % len(bad_inline))

    # 3. 事件句柄
    handlers = [h for h in re.findall(
        r'\son(error|load|click|mouseover|focus|toggle)\s*=\s*("[^"]*"|\'[^\']*\'|\S+)',
        html, re.I) if _HANDLER_SUSPICIOUS.search(''.join(h) if isinstance(h, tuple) else h)]
    if handlers:
        push('EVENT_HANDLER', '发现 %d 处含危险调用的内联事件句柄' % len(handlers))

    # 4. javascript: 伪协议（排除 void(0) 占位）
    jsuri = [h for h in re.findall(
        r'(?:href|src)\s*=\s*["\']?\s*javascript\s*:\s*[^"\'>\s]{0,120}', html, re.I)
        if not re.search(r'javascript\s*:\s*(?:void\s*\(\s*0?\s*\)|;|#|0)\s*["\']?$', h, re.I)]
    if jsuri:
        push('JS_URI', '发现 %d 处 javascript: 伪协议链接' % len(jsuri))

    # 5. SQL 报错
    for p in _SQL_ERRORS:
        m = p.search(html)
        if m:
            push('SQL_ERROR', '数据库报错信息回显：%s' % m.group(0)[:50])
            break

    # 6. 命令回显
    for p in _CMD_ECHO:
        m = p.search(html)
        if m:
            push('CMD_ECHO', '疑似命令执行结果回显：%s' % m.group(0)[:50])
            break

    # 7. VGG 分类器
    if vgg_hit and vgg_hit.get('hit'):
        push('VGG_MALICIOUS',
             'VGG 载荷分类器判定恶意（置信度 %.1f%%，样本：%s）'
             % (float(vgg_hit.get('prob') or 0) * 100, str(vgg_hit.get('sample') or '')[:40]))

    # 8. http 明文 + 密码框
    if re.match(r'^http://', url or '', re.I) and re.search(
            r'type\s*=\s*["\']?password', html, re.I):
        push('INSECURE_PWD', 'HTTP 明文传输页面包含密码输入框')

    return out


def score(items):
    """总分封顶 100，避免出现 180/100"""
    return min(100, sum(int(x.get('weight') or 0) for x in items or []))


def level_of(total):
    if total >= LEVEL_HIGH:
        return 'high'
    if total >= LEVEL_MEDIUM:
        return 'medium'
    if total > 0:
        return 'low'
    return 'none'


def build_alert(url, html, vgg_hit=None):
    """抓到的页面 -> 桌宠 /alert 接口的 payload（与浏览器插件同构）"""
    items = findings(html, url, vgg_hit)
    total = score(items)
    return {
        'url': url,
        'score': total,
        'level': level_of(total),
        'findings': items,
        'source': 'demo-rule-engine',
        'demo': True,          # 让桌宠跳过站点记忆读写，演示不污染真实记忆
    }
