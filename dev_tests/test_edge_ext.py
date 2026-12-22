# -*- coding: utf-8 -*-
"""Edge 插件安装助手单测：profile 枚举 / 开发者模式 / 装没装上的判定。

全程用假的 Edge 配置目录，不碰用户真实的 Edge 配置。
"""
import json
import os
import sys
import tempfile

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
SRC = os.path.join(ROOT, 'work', 'doro_pet')
WORK = tempfile.mkdtemp(prefix='doropet_edgeext_')
os.environ['DOROPET_CONFIG_DIR'] = os.path.join(WORK, 'cfg')
sys.path.insert(0, SRC)

import edge_ext as ee          # noqa: E402

PASS, FAIL = [], []


def check(name, cond, extra=''):
    (PASS if cond else FAIL).append(name)
    print(('  OK  ' if cond else '  FAIL ') + name +
          (('  -> ' + str(extra)) if extra else ''))


UD = os.path.join(WORK, 'User Data')
EXT_DIR = os.path.join(WORK, 'WebRiskGuard')
os.makedirs(EXT_DIR, exist_ok=True)
with open(os.path.join(EXT_DIR, 'manifest.json'), 'w', encoding='utf-8') as fp:
    json.dump({'name': ee.EXT_NAME, 'version': '1.1.0'}, fp)


def write_json(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8') as fp:
        json.dump(obj, fp, ensure_ascii=False)


write_json(os.path.join(UD, 'Local State'),
           {'profile': {'info_cache': {'Default': {'name': '用户配置 1'},
                                       'Profile 1': {'name': '工作'}}}})
write_json(os.path.join(UD, 'Default', 'Preferences'),
           {'extensions': {'ui': {'allow_chrome_webstore': True}},
            'browser': {'check_default_browser': False}})
write_json(os.path.join(UD, 'Profile 1', 'Preferences'), {'extensions': {}})
write_json(os.path.join(UD, 'Default', 'Secure Preferences'),
           {'extensions': {'settings': {
               'aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa': {
                   'path': r'C:\\Program Files\\Other\\ext',
                   'manifest': {'name': '别的插件', 'version': '2.0'},
                   'state': 1}}}})
write_json(os.path.join(UD, 'Profile 1', 'Secure Preferences'), {'extensions': {}})

print('=== 1. 找 Edge 的用户配置 ===')
ps = ee.profiles(UD)
check('从 Local State 读出两个 profile',
      sorted(os.path.basename(p) for p in ps) == ['Default', 'Profile 1'],
      [os.path.basename(p) for p in ps])
check('没有 Edge 目录时返回空', ee.profiles(os.path.join(WORK, '不存在')) == [])

print('=== 2. 开发人员模式 ===')
check('初始是关的', ee.dev_mode_on(UD) == [])
changed, errors = ee.enable_dev_mode(UD)
check('两个 profile 都打开了', len(changed) == 2 and all(s == 'on' for _p, s in changed)
      and not errors, (changed, errors))
data = json.load(open(os.path.join(UD, 'Default', 'Preferences'), encoding='utf-8'))
check('配置里真的写进去了',
      data['extensions']['ui']['developer_mode'] is True, data['extensions']['ui'])
check('原配置有备份',
      os.path.exists(os.path.join(UD, 'Default', 'Preferences.doro_bak')))
check('没动别的键', data['browser']['check_default_browser'] is False)
changed2, _ = ee.enable_dev_mode(UD)
check('再跑一次不重复写', all(s == 'already' for _p, s in changed2), changed2)
check('dev_mode_on 认得出来', len(ee.dev_mode_on(UD)) == 2)

print('=== 3. 判定插件装没装上 ===')
check('没装时返回 None', ee.find_installed(EXT_DIR, UD) is None)
settings = {'extensions': {'settings': {
    'aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa': {
        'path': r'C:\\Program Files\\Other\\ext',
        'manifest': {'name': '别的插件', 'version': '2.0'}, 'state': 1},
    'ecfplenjcdflbiecpmldoikijmppahan': {
        'path': EXT_DIR, 'manifest': {'name': ee.EXT_NAME, 'version': '1.1.0'},
        'state': 1, 'from_webstore': False}}}}
write_json(os.path.join(UD, 'Default', 'Secure Preferences'), settings)
found = ee.find_installed(EXT_DIR, UD)
check('按路径认出自己的插件', found and found['id'] == 'ecfplenjcdflbiecpmldoikijmppahan',
      found)
check('认出版本与启用状态', found['version'] == '1.1.0' and found['enabled'] is True)
check('不会把别的插件认成自己',
      found['path'].lower() == EXT_DIR.lower())
# 换个 profile、只靠名字也要认出来
write_json(os.path.join(UD, 'Default', 'Secure Preferences'),
           {'extensions': {'settings': {}}})
write_json(os.path.join(UD, 'Profile 1', 'Secure Preferences'),
           {'extensions': {'settings': {'zzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzz': {
               'path': r'D:\\somewhere\\else',
               'manifest': {'name': ee.EXT_NAME, 'version': '1.1.0'}, 'state': 0}}}})
found2 = ee.find_installed(EXT_DIR, UD)
check('路径不对时按名字也能认出', found2 and found2['profile'] == 'Profile 1', found2)
check('停用状态如实反映', found2 and found2['enabled'] is False, found2)

print('=== 4. 一次性状态 + 人话提示 ===')
ee.edge_running = lambda: False
ee.plugin_link_ok = lambda port=18777, timeout=2.0: True
write_json(os.path.join(UD, 'Default', 'Secure Preferences'), {'extensions': {}})
write_json(os.path.join(UD, 'Profile 1', 'Secure Preferences'), {'extensions': {}})
st = ee.install_state(EXT_DIR, UD)
check('没装：提示去加载', st['copied'] and not st['installed']
      and '加载解压缩的扩展' in st['hint'], st['hint'])
settings['extensions']['settings']['ecfplenjcdflbiecpmldoikijmppahan']['state'] = 0
write_json(os.path.join(UD, 'Default', 'Secure Preferences'), settings)
st = ee.install_state(EXT_DIR, UD)
check('装了但停用：提示打开开关', st['installed'] and not st['enabled']
      and '停用' in st['hint'], st['hint'])
settings['extensions']['settings']['ecfplenjcdflbiecpmldoikijmppahan']['state'] = 1
write_json(os.path.join(UD, 'Default', 'Secure Preferences'), settings)
ee.plugin_link_ok = lambda port=18777, timeout=2.0: False
st = ee.install_state(EXT_DIR, UD)
check('装好但连不上桌宠：提示开 Doro', st['installed'] and not st['link_ok']
      and 'Doro' in st['hint'], st['hint'])
ee.plugin_link_ok = lambda port=18777, timeout=2.0: True
st = ee.install_state(EXT_DIR, UD)
check('全通：提示刷新网页', st['installed'] and st['link_ok'] and '刷新网页' in st['hint'],
      st['hint'])
ee.plugin_link_ok = lambda port=18777, timeout=2.0: True
st = ee.install_state(os.path.join(WORK, '没复制'), UD)
check('没复制：提示先一键安装', not st['copied'] and '一键安装' in st['hint'], st['hint'])

print('\n=== 汇总 ===')
print('PASS %d / FAIL %d' % (len(PASS), len(FAIL)))
print('Edge 插件安装助手测试' + ('全部通过' if not FAIL else '有失败项'))
sys.exit(1 if FAIL else 0)

