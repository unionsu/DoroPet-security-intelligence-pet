# -*- coding: utf-8 -*-
"""模型接入层：一套 OpenAI 兼容协议接住主流大模型 / 本地模型 / 自定义网关

凡是提供 /chat/completions（或兼容其请求体）的服务都能接：
DeepSeek、OpenAI、MiniMax、通义千问、智谱、Kimi、硅基流动、Ollama、LM Studio，
以及 WorkBuddy 之类平台提供的 OpenAI 兼容端点（用「自定义」填 Base URL 即可）。
"""
import json
import re
import time

import config_manager

# id -> (显示名, Base URL, 默认模型, 是否必须 Key, 备注, 申请地址)
PROVIDERS = {
    # 发布版默认项：空白占位，不指向任何具体服务商，也不含任何人的账号信息
    'none': (
        '— 请选择服务商（也可跳过）—',
        '', '', False,
        '安装包不预置任何 API：选一家并贴上你自己的 Key，或直接跳过，基础防护照常工作', ''),
    'minimax': (
        'MiniMax 稀宇科技',
        'https://api.minimax.cn/v1/chat/completions',
        'MiniMax-M3.1-Flash', True,
        '2026-11 起官方停用旧模型名；国内 Key 用 api.minimax.cn，国际 Key 用 api.minimax.io',
        'https://platform.minimax.cn'),
    'deepseek': (
        'DeepSeek 深度求索',
        'https://api.deepseek.com/v1/chat/completions',
        'deepseek-chat', True, '中文效果好、价格低', 'https://platform.deepseek.com/api_keys'),
    'qwen': (
        '通义千问（阿里云百炼）',
        'https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions',
        'qwen-plus', True, '使用 OpenAI 兼容模式', 'https://bailian.console.aliyun.com'),
    'zhipu': (
        '智谱 GLM',
        'https://open.bigmodel.cn/api/paas/v4/chat/completions',
        'glm-4-flash', True, '有免费模型可用', 'https://bigmodel.cn/usercenter/apikeys'),
    'kimi': (
        'Moonshot / Kimi',
        'https://api.moonshot.cn/v1/chat/completions',
        'moonshot-v1-8k', True, '', 'https://platform.moonshot.cn/console/api-keys'),
    'openai': (
        'OpenAI',
        'https://api.openai.com/v1/chat/completions',
        'gpt-4o-mini', True, '国内网络通常无法直连', 'https://platform.openai.com/api-keys'),
    'siliconflow': (
        '硅基流动 SiliconFlow',
        'https://api.siliconflow.cn/v1/chat/completions',
        'Qwen/Qwen2.5-7B-Instruct', True, '国内可直连，模型多', 'https://cloud.siliconflow.cn/account/ak'),
    'ollama': (
        'Ollama（本机离线模型）',
        'http://127.0.0.1:11434/v1/chat/completions',
        'qwen2.5:3b', False, '完全离线、不花钱；需先装 Ollama 并拉模型', 'https://ollama.com'),
    'lmstudio': (
        'LM Studio（本机）',
        'http://127.0.0.1:1234/v1/chat/completions',
        'local-model', False, '需在 LM Studio 里开启 Local Server', 'https://lmstudio.ai'),
    'custom': (
        'WorkBuddy / 自定义兼容网关',
        '', '', False,
        '填平台提供的 OpenAI 兼容 Base URL 与模型名；内网模型、企业网关同理', ''),
}

PROVIDER_ORDER = ['none', 'deepseek', 'qwen', 'zhipu', 'minimax', 'kimi',
                  'siliconflow', 'openai', 'ollama', 'lmstudio', 'custom']


def provider_info(pid):
    return PROVIDERS.get(pid or 'none', PROVIDERS['none'])


def is_local(url):
    u = (url or '').lower()
    return '127.0.0.1' in u or 'localhost' in u or '[::1]' in u


def configured(cfg):
    """是否具备调用条件（本地模型不要求 Key）"""
    return bool((cfg.get('base_url') or '').strip()
                and (cfg.get('model') or '').strip()
                and (is_local(cfg.get('base_url')) or bool(config_manager.get_key(cfg))))


def _friendly_error(status, body, url):
    snippet = (body or '')[:180].replace('\n', ' ')
    low = snippet.lower()
    # 服务商下线了旧模型名（MiniMax 2026-11 退役 Text-01 / abab / M1 / M2.x）。
    # 这类错误是 400/404 + "no longer available"(2069) 或 "model is not exist"(2022)，
    # 并不是 Base URL 填错，必须单独识别，否则会把用户引去改地址而永远修不好。
    if status in (400, 404) and any(k in low for k in (
            'no longer available', 'model is not exist', 'model not found',
            'invalid model', '2069', '2022')):
        return (f'模型名已失效（HTTP {status}）：服务商下线了旧模型。'
                f'MiniMax 请在「设置 → 模型服务」把模型名改成 MiniMax-M3.1-Flash。{snippet}')
    if status in (401, 403):
        return f'鉴权失败（HTTP {status}）：API Key 不对或没权限。{snippet}'
    if status == 404:
        return f'接口不存在（HTTP 404）：Base URL 可能填错，需以 /chat/completions 结尾。{snippet}'
    if status == 429:
        return f'请求太频繁或额度用尽（HTTP 429）。{snippet}'
    if status >= 500:
        return f'服务端错误（HTTP {status}），稍后重试。{snippet}'
    return f'HTTP {status}：{snippet}'


def _clean_content(text):
    """去掉推理模型塞进正文的 <think>…</think> 思考块。

    MiniMax-M3 等模型会把思考过程直接拼在 content 里（reasoning_content 之外），
    不清洗的话桌宠气泡会显示一大段内部推理。普通模型返回原样，不受影响。
    """
    return re.sub(r'<think>.*?</think>', '', (text or '').strip(),
                  flags=re.S | re.I).strip()


def _post(cfg, messages, timeout=None, temperature=0.7):
    """统一 POST，返回 (content, err)"""
    import requests          # 懒导入：启动时不背 requests 的 1 秒 + 15MB
    url = (cfg.get('base_url') or '').strip()
    model = (cfg.get('model') or '').strip()
    key = config_manager.get_key(cfg)
    if not url or not model:
        return None, '还没填 Base URL 或模型名'
    if not key and not is_local(url):
        return None, '还没填 API Key'
    headers = {'Content-Type': 'application/json'}
    if key:
        headers['Authorization'] = f'Bearer {key}'
    try:
        r = requests.post(
            url, headers=headers,
            json={'model': model, 'messages': messages, 'temperature': temperature},
            timeout=timeout or int(cfg.get('timeout', 30) or 30))
    except requests.exceptions.ConnectTimeout:
        return None, '连接超时：检查网络 / Base URL 是否可达（本地模型确认服务已启动）'
    except requests.exceptions.ConnectionError:
        return None, '连不上服务：检查网络或本机模型服务是否已启动'
    except requests.exceptions.Timeout:
        return None, '请求超时，可在设置里把超时调大'
    except Exception as e:
        return None, f'网络出错：{e}'
    if r.status_code != 200:
        return None, _friendly_error(r.status_code, r.text, url)
    try:
        data = r.json()
    except Exception:
        return None, f'返回不是 JSON：{r.text[:120]}'
    # MiniMax 用 base_resp 报业务错误
    br = data.get('base_resp') or {}
    if br.get('status_code', 0) not in (0, None):
        return None, f"接口报错：{br.get('status_msg', 'unknown')}"
    try:
        out = _clean_content(data['choices'][0]['message']['content'])
        return (out or '(模型只返回了思考过程，没给出答案)'), None
    except Exception:
        # 部分网关返回 choices[0].text 或直接 content
        try:
            return _clean_content(str(data.get('content') or data['choices'][0]['text'])), None
        except Exception:
            return None, f'响应格式无法识别：{str(data)[:160]}'


def chat(cfg, messages):
    """对话；失败返回可读的中文错误文本（不抛异常）"""
    if not configured(cfg):
        return ('（还没配置模型服务：右键托盘图标 → ⚙ 设置 → 模型服务，'
                '选一家服务商贴上 API Key 就能和我聊天啦！）')
    content, err = _post(cfg, messages)
    return content if err is None else f'（{err}）'


def test_connection(cfg):
    """设置面板的「测试连接」：返回 (ok, 说明文字)"""
    t0 = time.time()
    content, err = _post(cfg, [
        {'role': 'system', 'content': '你是一个连通性测试助手，只回复两个字：正常'},
        {'role': 'user', 'content': 'ping'},
    ], timeout=min(20, int(cfg.get('timeout', 30) or 30)), temperature=0)
    dt = time.time() - t0
    if err:
        return False, err
    return True, f'连接成功 · {dt:.1f}s · 模型回复：{(content or "")[:40]}'


AUDIT_SYSTEM = (
    '你是 Web 注入攻击的语义审计器。判断给定文本是否包含 SQL 注入、XSS、命令注入等'
    '注入意图，包括 URL 编码、HTML 实体、Unicode 转义、注释拆分、大小写混写等混淆变形。'
    '只看意图，不看字面是否命中黑名单。只输出一个 JSON 对象，不要解释、不要代码块：'
    '{"label":"malicious或benign","type":"sqli或xss或cmdi或none","reason":"20字内中文理由"}'
)


def semantic_audit(cfg, text):
    """规则盲区的语义复核。返回 dict 或 None（未启用 / 未配置 / 调用失败）"""
    if not cfg.get('enable_llm_audit', True) or not configured(cfg):
        return None
    content, err = _post(cfg, [
        {'role': 'system', 'content': AUDIT_SYSTEM},
        {'role': 'user', 'content': (text or '')[:3000]},
    ], timeout=min(15, int(cfg.get('timeout', 30) or 30)), temperature=0)
    if err or not content:
        return None
    try:
        m = re.search(r'\{[^{}]*\}', content, re.S)
        if not m:
            return None
        d = json.loads(m.group(0))
        return {'label': 'malicious' if str(d.get('label', '')).lower().startswith('mal') else 'benign',
                'type': str(d.get('type', 'none')),
                'reason': str(d.get('reason', ''))[:80]}
    except Exception:
        return None


# ---------------------------------------------------------------- 站点安全分析
SITE_SYSTEM = (
    '你是网址安全分析助手。只根据给定的 URL 字符串（协议、域名、路径、参数）判断风险，'
    '不要假装访问过页面、不要编造页面内容。'
    '判断依据：IP 直连、punycode 或同形字域名、userinfo @ 混淆、可疑顶级域、'
    '仿冒品牌词、超长或多层编码参数、SQL 注入 / XSS / 命令注入特征、javascript: 伪协议、'
    'http 明文传输、短链跳转、非标准端口。'
    '只输出一个 JSON 对象，不要解释、不要代码块：'
    '{"risk":"high或medium或low","label":"10字内中文类别",'
    '"reasons":["20字内中文理由","最多3条"],"advice":"25字内中文建议"}'
)


TASK_SYSTEM = (
    '你是桌面智能体的意图解析器。用户会说一句中文指令，你只负责把它映射到一个已注册工具，'
    '不要执行、不要解释、不要编造工具，也不要输出代码块。'
    '只输出一个 JSON 对象：{"tool":"工具id或chat", "args":{}, "reason":"12字内中文理由"}。'
    '规则：\n'
    '1) tool 必须来自给定的工具清单 id；清单里没有、或用户只是在闲聊/问知识/问安全问题，输出 "chat"。\n'
    '2) 用户请求删文件、关机、改注册表、发消息、关防护、模拟键鼠、读密码等越权动作，输出 "chat"，'
    '由本地安全层拦截，你不要自行放行。\n'
    '3) args 只填清单里能看出的参数，例如 pid / host / on / n / decision / tab，不要猜。\n'
    '4) 不要返回 need_confirm 字段，动作类是否确认由本地策略决定，与你无关。'
)


def task_plan(cfg, text, manifest):
    """把自然语言映射成白名单工具；失败/越界返回 None（调用方回落本地规则）。

    manifest 是 task_agent.manifest() 的输出；只发工具名与说明，不发任何本机数据。
    """
    if not configured(cfg):
        return None
    tools = '；'.join(
        f'{t["id"]}({t["name"]}：{t["desc"]}；例：{(t.get("examples") or [""])[0]})'
        for t in (manifest or []))[:2600]
    content, err = _post(cfg, [
        {'role': 'system', 'content': TASK_SYSTEM},
        {'role': 'user', 'content': '可用工具：' + tools + '\n用户指令：' + (text or '')[:400]},
    ], timeout=min(12, int(cfg.get('timeout', 30) or 30)), temperature=0)
    if err or not content:
        return None
    try:
        m = re.search(r'\{[^{}]*\}', content, re.S)
        if not m:
            return None
        d = json.loads(m.group(0))
        tool = str(d.get('tool') or 'chat').strip()
        args = d.get('args') if isinstance(d.get('args'), dict) else {}
        return {'tool': tool, 'args': args, 'reason': str(d.get('reason', ''))[:40]}
    except Exception:
        return None


def site_audit(cfg, url, findings=None):
    """给「拖拽网址分析」用：返回 {risk,label,reasons,advice} 或 None。

    None 表示未配置 / 调用失败 / 返回无法解析，调用方应回落到本地规则。
    只发送 URL 字符串与（可选）插件 findings，不上传页面正文。
    """
    if not configured(cfg):
        return None
    extra = ''
    if findings:
        txt = '；'.join(str(x) for x in findings[:4])[:400]
        if txt:
            extra = '\n浏览器插件已在该页面检测到：' + txt
    content, err = _post(cfg, [
        {'role': 'system', 'content': SITE_SYSTEM},
        {'role': 'user', 'content': 'URL: ' + (url or '')[:1500] + extra},
    ], timeout=min(15, int(cfg.get('timeout', 30) or 30)), temperature=0)
    if err or not content:
        return None
    try:
        m = re.search(r'\{[^{}]*\}', content, re.S)
        if not m:
            return None
        d = json.loads(m.group(0))
        risk = str(d.get('risk', '')).lower()
        if risk not in ('high', 'medium', 'low'):
            risk = 'low'
        reasons = d.get('reasons') or []
        if isinstance(reasons, str):
            reasons = [reasons]
        reasons = [str(x)[:40] for x in reasons[:3] if str(x).strip()]
        return {'risk': risk,
                'label': str(d.get('label', '无法判断'))[:20],
                'reasons': reasons or ['模型未给出具体理由'],
                'advice': str(d.get('advice', '不确定时不要输入账号或密码'))[:60]}
    except Exception:
        return None
