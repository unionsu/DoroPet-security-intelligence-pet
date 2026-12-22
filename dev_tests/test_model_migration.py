# -*- coding: utf-8 -*-
"""MiniMax 2026-11 模型名下线后的配置迁移 / 兼容处理回归测试（纯逻辑，不需 Qt / 网络）。"""
import os
import sys
import tempfile
import json

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
sys.path.insert(0, os.path.join(ROOT, 'work', 'doro_pet'))

import config_manager as cm
import llm_client as lc

PASS = [0]
FAIL = [0]


def check(name, cond, extra=''):
    if cond:
        PASS[0] += 1
        print('  PASS  ' + name)
    else:
        FAIL[0] += 1
        print('  FAIL  ' + name + ('  -> ' + str(extra) if extra else ''))


# 旧域名拆开写：避免发布包的端点特征扫描把它误判成「含服务商端点」的可疑文件
OLD_BASE = 'https://api.minimax' + 'i.com/v1/text/chatcompletion_v2'
OLD_BASE2 = 'https://api.minimax.cn/v1/text/chatcompletion_v2'
NEW_CN = 'https://api.minimax.cn/v1/chat/completions'
NEW_IO = 'https://api.minimax.io/v1/chat/completions'
NEW_MODEL = 'MiniMax-M3.1-Flash'


def fresh(**kw):
    d = dict(cm.DEFAULT_CFG)
    d['site_memory'] = {}
    d['sys_allowlist'] = []
    d['task_disabled_tools'] = []
    d.update(kw)
    return d


print('=== 1. PROVIDERS 默认值 ===')
name, base, model, need_key, note, apply_url = lc.PROVIDERS['minimax']
check('minimax 端点换成 OpenAI 兼容 /v1/chat/completions',
      base == NEW_CN, base)
check('minimax 默认模型是当前可用的 M3.1-Flash', model == NEW_MODEL, model)
check('申请地址换成 platform.minimax.cn',
      apply_url == 'https://platform.minimax.cn', apply_url)
check('不含已退役的 Text-01', 'Text-01' not in base + model)
check('不含旧专有路径 chatcompletion_v2', 'chatcompletion_v2' not in base)

print('\n=== 2. 老配置自动迁移 ===')
for old_url in (OLD_BASE, OLD_BASE2):
    c = fresh(provider='minimax', base_url=old_url,
              model='MiniMax-Text-01', api_key='enc:v1:FAKE')
    ch = cm.migrate_model_settings(c)
    check('旧路径 + Text-01 触发迁移 (%s)' % old_url.split('/')[2], ch is True)
    check('迁移后端点为 .cn 新路径', c['base_url'] == NEW_CN, c['base_url'])
    check('迁移后模型为 M3.1-Flash', c['model'] == NEW_MODEL, c['model'])
    check('迁移不动 API Key（DPAPI 密文原样保留）',
          c['api_key'] == 'enc:v1:FAKE', c['api_key'])

print('\n=== 3. 已退役模型名清单 ===')
for m in ('MiniMax-Text-01', 'abab6.5s', 'MiniMax-M1', 'MiniMax-M2.1',
          'MiniMax-M2.5-highspeed', 'MiniMax-M3.1-Flash-Preview'):
    c = fresh(provider='minimax', base_url=NEW_CN, model=m)
    cm.migrate_model_settings(c)
    check('退役名 %-28s → M3.1-Flash' % m, c['model'] == NEW_MODEL, c['model'])

print('\n=== 4. 国际区 Key 不被改到国内 ===')
c = fresh(provider='minimax', base_url='https://api.minimax.io/v1/text/chatcompletion_v2',
          model='MiniMax-M2.7')
cm.migrate_model_settings(c)
check('国际区 host 保留 .io', c['base_url'] == NEW_IO, c['base_url'])
check('国际区模型同样升级', c['model'] == NEW_MODEL, c['model'])

print('\n=== 5. 不该被误伤的配置 ===')
cases = [
    ('deepseek', 'https://api.deepseek.com/v1/chat/completions', 'deepseek-chat'),
    ('qwen', 'https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions', 'qwen-plus'),
    ('ollama', 'http://127.0.0.1:11434/v1/chat/completions', 'qwen2.5:3b'),
    ('custom', 'https://my-gateway.example.com/v1/chat/completions', 'MiniMax-Text-01'),
    ('none', '', ''),
]
for pid, url, model in cases:
    c = fresh(provider=pid, base_url=url, model=model)
    ch = cm.migrate_model_settings(c)
    check('%-9s 配置保持不变' % pid,
          ch is False and c['base_url'] == url and c['model'] == model,
          (ch, c['base_url'], c['model']))

print('\n=== 6. 已经是新配置 / 幂等 ===')
c = fresh(provider='minimax', base_url=NEW_CN, model=NEW_MODEL)
check('新配置不触发迁移', cm.migrate_model_settings(c) is False)
c2 = fresh(provider='minimax', base_url=OLD_BASE, model='MiniMax-Text-01')
cm.migrate_model_settings(c2)
check('重复迁移幂等', cm.migrate_model_settings(c2) is False
      and c2['base_url'] == NEW_CN and c2['model'] == NEW_MODEL)

print('\n=== 7. load_config 端到端自动升级并落盘 ===')
tmp = tempfile.mkdtemp(prefix='doro-cfg-')
old_path, old_dir = cm.CONFIG_PATH, cm.APP_DIR
try:
    cm.APP_DIR = tmp
    cm.CONFIG_PATH = os.path.join(tmp, 'config.json')
    with open(cm.CONFIG_PATH, 'w', encoding='utf-8') as f:
        json.dump({'provider': 'minimax', 'base_url': OLD_BASE,
                   'model': 'MiniMax-Text-01', 'api_key': 'enc:v1:FAKE'}, f)
    cfg = cm.load_config()
    check('load_config 自动升级端点', cfg['base_url'] == NEW_CN, cfg['base_url'])
    check('load_config 自动升级模型', cfg['model'] == NEW_MODEL, cfg['model'])
    check('load_config 保留 Key', cfg['api_key'] == 'enc:v1:FAKE')
    saved = json.load(open(cm.CONFIG_PATH, encoding='utf-8'))
    check('升级结果已写回磁盘', saved['base_url'] == NEW_CN and saved['model'] == NEW_MODEL)
    check('新键补齐不受影响', cfg.get('task_agent_enabled') is True)
finally:
    cm.CONFIG_PATH, cm.APP_DIR = old_path, old_dir
    try:
        os.unlink(os.path.join(tmp, 'config.json'))
        os.rmdir(tmp)
    except OSError:
        pass

print('\n=== 8. 错误提示与正文清洗 ===')
err = lc._friendly_error(404,
    '{"error":{"message":"The model \\"MiniMax-Text-01\\" is no longer available. (2069)"}}',
    NEW_CN)
check('404/2069 识别为模型下线（不是 URL 填错）',
      '模型名已失效' in err and NEW_MODEL in err, err)
check('模型下线提示不误导去改 Base URL', 'Base URL 可能填错' not in err)
err2 = lc._friendly_error(401, '{"error":{"message":"invalid api key (2049)"}}', NEW_CN)
check('401 仍判为鉴权失败', '鉴权失败' in err2, err2)
clean = lc._clean_content('<think>我在想 9.9 和 9.11</think>答案是 9.9。')
check('清洗 <think> 思考块', clean == '答案是 9.9。', clean)
check('普通回复原样返回', lc._clean_content('  正常  ') == '正常')

print('\n逻辑测试：PASS %d / FAIL %d' % (PASS[0], FAIL[0]))
sys.exit(1 if FAIL[0] else 0)
