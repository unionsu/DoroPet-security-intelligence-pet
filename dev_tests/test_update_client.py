# -*- coding: utf-8 -*-
"""联网更新 v2.8 纯逻辑测试：版本判定 / 清单校验 / 哈希 / 暂存 / 替换 / 回滚。

不联网、不启动 Qt、不动真实程序目录。file:// 只在测试里显式开启。
"""
import hashlib
import json
import os
import shutil
import sys
import tempfile

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'doro_pet'))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import update_client as u  # noqa: E402

PASS = 0
FAIL = 0


def check(label, cond, detail=''):
    global PASS, FAIL
    if cond:
        PASS += 1
        print('  PASS  %-36s %s' % (label, detail))
    else:
        FAIL += 1
        print('  FAIL  %-36s %s' % (label, detail))


def _safe(fn):
    """调用 fn，若抛异常返回 True（用于断言"应该被拒绝"）。"""
    try:
        fn()
        return False
    except Exception:
        return True


def sha(data):
    return hashlib.sha256(data).hexdigest()


def make_case():
    d = tempfile.mkdtemp(prefix='doropet_upd_test_')
    base = os.path.join(d, 'app')
    appdata = os.path.join(d, 'appdata')
    os.makedirs(base)
    os.makedirs(appdata)
    return d, base, appdata


print('=== 联网更新 v2.8 逻辑测试 ===')

# --- 1. 版本解析 ---
check('版本解析 v2.8.1', u.parse_version('v2.8.1') == (2, 8, 1))
check('版本解析 2.8', u.parse_version('2.8') == (2, 8))
check('版本解析空值', u.parse_version('') == (0,))
check('当前版本常量', u.CURRENT_VERSION == '2.9.9' and u.CURRENT_CODE == 299)

# --- 2. URL 白名单 ---
check('HTTPS 放行', u.check_url_allowed('https://example.com/u.json').startswith('https://'))
check('公网 HTTP 拒绝', _safe(lambda: u.check_url_allowed('http://example.com/u.json')))
check('本机 HTTP 放行', u.check_url_allowed('http://127.0.0.1:8000/u.json').startswith('http://'))
check('file 默认拒绝', _safe(lambda: u.check_url_allowed('file:///C:/a.json')))
check('file 显式允许', u.check_url_allowed('file:///C:/a.json', allow_file=True).startswith('file://'))

# --- 3. 清单校验 ---
good = {
    'version': '2.9', 'version_code': 292, 'released': '2026-12-09',
    'notes': '测试更新', 'exe_url': 'https://example.com/DoroPet.exe',
    'sha256': sha(b'new-exe'), 'size': len(b'new-exe'), 'min_version_code': 270,
}
check('合法清单通过', u.validate_manifest(good)['version_code'] == 292)
check('缺 version_code 拒绝', _safe(lambda: u.validate_manifest({k: v for k, v in good.items() if k != 'version_code'})))
check('假 sha256 拒绝', _safe(lambda: u.validate_manifest(dict(good, sha256='abc'))))
check('超大包拒绝', _safe(lambda: u.validate_manifest(dict(good, size=u.EXE_MAX + 1))))

# --- 4. 本地清单拉取与版本判定 ---
d, base, appdata = make_case()
try:
    mpath = os.path.join(d, 'update.json')
    with open(mpath, 'w', encoding='utf-8') as f:
        json.dump(good, f)
    url = 'file:///' + mpath.replace('\\', '/')
    fetched = u.fetch_manifest(url, allow_file=True)
    check('本地清单读取', fetched['version'] == '2.9' and fetched['sha256'] == sha(b'new-exe'))
    check('未开 allow_file 拒绝', _safe(lambda: u.fetch_manifest(url)))
    r = u.check(url, current_code=280, allow_file=True)
    check('发现新版', r['ok'] and r['available'] and r['version_code'] == 292)
    r2 = u.check(url, current_code=292, allow_file=True)
    check('已是最新', r2['ok'] and not r2['available'])
    r3 = u.check(url, current_code=260, allow_file=True)
    check('低于 min_version_code 不提示', r3['ok'] and not r3['available'])
    r4 = u.check('')
    check('空地址不抛异常', not r4['ok'] and '更新源' in r4['error'])
    r5 = u.check('https://127.0.0.1:1/nope.json', timeout=2)
    check('连接失败不抛异常', not r5['ok'] and bool(r5['error']))

    # --- 5. 下载与哈希校验 ---
    exe_src = os.path.join(d, 'candidate.exe')
    with open(exe_src, 'wb') as f:
        f.write(b'new-exe')
    exe_url = 'file:///' + exe_src.replace('\\', '/')
    prog = []
    staged = u.download(exe_url, sha(b'new-exe'), len(b'new-exe'),
                        dest_dir=os.path.join(appdata, 'updates'),
                        progress=lambda a, b: prog.append((a, b)), allow_file=True)
    check('下载并暂存', os.path.isfile(staged) and prog[-1][0] == len(b'new-exe'))
    check('暂存哈希正确', u.hash_file(staged) == sha(b'new-exe'))
    check('错误哈希拒绝', _safe(lambda: u.download(
        exe_url, sha(b'wrong'), dest_dir=os.path.join(appdata, 'updates2'), allow_file=True)))
    check('错误哈希不留残留', not os.path.exists(os.path.join(appdata, 'updates2', 'DoroPet.exe.new')))

    # --- 6. pending / 替换 / 回滚 ---
    old_exe = os.path.join(base, 'DoroPet.exe')
    with open(old_exe, 'wb') as f:
        f.write(b'old-exe')
    p = u.pending(base_dir=base, app_dir=appdata)
    check('识别待安装更新', p is not None and p['sha256'] == sha(b'new-exe'))
    applied = u.apply_pending(base_dir=base, app_dir=appdata)
    check('替换成功', applied['ok'], applied['msg'])
    check('新 exe 内容正确', open(old_exe, 'rb').read() == b'new-exe')
    check('旧版备份留下', open(old_exe + '.bak', 'rb').read() == b'old-exe')
    check('待安装文件已清', u.pending(base_dir=base, app_dir=appdata) is None)
    check('可回滚', u.can_rollback(base_dir=base))
    rb = u.rollback(base_dir=base)
    check('回滚成功', rb['ok'], rb['msg'])
    check('回滚后是旧版', open(old_exe, 'rb').read() == b'old-exe')
    check('回滚后不可再回滚', not u.can_rollback(base_dir=base))
    check('无待安装时不替换', not u.apply_pending(base_dir=base, app_dir=appdata)['ok'])

    # 损坏的暂存文件不能被安装
    bad_staged = os.path.join(appdata, 'updates', 'DoroPet.exe.new')
    with open(bad_staged, 'wb') as f:
        f.write(b'tampered')
    check('篡改暂存被拒', u.pending(base_dir=base, app_dir=appdata) is None)
finally:
    shutil.rmtree(d, ignore_errors=True)

check('大小格式化', 'MB' in u.format_size(3 * 1024 * 1024) and 'KB' in u.format_size(512))

print('\n=== 汇总 %d PASS / %d FAIL ===' % (PASS, FAIL))
sys.exit(1 if FAIL else 0)
