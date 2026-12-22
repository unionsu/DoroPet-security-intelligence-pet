# -*- coding: utf-8 -*-
"""扫描发布 zip：可疑文件 + 密钥明文残留。只读，不改任何东西。"""
import io
import json
import os
import re
import sys
import zipfile

# 只查「真正可能是密钥」的特征。公开的服务商端点（PROVIDERS 预设）不是隐私，
# 裸数字 34212 也会命中 tokenizer 里的 token id，都不再作为规则。
PATS = [
    (re.compile(rb'enc:v1:[A-Za-z0-9+/=]{16,}'), '真实 DPAPI 密文'),
    (re.compile(rb'eyJhbGciOi[A-Za-z0-9._-]{20,}'), 'JWT 格式 API Key 明文'),
    # 覆盖 sk-xxxx / sk-api--xxxx / sk-cp-xxxx 等新旧格式（含 - 与 _）
    (re.compile(rb'(?<![A-Za-z0-9])sk-[A-Za-z0-9_-]{20,}'), 'sk- 风格 API Key 明文'),
    (re.compile(rb'C:\\+Users\\+34212', re.I), '本机用户名绝对路径'),
    (re.compile(rb'C:/Users/34212', re.I), '本机用户名绝对路径'),
]
# 只按名字就可疑；cacert.pem 是正常根证书，不算
NAME_BAD = re.compile(
    r'(^|/)(config\.json(\.bak.*)?|\.doro_probe\.json|doro_crash\.log|'
    r'whisper_worker\.log|\.env|id_rsa|.*\.pfx)$', re.I)
# 只扫这些扩展名/小文件的内容
TEXT_EXT = {'.json', '.txt', '.md', '.py', '.ini', '.cfg', '.bat', '.ps1',
            '.yaml', '.yml', '.log', '.js', '.html', '.css', '.spec', '.cmd'}
MAX_SCAN = 4 * 1024 * 1024


def scan(path):
    hits, sus = [], []
    n_scan = 0
    with zipfile.ZipFile(path) as z:
        infos = [i for i in z.infolist() if not i.is_dir()]
        print(f'[zip] {os.path.basename(path)}  条目 {len(infos)}')
        for i in infos:
            name = i.filename
            norm = name.replace('\\', '/')
            ext = os.path.splitext(name)[1].lower()
            can_scan = ext in TEXT_EXT and i.file_size <= MAX_SCAN
            data = b''
            if can_scan:
                n_scan += 1
                try:
                    data = z.read(i)
                except Exception as e:
                    hits.append((name, f'读取失败 {e}'))
                    continue
            # 出厂 config.json 是空白模板，只有真的带 api_key 才算可疑
            if NAME_BAD.search(norm):
                if norm.endswith('config.json'):
                    try:
                        leaked = bool(json.loads(data.decode('utf-8', 'replace')).get('api_key'))
                    except Exception:
                        leaked = True       # 解不出来就保守报出，交给人看
                    if leaked:
                        sus.append((name, i.file_size))
                else:
                    sus.append((name, i.file_size))
            if can_scan:
                for rx, tag in PATS:
                    m = rx.search(data)
                    if m:
                        ctx = data[max(0, m.start() - 30):m.start() + 40]
                        ctx = ctx.decode('utf-8', 'replace').replace('\n', ' ')
                        hits.append((name, f'{tag} :: ...{ctx}...'))
    print(f'[zip] 内容扫描条目数 {n_scan}')
    print('--- 可疑文件名 ---')
    if not sus:
        print('  (无)')
    for n, s in sus:
        print(f'  ! {n}  ({s} B)')
    print('--- 密钥/身份特征命中 ---')
    if not hits:
        print('  (无)')
    for n, h in hits:
        print(f'  * {n}  ->  {h}')
    return len(sus) + len(hits)


if __name__ == '__main__':
    bad = 0
    for p in sys.argv[1:]:
        bad += scan(p)
    print(f'\n== 合计可疑项 {bad} ==')
