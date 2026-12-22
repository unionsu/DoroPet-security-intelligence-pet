# -*- coding: utf-8 -*-
"""发布自己的版本：算出 sha256/size，生成对应槽位的清单。零第三方依赖。

用法：
  python scripts/publish.py <新exe路径> --exe-url <公开HTTPS地址> \
      --code 297 --slot member-a --notes "这次改了什么"

只改自己认领的槽位，不动 index.json 和别人的清单。
版本号必须严格递增；exe_url 必须是 HTTPS。
"""
import argparse
import datetime
import hashlib
import json
import os
import re
import sys

SLOTS = ('member-a', 'member-b', 'member-c', 'member-d')
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
MANIFEST_DIR = os.path.join(ROOT, 'manifests')
SHA_RE = re.compile(r'^[0-9a-fA-F]{64}$')


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        while True:
            b = f.read(1024 * 1024)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('exe')
    ap.add_argument('--exe-url', required=True, help='新 exe 的公开 HTTPS 下载地址')
    ap.add_argument('--code', required=True, type=int, help='version_code，必须比旧值大')
    ap.add_argument('--slot', required=True, choices=SLOTS)
    ap.add_argument('--notes', default='')
    ap.add_argument('--version', default='', help='显示用版本号，如 2.9.7；默认按 code 生成')
    a = ap.parse_args()

    if not os.path.isfile(a.exe):
        print('找不到 exe：' + a.exe, file=sys.stderr)
        return 2
    if not a.exe_url.lower().startswith('https://'):
        print('exe_url 必须是 HTTPS 地址', file=sys.stderr)
        return 2
    if a.code <= 0 or a.code > 999999:
        print('version_code 非法', file=sys.stderr)
        return 2
    if os.path.getsize(a.exe) > 300 * 1024 * 1024:
        print('更新包超过 300 MB 上限', file=sys.stderr)
        return 2

    out = os.path.join(MANIFEST_DIR, a.slot + '.json')
    old_code = 0
    if os.path.isfile(out):
        try:
            old = json.load(open(out, encoding='utf-8'))
            old_code = int(old.get('version_code') or 0)
        except Exception as e:
            print('旧清单读取失败：%s' % e, file=sys.stderr)
            return 2
    if a.code <= old_code:
        print('version_code 必须严格递增（当前槽位 %d，新值 %d）' % (old_code, a.code),
              file=sys.stderr)
        return 2

    digest = sha256_file(a.exe)
    size = os.path.getsize(a.exe)
    manifest = {
        'version': a.version or '2.9.%d' % a.code,
        'version_code': a.code,
        'released': datetime.date.today().isoformat(),
        'notes': a.notes,
        'exe_url': a.exe_url,
        'sha256': digest,
        'size': size,
        'min_version_code': 0,
    }
    with open(out, 'w', encoding='utf-8') as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
        f.write('\n')
    print('已生成：' + out)
    print('version_code = %d' % a.code)
    print('sha256       = %s' % digest)
    print('size         = %d' % size)
    print('接下来：python scripts/validate.py，然后提交 push')
    return 0


if __name__ == '__main__':
    sys.exit(main())
