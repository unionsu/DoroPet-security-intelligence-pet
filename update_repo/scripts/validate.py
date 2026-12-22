# -*- coding: utf-8 -*-
"""校验索引与全部成员清单。CI 里自动运行，零第三方依赖。

  python scripts/validate.py
  python scripts/validate.py --verify-download   # 额外下载 exe 校验 sha256/size
"""
import argparse
import hashlib
import json
import os
import re
import sys
import urllib.request

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
MANIFEST_DIR = os.path.join(ROOT, 'manifests')
SHA_RE = re.compile(r'^[0-9a-fA-F]{64}$')
PASS, FAIL = 0, 0


def check(label, cond, detail=''):
    global PASS, FAIL
    if cond:
        PASS += 1
        print('  PASS  %-40s %s' % (label, detail))
    else:
        FAIL += 1
        print('  FAIL  %-40s %s' % (label, detail))


def validate_manifest(name, m, baseline=None):
    code = m.get('version_code')
    digest = str(m.get('sha256') or '').lower()
    url = str(m.get('exe_url') or '')
    size = m.get('size')
    minc = m.get('min_version_code', 0)
    base_ok = (isinstance(code, int) and not isinstance(code, bool) and code > 0
               and bool(SHA_RE.match(digest))
               and url.lower().startswith('https://')
               and isinstance(size, int) and not isinstance(size, bool) and size >= 0
               and isinstance(minc, int) and not isinstance(minc, bool) and minc >= 0)
    placeholder = digest.strip('0') == '' and size == 0
    ok = base_ok and (placeholder or (digest.strip('0') != '' and size > 0))
    check('%s 字段合法' % name, bool(ok),
          'code=%s%s' % (code, ' 占位' if placeholder else ''))
    # 防止只改版本号、不换 exe 的"假升级"
    if ok and not placeholder and baseline and code > baseline.get('version_code', 0):
        check('%s 不是空版本号升级' % name,
              digest != str(baseline.get('sha256') or '').lower()
              and url != baseline.get('exe_url'))
    return ok, m, placeholder


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--verify-download', action='store_true')
    a = ap.parse_args()

    print('=== 更新源校验 ===')
    idx_path = os.path.join(ROOT, 'index.json')
    try:
        idx = json.load(open(idx_path, encoding='utf-8'))
    except Exception as e:
        print('index.json 读取失败：%s' % e)
        return 1
    urls = idx.get('index', idx.get('manifests'))
    check('index 是非空列表', isinstance(urls, list) and len(urls) > 0)
    check('index 不超过 16 项', isinstance(urls, list) and len(urls) <= 16,
          'count=%d' % (len(urls) if isinstance(urls, list) else 0))
    check('index 全为 HTTPS', all(isinstance(u, str) and u.startswith('https://') for u in urls or []))

    files = sorted(f for f in os.listdir(MANIFEST_DIR) if f.endswith('.json'))
    check('清单文件存在', len(files) > 0, 'count=%d' % len(files))
    try:
        baseline = json.load(open(os.path.join(MANIFEST_DIR, 'official.json'), encoding='utf-8'))
    except Exception:
        baseline = None
    check('官方基线存在', baseline is not None)
    real = 0
    for f in files:
        try:
            m = json.load(open(os.path.join(MANIFEST_DIR, f), encoding='utf-8'))
        except Exception as e:
            check('%s 可读' % f, False, str(e)[:60])
            continue
        ok, m, placeholder = validate_manifest(f, m, baseline)
        if ok and not placeholder:
            real += 1
        check('%s 已登记到 index' % f,
              any(f in u for u in urls or []))
        if ok and not placeholder and a.verify_download:
            try:
                with urllib.request.urlopen(m['exe_url'], timeout=60) as r:
                    data = r.read(300 * 1024 * 1024 + 1)
                check('%s 下载哈希一致' % f,
                      hashlib.sha256(data).hexdigest() == m['sha256'].lower()
                      and len(data) == m['size'])
            except Exception as e:
                check('%s 下载校验' % f, False, str(e)[:60])

    check('至少一份可发布清单', real > 0, 'real=%d' % real)
    print('\n=== 汇总 %d PASS / %d FAIL ===' % (PASS, FAIL))
    return 1 if FAIL else 0


if __name__ == '__main__':
    sys.exit(main())
