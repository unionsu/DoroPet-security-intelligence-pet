# -*- coding: utf-8 -*-
"""站点学习功能自动化验证。

不启动 GUI、不模拟鼠标键盘（本机无法模拟输入），直接测纯逻辑模块；
另外对 UI 集成点做静态断言，确认告警降级与设置页确实接上了。
"""
import json
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
SRC = os.path.join(ROOT, 'work', 'doro_pet')
sys.path.insert(0, SRC)

# 测试隔离：配置只写临时目录，绝不碰用户真实的 %APPDATA%\DoroPet
import os as _os, tempfile as _tf
_os.environ.setdefault('DOROPET_CONFIG_DIR', _tf.mkdtemp(prefix='doropet_cfgtest_'))
import config_manager as cm          # noqa: E402
import llm_client                     # noqa: E402
import site_learning as sl            # noqa: E402

# 绝不写用户真实配置：把落盘替换成内存记账
_saves = []
cm.save_config = lambda cfg: _saves.append(json.dumps(cfg, ensure_ascii=False))

PASS, FAIL = [], []


def check(name, cond, extra=''):
    (PASS if cond else FAIL).append(name)
    print(('  ✔ ' if cond else '  ✘ ') + name + (('  -> ' + str(extra)) if extra else ''))


def fresh(**kw):
    cfg = dict(cm.DEFAULT_CFG)
    cfg['site_memory'] = {}
    cfg.update(kw)
    return cfg


print('=== 1. extract_url：拖拽 / 剪贴板各种形态 ===')
cases = [
    ('https://example.com/a?b=1', 'https://example.com/a?b=1'),
    ('https://example.com/path\r\n', 'https://example.com/path'),
    ('看看这个 https://example.org/x 挺好', 'https://example.org/x'),
    ('www.baidu.com/s?wd=1', 'https://www.baidu.com/s?wd=1'),
    ('example.com/login', 'https://example.com/login'),
    ('[InternetShortcut]\r\nURL=https://example.com/\r\nIconIndex=0',
     'https://example.com/'),
    ('hello world', ''),
    (r'C:\Users\x\a.txt', ''),
]
for raw, want in cases:
    got = sl.extract_url(raw)
    check('extract_url ' + repr(raw[:34]), got == want, got)

print('\n=== 2. 本地规则识别 ===')
def rule(raw):
    return sl.local_rules(raw)

r = rule('http://127.0.0.1:8081/dvwa/vulnerabilities/xss_r/?name=x')
check('本机靶场判低风险', r['risk'] == 'low' and '本机' in r['label'], r['label'])
r = rule("https://example.com/?q=' or 1=1 --")
check('注入特征判高风险', r['risk'] == 'high', r['reasons'][:2])
r = rule('https://paypa1-secure.tk/login')
check('品牌仿冒判高风险', r['risk'] == 'high', r['reasons'][:2])
r = rule('https://www.paypal.com/signin')
check('官方域不误报', r['risk'] != 'high', r['risk'])
r = rule('http://example.com/login')
check('http 明文判需留意', r['risk'] == 'medium', r['reasons'][:2])
r = rule('https://xn--pple-43d.com/')
check('punycode 判需留意', r['risk'] == 'medium', r['reasons'][:2])
r = rule('https://legit.com@evil.tk/')
check('userinfo @ 混淆判高风险', r['risk'] == 'high', r['reasons'][:2])
r = rule('https://bit.ly/abc')
check('短链判需留意', r['risk'] == 'medium', r['reasons'][:2])
r = rule('https://example.tk/')
check('可疑 TLD 判需留意', r['risk'] == 'medium', r['reasons'][:2])

print('\n=== 3. llm_client.site_audit：JSON 解析与失败回落 ===')
orig_post, orig_conf = llm_client._post, llm_client.configured
try:
    llm_client.configured = lambda cfg: True
    llm_client._post = lambda cfg, msgs, timeout=None, temperature=0.7: (
        '{"risk":"high","label":"钓鱼仿冒","reasons":["域名仿冒品牌","可疑顶级域"],'
        '"advice":"不要输入密码"}', None)
    a = llm_client.site_audit(fresh(), 'https://paypa1.tk/login')
    check('AI 返回结构化结果', bool(a) and a['risk'] == 'high' and len(a['reasons']) == 2, a)
    llm_client._post = lambda *a2, **k: (None, '请求超时')
    check('AI 调用失败返回 None', llm_client.site_audit(fresh(), 'https://x.com') is None)
finally:
    llm_client._post, llm_client.configured = orig_post, orig_conf

print('\n=== 4. analyze_site：有/无 API、失败回落、总开关 ===')
cfg = fresh(base_url='', model='')
r = sl.analyze_site(cfg, 'https://example.com/')
check('未配 API → 本地规则', r['source'] == 'local', r['source'])
check('未配 API 不谎称 AI', 'AI' not in r.get('label', ''))
try:
    llm_client.configured = lambda c: True
    llm_client._post = lambda c, msgs, timeout=None, temperature=0.7: (
        '{"risk":"medium","label":"可疑跳转","reasons":["短链无法判断落地页"],'
        '"advice":"先确认来源"}', None)
    cfg2 = fresh(base_url='http://127.0.0.1:11434/v1/chat/completions',
                 model='local', site_use_llm=True)
    r2 = sl.analyze_site(cfg2, 'https://bit.ly/abc')
    check('配了 API → 走 AI', r2['source'] == 'llm' and r2['risk'] == 'medium', r2['source'])
    check('AI 结果保留本地兜底', 'local_backup' in r2)
    llm_client._post = lambda *a2, **k: (None, '超时')
    r3 = sl.analyze_site(cfg2, 'https://bit.ly/abc')
    check('AI 失败回落到本地且标注', r3['source'] == 'local' and r3.get('llm_failed'), r3['source'])
    r4 = sl.analyze_site(fresh(site_learn_enabled=False), 'https://bit.ly/abc')
    check('总开关关闭时标记 disabled', r4.get('disabled') is True)
finally:
    llm_client._post, llm_client.configured = orig_post, orig_conf

print('\n=== 5. 站点记忆与「继续访问 → 小窗提示」 ===')
cfg = fresh()
a = sl.analyze_site(cfg, 'https://dvwa.test/vuln/?name=x')
payload = {'url': 'https://dvwa.test/vuln/?name=%3Cscript%3E',
           'level': 'high', 'score': 85,
           'findings': [{'detail': 'REFLECT_ACTIVE', 'weight': 60}]}
check('未记住的站点 → 完整告警', not sl.soft_mode(cfg, payload['url']))
check('remember 写入成功', sl.remember(cfg, a['url'], 'continue', a))
check('域名级记忆（换路径/参数仍命中）',
      sl.decision_for(cfg, 'https://dvwa.test/other/?a=1') == 'continue')
check('continue → 降级小窗', sl.soft_mode(cfg, payload['url']))
check('不同域名不误伤', not sl.soft_mode(cfg, 'https://other.test/'))
sl.note_hit(cfg, payload['url'])
sl.note_hit(cfg, payload['url'])
e = sl.memory(cfg).get('dvwa.test')
check('命中次数累计（学习数据）', int(e.get('hits', 0)) == 2, e.get('hits'))
check('rows 可供设置页展示', bool(sl.rows(cfg)) and sl.rows(cfg)[0][0] == 'dvwa.test')
sl.set_decision(cfg, 'dvwa.test', 'avoid')
check('改回完整告警生效', not sl.soft_mode(cfg, payload['url']))
sl.set_decision(cfg, 'dvwa.test', 'continue')
cfg['site_soft_hint'] = False
check('关闭「小窗提示」开关 → 恢复完整告警', not sl.soft_mode(cfg, payload['url']))
cfg['site_soft_hint'] = True
cfg['site_learn_enabled'] = False
check('关闭站点学习总开关 → 不再记忆/降级',
      sl.decision_for(cfg, payload['url']) is None and not sl.soft_mode(cfg, payload['url']))
cfg['site_learn_enabled'] = True
sl.remember(cfg, 'https://second.test/x', 'avoid', sl.local_rules('https://second.test/x'))
check('avoid 站点不降级', not sl.soft_mode(cfg, 'https://second.test/y'))
check('多条记忆', len(sl.rows(cfg)) == 2, len(sl.rows(cfg)))
check('forget 删除单条', sl.forget(cfg, 'second.test') and 'second.test' not in sl.memory(cfg))
check('clear 清空', sl.clear(cfg) == 1 and sl.memory(cfg) == {})
check('记忆确实触发了持久化调用', len(_saves) > 0, len(_saves))

print('\n=== 6. UI 集成点静态断言 ===')
dp = open(os.path.join(SRC, 'doro_pet.py'), encoding='utf-8').read()
su = open(os.path.join(SRC, 'setup_ui.py'), encoding='utf-8').read()
sp = open(os.path.join(SRC, 'build.spec'), encoding='utf-8').read()
check('Pet 开启拖放', 'self.setAcceptDrops(True)' in dp)
check('实现 dropEvent', 'def dropEvent(self, e):' in dp)
check('告警接了 soft_mode 门禁', 'site_learning.soft_mode(CFG, url)' in dp)
check('降级走 mini_hint', 'self.mini_hint.show_hint(' in dp)
check('完整告警仍保留', 'self.alert_card.show_alert(data)' in dp)
check('托盘有网址分析入口', '拖入 / 粘贴网址' in dp)
check('设置页新增站点学习 tab', "'🧠 站点学习'" in su)
check('托盘 tab=8 与设置页索引一致',
      'open_settings(tab=8)' in dp and su.count('_page(self.') == 11)
check('PyInstaller 收进新模块',
      all(("'%s'" % m) in sp for m in ('site_learning', 'sys_guard', 'task_agent')))
check('弹窗缩放覆盖站点分析卡', 'self.site_card.apply_scale()' in dp)

print('\n=== 7. 插件侧放行链路（让「继续访问」真的能访问） ===')
bg = open(os.path.join(ROOT, 'work', 'edge_risk_guard', 'background.js'),
          encoding='utf-8').read()
cj = open(os.path.join(ROOT, 'work', 'edge_risk_guard', 'content.js'),
          encoding='utf-8').read()
mf = open(os.path.join(ROOT, 'work', 'edge_risk_guard', 'manifest.json'),
          encoding='utf-8').read()
check('桌宠提供 /site-decision 查询接口', '/site-decision' in dp)
check('插件高危处置前会查询决策', 'DECISION_ENDPOINT' in bg and '/site-decision' in bg)
check('插件放行时降级为顶部提示条', 'if (soft) warnBar(result, true)' in cj)
check('桌宠离线时维持全屏拦截', 'else { block(result); return; }' in cj)
check('插件版本号升级到 1.1.0', '"1.1.0"' in mf)
check('host_permissions 已覆盖本地端口', 'http://127.0.0.1/*' in mf)

print('\n=== 结果 ===')
print('PASS %d / FAIL %d' % (len(PASS), len(FAIL)))
if FAIL:
    for f in FAIL:
        print('  FAILED:', f)
    sys.exit(1)
print('全部通过 ✔')
