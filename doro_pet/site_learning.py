# -*- coding: utf-8 -*-
"""站点学习：拖拽 / 粘贴网址 → 风险识别 → 记住用户选择 → 后续告警降级为小窗。

设计要点
- 纯逻辑模块：不 import PyQt5，可以直接在命令行做单元测试
  （用户机器无法模拟鼠标 / 键盘输入，GUI 自动化不可行）。
- 不联网抓页面：只分析 URL 字符串本身；AI 也只收到 URL 与（可选）插件 findings，
  不上传页面正文，也不会因为站点反爬 / 超时卡住桌宠。
- 记忆粒度按 host（域名），不按完整 URL，避免带随机参数的同一个站点记成一堆。
- 记过「继续访问」的站点：后续来自插件的 high 告警降级为轻量小窗提示；
  记过「不再访问」或没记过的站点：仍弹完整告警卡。
"""
import re
import time
from urllib.parse import urlparse, unquote

import config_manager as cm
import llm_client

RISK_ORDER = {'unknown': -1, 'low': 0, 'medium': 1, 'high': 2}
RISK_CN = {'high': '高风险', 'medium': '需留意', 'low': '低风险', 'unknown': '无法识别'}
DECISION_CN = {'continue': '继续访问（小窗提示）', 'avoid': '不再访问（完整告警）'}

SUSPECT_TLD = ('.tk', '.ml', '.ga', '.cf', '.gq', '.top', '.xyz', '.click',
               '.download', '.zip', '.mov', '.review', '.country', '.stream')
SHORTENERS = ('bit.ly', 't.cn', 's.id', 'is.gd', 'tinyurl.com', 'goo.gl',
              'ow.ly', 'cutt.ly', 'url.cn', 'dwz.cn')
# 关键词 -> 官方域名后缀；域名里出现关键词但不是官方域，视为仿冒
BRANDS = {
    'paypal': 'paypal.com', 'alipay': 'alipay.com', 'taobao': 'taobao.com',
    'tmall': 'tmall.com', 'icbc': 'icbc.com.cn', 'apple': 'apple.com',
    'microsoft': 'microsoft.com', 'google': 'google.com', 'weixin': 'qq.com',
    'qq': 'qq.com', 'jd': 'jd.com', 'amazon': 'amazon.com',
}
_IP = re.compile(r'^\d{1,3}(?:\.\d{1,3}){3}$')
# 允许空格与单引号（注入载荷常带 "' or 1=1"），但不允许换行与尖括号
_URL = re.compile(r'(?:https?://|www\.)[^\r\n<>"）)\]】]+', re.I)
_CJK = re.compile(r'[\u4e00-\u9fff\u3000-\u303f\uff00-\uffef]')
# 常见同形字替换：paypa1 / g00gle / micro5oft 这类仿冒域名
_HOMO = str.maketrans({'1': 'l', '0': 'o', '3': 'e', '5': 's', '@': 'a', '$': 's'})
_INJECT = re.compile(
    r"(?:%3c|<)\s*script|javascript\s*:|on(?:error|load|click)\s*=|"
    r"union\s+(?:all\s+)?select|\bor\s+1\s*=\s*1|'\s*or\s*'|"
    r";\s*(?:cat|ls|whoami|id|ping|dir)\b|%27|%20or%20|\.\./", re.I)

_last_save = [0.0]


def extract_url(text):
    """从拖入 / 粘贴的任意文本里提取第一个网址。

    兼容：浏览器地址栏拖出的 text/uri-list、纯文本 URL、.url 快捷方式内容、
    以及「看看这个 https://...」这类夹带文字的剪贴板内容。
    """
    if not text:
        return ''
    t = str(text).strip()
    m = _URL.search(t)
    if m:
        cand = m.group(0)
        # 中文 / 全角字符属于自然语言，URL 到它为止（处理「看看这个 https://x 挺好」）
        cjk = _CJK.search(cand)
        if cjk:
            cand = cand[:cjk.start()]
    else:
        parts = t.split()
        if not parts:
            return ''
        cand = parts[0]
    cand = cand.strip().strip('"\'<>,;）)】]')
    if cand.lower().startswith('www.'):
        cand = 'https://' + cand
    if not re.match(r'^[a-zA-Z][a-zA-Z0-9+.-]*://', cand):
        if re.match(r'^[\w-]+(?:\.[\w-]+)+(?:[/:?#]|$)', cand):
            cand = 'https://' + cand
        else:
            return ''
    return cand[:2000]


def host_of(url):
    """规范化域名（小写、去末尾点、去端口、去 www. 不动 —— 保留原始 host）"""
    u = extract_url(url)
    if not u:
        return ''
    try:
        return (urlparse(u).hostname or '').lower().rstrip('.')
    except Exception:
        return ''


def local_rules(url):
    """本地规则识别。返回统一结构，source 恒为 local。"""
    u = extract_url(url)
    if not u:
        return {'risk': 'unknown', 'label': '没识别到网址',
                'reasons': ['拖入的内容里没有找到 http(s) 网址'],
                'advice': '请拖浏览器地址栏的链接，或复制网址后从托盘菜单分析',
                'source': 'local', 'url': '', 'host': ''}
    try:
        p = urlparse(u)
    except Exception:
        return {'risk': 'unknown', 'label': '网址无法解析',
                'reasons': ['URL 格式不合法'], 'advice': '换一个完整网址再试',
                'source': 'local', 'url': u, 'host': ''}
    h = (p.hostname or '').lower().rstrip('.')
    scheme = (p.scheme or '').lower()
    netloc = p.netloc or ''
    # 注入特征同时查「拖入的原始文本」与「规范化后的 URL」：
    # 前者能留住含空格 / 单引号的载荷，后者覆盖百分号编码形式
    raw = unquote(str(url)) + ' ' + unquote(u)
    reasons = []
    risk = 'low'

    def bump(lv):
        nonlocal risk
        if RISK_ORDER.get(lv, 0) > RISK_ORDER.get(risk, 0):
            risk = lv

    # 本机 / 内网：本组 DVWA 靶场就属于这一类，不该被判成恶意
    if (h in ('localhost', '127.0.0.1', '::1')
            or h.startswith('192.168.') or h.startswith('10.')
            or re.match(r'^172\.(1[6-9]|2\d|3[01])\.', h)):
        return {'risk': 'low', 'label': '本机 / 内网地址',
                'reasons': ['指向本机或内网，不经过公网'],
                'advice': '这是本地服务；本组实验靶场也属于这一类。',
                'source': 'local', 'url': u, 'host': h}

    if not h or '.' not in h:
        bump('medium'); reasons.append('域名看起来不完整')
    if _IP.match(h or ''):
        bump('medium'); reasons.append('直接用 IP 访问，绕开域名身份')
    if 'xn--' in netloc.lower() or any(ord(c) > 127 for c in netloc):
        bump('medium'); reasons.append('含 punycode / 非 ASCII 域名，需防同形字')
    if p.username or '@' in netloc:
        bump('high'); reasons.append('带 userinfo @ 混淆，真实域名在 @ 之后')
    tld = ('.' + h.rsplit('.', 1)[-1]) if (h and '.' in h) else ''
    if tld in SUSPECT_TLD:
        bump('medium'); reasons.append('顶级域 ' + tld + ' 常被滥用')
    norm = h.translate(_HOMO)
    for kw, official in BRANDS.items():
        if kw in norm and not (h == official or h.endswith('.' + official)):
            bump('high'); reasons.append('域名含品牌词「%s」但并非官方域（含同形字替换）' % kw)
            break
    if h in SHORTENERS:
        bump('medium'); reasons.append('短链服务，无法从网址判断最终落地页')
    if _INJECT.search(raw):
        bump('high'); reasons.append('URL 参数含注入 / 脚本特征')
    if scheme == 'http':
        bump('medium'); reasons.append('http 明文传输，账号密码可能被窃听')
    if len(u) > 220 or '%25' in u or '%2525' in u:
        bump('medium'); reasons.append('URL 过长或存在多层编码')
    try:
        port = p.port
    except Exception:
        port = None
    if port and port not in (80, 443, 8080, 8443):
        reasons.append('使用非标准端口 %s' % port)

    if risk == 'high':
        label = '疑似恶意 / 注入特征'
        advice = '不建议访问；若确需打开，先核对域名与来源。'
    elif risk == 'medium':
        label = '存在可疑特征'
        advice = '先核对域名拼写，不要在页面里输入账号或密码。'
    else:
        label = '暂无明显风险'
        advice = '可以正常访问；仍建议留意页面上的登录与支付请求。'
    if not reasons:
        reasons = ['未发现明显可疑特征（仅基于网址字符串判断）']
    return {'risk': risk, 'label': label, 'reasons': reasons[:4],
            'advice': advice, 'source': 'local', 'url': u, 'host': h}


def analyze_site(cfg, url, findings=None):
    """站点分析统一入口：配了 API 用大模型，否则 / 失败时回落本地规则。

    返回结构里 source 只能是 'llm' 或 'local'；UI 必须如实显示来源，
    不能把本地规则的结果说成 AI 判断。
    """
    local = local_rules(url)
    if not cfg.get('site_learn_enabled', True):
        local['disabled'] = True
        return local
    if cfg.get('site_use_llm', True) and llm_client.configured(cfg):
        ai = llm_client.site_audit(cfg, local['url'], findings)
        if ai:
            ai.update({'source': 'llm', 'url': local['url'],
                       'host': local['host'], 'local_backup': local})
            return ai
        local['llm_failed'] = True
    return local


# ---------------------------------------------------------------- 记忆
def memory(cfg):
    m = cfg.get('site_memory')
    if not isinstance(m, dict):
        m = {}
        cfg['site_memory'] = m
    return m


def _save(cfg, force=False):
    now = time.time()
    if not force and now - _last_save[0] < 5:
        return
    _last_save[0] = now
    try:
        cm.save_config(cfg)
    except Exception:
        pass


def remember(cfg, url, decision, analysis):
    """记住用户对某域名的选择。decision: 'continue' | 'avoid'"""
    h = host_of(url) or (analysis or {}).get('host', '')
    if not h:
        return False
    a = analysis or {}
    e = memory(cfg).get(h) or {}
    memory(cfg)[h] = {
        'host': h,
        'decision': 'continue' if decision == 'continue' else 'avoid',
        'risk': a.get('risk', 'unknown'),
        'label': a.get('label', ''),
        'reason': '；'.join(a.get('reasons', [])[:2]),
        'source': a.get('source', 'local'),
        'ts': time.strftime('%Y-%m-%d %H:%M'),
        'hits': int(e.get('hits', 0) or 0),
        'url': a.get('url') or extract_url(url),
    }
    _save(cfg, force=True)
    return True


def decision_for(cfg, url):
    """返回该域名的历史选择：'continue' / 'avoid' / None"""
    if not cfg.get('site_learn_enabled', True):
        return None
    h = host_of(url)
    if not h:
        return None
    return (memory(cfg).get(h) or {}).get('decision')


def soft_mode(cfg, url):
    """本次告警是否应降级为轻量小窗提示"""
    return bool(cfg.get('site_learn_enabled', True)
                and cfg.get('site_soft_hint', True)
                and decision_for(cfg, url) == 'continue')


def note_hit(cfg, url):
    """每收到一次该站点告警就累计一次，作为「学习」数据；写盘做 5 秒节流"""
    h = host_of(url)
    e = memory(cfg).get(h)
    if not e:
        return
    e['hits'] = int(e.get('hits', 0) or 0) + 1
    e['last_seen'] = time.strftime('%Y-%m-%d %H:%M')
    _save(cfg)


def forget(cfg, host):
    if host in memory(cfg):
        del memory(cfg)[host]
        _save(cfg, force=True)
        return True
    return False


def clear(cfg):
    n = len(memory(cfg))
    cfg['site_memory'] = {}
    _save(cfg, force=True)
    return n


def set_decision(cfg, host, decision):
    e = memory(cfg).get(host)
    if not e:
        return False
    e['decision'] = 'continue' if decision == 'continue' else 'avoid'
    e['ts'] = time.strftime('%Y-%m-%d %H:%M')
    _save(cfg, force=True)
    return True


def rows(cfg):
    """给设置中心用：[(host, 决策, 风险, 类别, 时间, 命中次数), ...]"""
    out = []
    for h, e in sorted(memory(cfg).items(),
                       key=lambda kv: str(kv[1].get('ts', '')), reverse=True):
        out.append((h,
                    DECISION_CN.get(e.get('decision'), '—'),
                    RISK_CN.get(e.get('risk'), '—'),
                    e.get('label', ''),
                    e.get('ts', ''),
                    int(e.get('hits', 0) or 0)))
    return out
