# -*- coding: utf-8 -*-
"""配置防丢回归：更新/误保存之后，用户的 API Key 与设置不能被清空。

对应线上真实故障：v2.9.1 的设置中心懒加载后，某些页没构建完就保存，
把 api_key 写成空、chat_font 写成 0、appearance 写成 None，用户以为
「更新完配置全丢了，还得重新配 API」。

这里在隔离的 APPDATA 里验证五道闸：
1. 落盘前 Key 防降级（同服务商/同端点时空值不覆盖非空）；
2. 每次保存留上一版 .prev；
3. 启动时若 Key 为空且 .prev 有可用的，自动补回；
4. 用户主动「清除 Key」时允许真正清空；
5. 出厂包首次运行自动补上预置的更新源（同伴解压即用）。
"""
import json
import os
import sys
import tempfile

TMP = tempfile.mkdtemp(prefix='doro_cfgguard_')
os.environ['APPDATA'] = TMP
os.environ['LOCALAPPDATA'] = TMP
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'doro_pet'))

# 测试隔离：配置只写临时目录，绝不碰用户真实的 %APPDATA%\DoroPet
import os as _os, tempfile as _tf
_os.environ.setdefault('DOROPET_CONFIG_DIR', _tf.mkdtemp(prefix='doropet_cfgtest_'))
import config_manager as cm          # noqa: E402

PASS, FAIL = [], []


def check(name, cond, detail=''):
    (PASS if cond else FAIL).append(name)
    print(('  PASS ' if cond else '  FAIL ') + name + ('' if cond else '  << %s' % detail))


def fresh(**over):
    cfg = dict(cm.DEFAULT_CFG)
    cfg['site_memory'] = {}
    for k in ('sys_allowlist', 'task_disabled_tools', 'sys_suppressions'):
        cfg[k] = list(cm.DEFAULT_CFG[k])
    cfg.update(over)
    return cfg


print('=== 1. Key 防降级：同服务商空值不覆盖 ===')
cm.save_config(fresh(provider='minimax',
                     base_url='https://api.minimax.cn/v1/chat/completions',
                     model='MiniMax-M3.1-Flash',
                     api_key='enc:FAKE-KEY-AAA'))
disk = json.load(open(cm.CONFIG_PATH, encoding='utf-8'))
check('初始 Key 已落盘', disk.get('api_key') == 'enc:FAKE-KEY-AAA')

# 模拟：设置中心只建了一半，model_panel 把 api_key 写成空
cm.save_config(fresh(provider='minimax',
                     base_url='https://api.minimax.cn/v1/chat/completions',
                     model='MiniMax-M3.1-Flash',
                     api_key=''))
disk = json.load(open(cm.CONFIG_PATH, encoding='utf-8'))
check('同服务商下空 Key 被拦下，保留原 Key', disk.get('api_key') == 'enc:FAKE-KEY-AAA',
      disk.get('api_key'))
check('.prev 已生成', os.path.isfile(cm.CONFIG_PATH + '.prev'))

print('\n=== 2. 换服务商时允许写空（用户确实要换） ===')
cm.save_config(fresh(provider='custom', base_url='https://other.example/v1',
                     model='x', api_key=''))
disk = json.load(open(cm.CONFIG_PATH, encoding='utf-8'))
check('端点/服务商变了，空 Key 允许写入', disk.get('api_key') == '', disk.get('api_key'))

print('\n=== 3. 启动自愈：Key 丢了但 .prev 还在 ===')
cm.save_config(fresh(provider='minimax',
                     base_url='https://api.minimax.cn/v1/chat/completions',
                     model='MiniMax-M3.1-Flash',
                     api_key='enc:FAKE-KEY-BBB'))
# 再存一次：.prev 的语义是「上一版」，要让它变成带 BBB 的那版
cm.save_config(fresh(provider='minimax',
                     base_url='https://api.minimax.cn/v1/chat/completions',
                     model='MiniMax-M3.1-Flash',
                     api_key='enc:FAKE-KEY-BBB'))
# 绕过防降级，直接把盘上写成空（模拟磁盘被外部工具改坏 / 更新覆盖）
raw = json.load(open(cm.CONFIG_PATH, encoding='utf-8'))
raw['api_key'] = ''
json.dump(raw, open(cm.CONFIG_PATH, 'w', encoding='utf-8'), ensure_ascii=False)
# 此时 .prev 里是带 BBB 的那版
cfg = cm.load_config()
check('load_config 自动从 .prev 补回 Key', cfg.get('api_key') == 'enc:FAKE-KEY-BBB',
      cfg.get('api_key'))
disk = json.load(open(cm.CONFIG_PATH, encoding='utf-8'))
check('自愈结果已写回磁盘', disk.get('api_key') == 'enc:FAKE-KEY-BBB')

print('\n=== 4. 用户主动清除 Key：允许真正清空 ===')
cm.clear_model_settings(cfg)
disk = json.load(open(cm.CONFIG_PATH, encoding='utf-8'))
check('provider 回到 none', disk.get('provider') == 'none', disk.get('provider'))
check('api_key 确实清空', disk.get('api_key') == '', disk.get('api_key'))
check('清除后再 load 不会把 Key 又捡回来', cm.load_config().get('api_key') == '')

print('\n=== 5. 默认配置不被污染 ===')
check('DEFAULT_CFG.api_key 仍为空', cm.DEFAULT_CFG.get('api_key') == '')
check('DEFAULT_CFG.sys_allowlist 仍为空', cm.DEFAULT_CFG.get('sys_allowlist') == [])

print('\n=== 6. 只拿半份配置来保存，也抹不掉其他键 ===')
cm.save_config(fresh(provider='minimax',
                     base_url='https://api.minimax.cn/v1/chat/completions',
                     model='MiniMax-M3.1-Flash', api_key='enc:KEY-CCC',
                     chat_font=22, appearance='live2d'))
cm.save_config({'ui_scale': 1.1, 'upd_enabled': False})     # 只有两个键
disk = json.load(open(cm.CONFIG_PATH, encoding='utf-8'))
check('半份保存后 Key 还在', disk.get('api_key') == 'enc:KEY-CCC', disk.get('api_key'))
check('半份保存后外观/字号还在',
      disk.get('chat_font') == 22 and disk.get('appearance') == 'live2d',
      (disk.get('chat_font'), disk.get('appearance')))
check('半份里的键确实生效', disk.get('ui_scale') == 1.1, disk.get('ui_scale'))

print('\n=== 7. 整份被削成 10 键时，从 .prev 全量恢复（复刻真实事故） ===')
cm.save_config(fresh(provider='minimax',
                     base_url='https://api.minimax.cn/v1/chat/completions',
                     model='MiniMax-M3.1-Flash', api_key='enc:KEY-DDD',
                     appearance='live2d', live2d_model='北卡/model1.model3.json',
                     chat_font=20))
import shutil  # noqa: E402
shutil.copy2(cm.CONFIG_PATH, cm.CONFIG_PATH + '.prev')
broken = {'ui_scale': 1.0, 'proactive_enabled': False, 'sys_guard_enabled': False,
          'task_agent_enabled': False, 'site_learn_enabled': False,
          'ui_geometry': [21, 31, 800, 560], 'upd_url': '', 'upd_enabled': True,
          'upd_check_on_start': True, 'upd_auto_download': False}
json.dump(broken, open(cm.CONFIG_PATH, 'w', encoding='utf-8'), ensure_ascii=False)
cfg2 = cm.load_config()
check('损坏后仍能读回 Key', cfg2.get('api_key') == 'enc:KEY-DDD', cfg2.get('api_key'))
check('外观与 Live2D 模型也回来了',
      cfg2.get('appearance') == 'live2d' and bool(cfg2.get('live2d_model')),
      (cfg2.get('appearance'), cfg2.get('live2d_model')))
disk = json.load(open(cm.CONFIG_PATH, encoding='utf-8'))
check('自愈结果已写回磁盘', len(disk) > 50, len(disk))
prev = json.load(open(cm.CONFIG_PATH + '.prev', encoding='utf-8'))
check('损坏的瘦文件没顶掉好的 .prev 快照', len(prev) > 50, len(prev))

print('\n=== 8. 键数正常时不做多余恢复（不覆盖用户刚改的值） ===')
cm.save_config(fresh(provider='minimax',
                     base_url='https://api.minimax.cn/v1/chat/completions',
                     model='MiniMax-M3.1-Flash', api_key='enc:KEY-EEE',
                     chat_font=20))
shutil.copy2(cm.CONFIG_PATH, cm.CONFIG_PATH + '.prev')
good = json.load(open(cm.CONFIG_PATH, encoding='utf-8'))
good['chat_font'] = 26                      # 用户刚把字号改大
json.dump(good, open(cm.CONFIG_PATH, 'w', encoding='utf-8'), ensure_ascii=False)
check('键数正常时按用户的新值走', cm.load_config().get('chat_font') == 26,
      cm.load_config().get('chat_font'))

print('\n=== 9. 出厂包开箱即用：首次运行自动补更新源（发给同伴不用填网址） ===')
FACTORY_URL = 'https://doropet-update.app.workbuddy.host/update.json?sharecode=5C7742R754'
factory_file = os.path.join(TMP, 'factory_config.json')
# 故意塞进敏感/离谱的值，证明只搬 upd_url 这一个键
json.dump({'upd_url': FACTORY_URL, 'api_key': 'LEAK-MUST-NOT-COPY',
           'provider': 'minimax', 'ui_scale': 3.3},
          open(factory_file, 'w', encoding='utf-8'), ensure_ascii=False)
_orig_legacy = cm.LEGACY_PATH
cm.LEGACY_PATH = factory_file
try:
    for _f in (cm.CONFIG_PATH, cm.CONFIG_PATH + '.prev'):
        if os.path.exists(_f):
            os.remove(_f)                     # 模拟同伴第一次解压运行
    first = cm.load_config()
    check('首次运行自动带上出厂更新源', first.get('upd_url') == FACTORY_URL,
          first.get('upd_url'))
    disk = json.load(open(cm.CONFIG_PATH, encoding='utf-8'))
    check('更新源已写进用户配置（重启仍在）', disk.get('upd_url') == FACTORY_URL)
    check('只搬 upd_url，出厂文件里的 Key 没被带进来',
          'LEAK' not in str(disk.get('api_key') or ''), disk.get('api_key'))
    check('出厂文件里的其它设置没覆盖用户默认值',
          disk.get('ui_scale') == 1.0 and disk.get('provider') == 'none',
          repr((disk.get('ui_scale'), disk.get('provider'))))

    mine = dict(first)
    mine['upd_url'] = 'https://my.example/update.json'
    cm.save_config(mine)
    check('用户自己填的地址不被出厂值覆盖',
          cm.load_config().get('upd_url') == 'https://my.example/update.json')

    off = dict(mine); off['upd_url'] = ''; off['upd_enabled'] = False
    cm.save_config(off)
    check('关掉联网更新时不擅自补地址', cm.load_config().get('upd_url') == '')

    cm.LEGACY_PATH = os.path.join(TMP, 'no_such_factory.json')
    on = dict(mine); on['upd_url'] = ''; on['upd_enabled'] = True
    cm.save_config(on)
    check('出厂文件缺失时不报错、地址保持空',
          cm.load_config().get('upd_url') == '')
finally:
    cm.LEGACY_PATH = _orig_legacy

print('\n=== 汇总 %d PASS / %d FAIL ===' % (len(PASS), len(FAIL)))
if FAIL:
    print('FAILED:', FAIL)
sys.exit(1 if FAIL else 0)
