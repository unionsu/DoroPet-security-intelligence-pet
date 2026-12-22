# -*- coding: utf-8 -*-
"""解包 exe 的 PYZ，扫描所有模块字符串常量里的密钥残留。只读。"""
import marshal
import re
import sys

from PyInstaller.archive.readers import CArchiveReader, ZlibArchiveReader

PATS = [
    (re.compile(r'enc:v1:[A-Za-z0-9+/=]{8,}'), 'encrypted-key-blob(真实密文)'),
    (re.compile(r'eyJhbGciOi[A-Za-z0-9._-]{20,}'), 'JWT api key 明文'),
    (re.compile(r'(?<![A-Za-z0-9])sk-[A-Za-z0-9_-]{20,}'), 'sk- 密钥（含 sk-api-- 新格式）'),
    (re.compile(r'34212'), '本机用户名'),
]
BAD_MOD = re.compile(r'^(mini\d|test_|dev_|scan_)', re.I)

exe = sys.argv[1]
car = CArchiveReader(exe)
names = []
for name in car.toc:
    ent = car.toc[name]
    if isinstance(ent, tuple):
        typ = ent[-1] if isinstance(ent[-1], str) else None
    else:
        typ = None
    if name.endswith('.pyz') or 'PYZ' in name:
        names.append(name)
print('[exe] PYZ 条目:')
for n in names:
    print('  ', n, car.toc[n])

raw = car.extract(names[0])
if isinstance(raw, tuple):
    raw = raw[0]
pyz = ZlibArchiveReader.__new__(ZlibArchiveReader)
pyz = pyz if False else None
import PyInstaller.archive.readers as R

# 直接用底层读取
import io
z = R.ZlibArchiveReader
# 构造函数需要 filename；改用临时文件
tmp = sys.argv[2] if len(sys.argv) > 2 else None
open(tmp, 'wb').write(raw)
zz = ZlibArchiveReader(tmp)
mods = list(zz.toc.keys())
print(f'[pyz] 模块数 {len(mods)}')
sus = [m for m in mods if BAD_MOD.match(m.split('.')[0])]
print('[pyz] 可疑开发模块:', sus or '(无)')

hits = []


def walk(code, modname, depth=0):
    if depth > 12:
        return
    for c in code.co_consts:
        if isinstance(c, str):
            for rx, tag in PATS:
                if rx.search(c):
                    hits.append((modname, tag, c[:60]))
        elif hasattr(c, 'co_consts'):
            walk(c, modname, depth + 1)


for m in mods:
    try:
        code = zz.extract(m)
    except Exception:
        continue
    if isinstance(code, tuple):
        code = code[0]
    if hasattr(code, 'co_consts'):
        walk(code, m)

print('--- 命中 ---')
if not hits:
    print('  (无)')
for m, tag, ctx in hits:
    print(f'  * {m} : {tag} :: {ctx[:60]!r}')
