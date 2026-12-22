# -*- coding: utf-8 -*-
"""mcp_bridge.py —— 把 WorkBuddy 的 MCP 工具调用转发给 Doro 桌宠。

零第三方依赖、纯标准库；MCP over stdio（每行一个 JSON-RPC 2.0 消息）。
桌宠侧仍是原来那个 127.0.0.1:18777 本地 HTTP 服务，本脚本只做翻译：

    WorkBuddy  <--stdio / JSON-RPC-->  mcp_bridge  <--HTTP-->  DoroPet.exe

安全边界（与 task_agent.py 一致）：
- 只提供只读工具 + 一个明确标注的演示告警推送；
- 不写配置、不读 API Key、不碰站点记忆、不结束进程、不模拟键鼠；
- 只连本机回环；端口可用 DOROPET_ALERT_PORT 覆盖（仅用于自动化测试）。
"""
import json
import os
import sys
import time
import urllib.parse
import urllib.request

PORT = int(os.environ.get('DOROPET_ALERT_PORT', '18777') or 18777)
BASE = 'http://127.0.0.1:%d' % PORT
SERVER_INFO = {'name': 'doro-pet', 'version': '1.0.0'}
FALLBACK_PROTOCOL = '2024-11-05'

OFFLINE_HINT = '桌宠未启动，或 18777 端口被别的实例占用。请先双击 DoroPet.exe。'
OLD_EXE_HINT = ('当前运行的桌宠 exe 是旧版，未内置 /status、/settings；'
                '本结果由 MCP 桥接层本地只读提供。要读桌宠进程内状态，'
                '需从源码启动 doro_pet.py 或重新打包替换 exe。')

# 与 doro_pet.py 的 _MCP_PUBLIC_KEYS 保持一致：降级读配置时只取这些键
_PUBLIC_KEYS = (
    'version', 'alert_port', 'pet_scale', 'bubble_scale', 'chat_font',
    'mute_all', 'appearance', 'start_minimized', 'site_learn_enabled',
    'site_soft_hint', 'sys_guard_enabled', 'sys_watch_cpu', 'sys_watch_proc',
    'sys_watch_net', 'sys_cpu_pct', 'sys_proc_cpu_pct', 'sys_net_kbps',
    'upd_enabled', 'upd_check_on_start', 'proactive_enabled',
)

TOOLS = [
    {
        'name': 'doro_ping',
        'description': '检查 Doro 桌宠是否在线（探活 127.0.0.1:18777）。',
        'inputSchema': {'type': 'object', 'properties': {}},
    },
    {
        'name': 'doro_status',
        'description': '读取桌宠运行快照：版本、CPU/内存/流量/进程数、主机监控开关、是否已配大模型。只读。',
        'inputSchema': {'type': 'object', 'properties': {}},
    },
    {
        'name': 'doro_settings',
        'description': '读取桌宠的脱敏设置白名单（外观、阈值、开关等）。不含 API Key、端点、站点记忆内容。只读。',
        'inputSchema': {'type': 'object', 'properties': {}},
    },
    {
        'name': 'doro_site_decision',
        'description': '查询桌宠对某个域名是否记住过「继续访问」等站点决策。只读。',
        'inputSchema': {
            'type': 'object',
            'properties': {'host': {'type': 'string', 'description': '域名，例如 example.com'}},
            'required': ['host'],
        },
    },
    {
        'name': 'doro_semantic_audit',
        'description': '把一段可疑文本交给桌宠配置的大模型做注入意图复核（规则盲区补位）。未配 Key 时返回未启用。',
        'inputSchema': {
            'type': 'object',
            'properties': {'text': {'type': 'string', 'description': '待复核的可疑片段'}},
            'required': ['text'],
        },
    },
    {
        'name': 'doro_demo_alert',
        'description': '向桌宠推送一条演示告警，弹出真实告警卡。payload 带 demo 标记，不会读写站点记忆。仅用于演示联动。',
        'inputSchema': {
            'type': 'object',
            'properties': {
                'url': {'type': 'string', 'description': '演示页面地址，可留空用默认 XSS 靶场地址'},
                'score': {'type': 'integer', 'description': '风险分 0-100，默认 75'},
                'detail': {'type': 'string', 'description': '告警说明，默认写 WorkBuddy MCP 演示告警'},
            },
        },
    },
]


def _http_token():
    """读配置里的本机 HTTP 共享令牌；配置还没生成（旧版/首次）时返回空串。

    只读 http_token 一个键，不碰 API Key；旧版 exe 不校验它，多带一个头也无害。
    """
    try:
        with open(_config_path(), 'r', encoding='utf-8') as f:
            return str(json.load(f).get('http_token') or '').strip()
    except Exception:
        return ''


def _http(method, path, payload=None, timeout=6):
    """调桌宠本地 HTTP；非 JSON 响应原样放进 raw 字段，便于识别旧版 exe。"""
    data = None
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode('utf-8')
    headers = {'Content-Type': 'application/json'} if data else {}
    tok = _http_token()
    if tok:
        headers['X-Doro-Token'] = tok
    req = urllib.request.Request(
        BASE + path, data=data, method=method, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read().decode('utf-8', 'ignore')
    try:
        return json.loads(raw)
    except Exception:
        return {'raw': raw}


def _guard(callable_fn):
    try:
        return callable_fn()
    except Exception as e:
        return {'ok': False, 'error': str(e)[:200], 'hint': OFFLINE_HINT}


def _need_upgrade(reply):
    """旧版 exe 的 do_GET 对未知路径一律返回 doro-alive 纯文本。"""
    return isinstance(reply, dict) and 'raw' in reply and 'doro-alive' in str(reply.get('raw', ''))


def _config_path():
    base = (os.environ.get('DOROPET_CONFIG_DIR') or os.environ.get('APPDATA')
            or os.path.expanduser('~'))
    return os.path.join(base, 'DoroPet', 'config.json')


def _local_settings():
    """旧 exe 无 /settings 时，桥接层只读配置白名单；不解密、不输出任何 Key。"""
    try:
        with open(_config_path(), 'r', encoding='utf-8') as f:
            cfg = json.load(f)
        return {
            'ok': True, 'source': 'bridge-local',
            'settings': {k: cfg[k] for k in _PUBLIC_KEYS if k in cfg},
            'site_memory_hosts': len(cfg.get('site_memory') or {}),
            'note': '只读白名单；不含 API Key、服务端点、站点记忆内容',
            'hint': OLD_EXE_HINT,
        }
    except Exception as e:
        return {'ok': False, 'error': str(e)[:160], 'hint': OLD_EXE_HINT}


def _local_status():
    """旧 exe 无 /status 时，桥接层本地采样系统摘要（只读）。"""
    out = {'ok': True, 'source': 'bridge-local', 'online': True,
           'ts': time.time(), 'alert_port': PORT, 'hint': OLD_EXE_HINT}
    try:
        import psutil
        net = psutil.net_io_counters()
        out.update({
            'cpu_pct': float(psutil.cpu_percent(interval=None)),
            'mem_pct': float(psutil.virtual_memory().percent),
            'net_sent_mb': round(net.bytes_sent / 1048576, 1),
            'net_recv_mb': round(net.bytes_recv / 1048576, 1),
            'procs': len(psutil.pids()),
        })
    except Exception:
        out['psutil'] = False
    return out


def call_tool(name, args):
    args = args or {}
    if name == 'doro_ping':
        reply = _guard(lambda: _http('GET', '/ping'))
        if 'error' in reply:
            return reply
        return {'ok': True, 'online': True, 'raw': reply.get('raw', ''),
                'endpoint': BASE}

    if name == 'doro_status':
        reply = _guard(lambda: _http('GET', '/status'))
        if 'error' in reply:
            return reply
        if _need_upgrade(reply):
            return _local_status()
        reply['ok'] = True
        reply['source'] = 'pet-http'
        return reply

    if name == 'doro_settings':
        reply = _guard(lambda: _http('GET', '/settings'))
        if 'error' in reply:
            return reply
        if _need_upgrade(reply):
            return _local_settings()
        reply['ok'] = True
        reply['source'] = 'pet-http'
        return reply

    if name == 'doro_site_decision':
        host = str(args.get('host') or '').strip()
        if not host:
            return {'ok': False, 'error': 'host 不能为空'}
        path = '/site-decision?host=' + urllib.parse.quote(host, safe='')
        reply = _guard(lambda: _http('GET', path))
        if 'error' in reply:
            return reply
        reply['ok'] = True
        return reply

    if name == 'doro_semantic_audit':
        text = str(args.get('text') or '')
        if not text:
            return {'ok': False, 'error': 'text 不能为空'}
        reply = _guard(lambda: _http('POST', '/audit', {'text': text}, timeout=20))
        if 'error' in reply:
            return reply
        reply['ok'] = True
        return reply

    if name == 'doro_demo_alert':
        try:
            score = max(0, min(100, int(args.get('score') if args.get('score') is not None else 75)))
        except Exception:
            score = 75
        payload = {
            'url': str(args.get('url') or
                       'http://127.0.0.1:8899/xss?q=<script>alert(document.cookie)</script>'),
            'level': 'high' if score >= 55 else 'medium',
            'score': score,
            'findings': [{'key': 'MCP_DEMO', 'weight': score,
                          'detail': str(args.get('detail') or 'WorkBuddy MCP 演示告警')}],
            'ts': int(time.time() * 1000),
            'source': 'workbuddy-mcp',
            'demo': True,
        }
        reply = _guard(lambda: _http('POST', '/alert', payload))
        if 'error' in reply:
            return reply
        return {'ok': True, 'pushed': payload, 'note': '已走真实 18777 告警链路；demo 标记保证不写站点记忆'}

    return {'ok': False, 'error': '未知工具: %s' % name}


def handle(msg):
    """返回响应 dict；通知类消息（无 id）返回 None，不回包。"""
    if not isinstance(msg, dict):
        return None
    method = msg.get('method')
    msg_id = msg.get('id')
    params = msg.get('params') or {}

    if method == 'initialize':
        return {'jsonrpc': '2.0', 'id': msg_id, 'result': {
            'protocolVersion': params.get('protocolVersion') or FALLBACK_PROTOCOL,
            'capabilities': {'tools': {'listChanged': False}},
            'serverInfo': SERVER_INFO,
        }}
    if method in ('notifications/initialized', 'notifications/cancelled'):
        return None
    if method == 'ping':
        return {'jsonrpc': '2.0', 'id': msg_id, 'result': {}}
    if method == 'tools/list':
        return {'jsonrpc': '2.0', 'id': msg_id, 'result': {'tools': TOOLS}}
    if method == 'resources/list':
        return {'jsonrpc': '2.0', 'id': msg_id, 'result': {'resources': []}}
    if method == 'prompts/list':
        return {'jsonrpc': '2.0', 'id': msg_id, 'result': {'prompts': []}}
    if method == 'tools/call':
        tname = params.get('name') or ''
        result = call_tool(tname, params.get('arguments'))
        text = json.dumps(result, ensure_ascii=False, indent=2)
        return {'jsonrpc': '2.0', 'id': msg_id, 'result': {
            'content': [{'type': 'text', 'text': text}],
            'isError': not bool(result.get('ok')),
        }}
    if msg_id is None:
        return None
    return {'jsonrpc': '2.0', 'id': msg_id,
            'error': {'code': -32601, 'message': 'Method not found: %s' % method}}


def main():
    try:
        sys.stdin.reconfigure(encoding='utf-8')
        sys.stdout.reconfigure(encoding='utf-8')
    except Exception:
        pass
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except Exception:
            continue
        try:
            resp = handle(msg)
        except Exception as e:
            resp = {'jsonrpc': '2.0', 'id': msg.get('id'),
                    'error': {'code': -32603, 'message': str(e)[:200]}}
        if resp is not None:
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + '\n')
            sys.stdout.flush()


if __name__ == '__main__':
    main()
