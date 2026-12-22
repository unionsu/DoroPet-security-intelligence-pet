# -*- coding: utf-8 -*-
"""联网更新 v2.9.7 多源解析测试：redirect 跳板 / index 多清单择优 / 兜底。

本机 127.0.0.1 HTTP 服务模拟更新源，不联网、不启动 Qt、不写真实 %APPDATA%。
"""
import hashlib
import json
import os
import socket
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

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
        print('  PASS  %-42s %s' % (label, detail))
    else:
        FAIL += 1
        print('  FAIL  %-42s %s' % (label, detail))


def sha(data):
    return hashlib.sha256(data).hexdigest()


def manifest(code, name='DoroPet.exe'):
    return {
        'version': '2.9.%d' % code, 'version_code': code,
        'released': '2026-12-16', 'notes': 'test %d' % code,
        'exe_url': 'https://example.com/%s' % name,
        'sha256': sha(('exe-%d' % code).encode()), 'size': 1000 + code,
        'min_version_code': 0,
    }


P = 0


def url(path):
    return 'http://127.0.0.1:%d%s' % (P, path)


DOCS = {}


def make_docs():
    entry = manifest(296, 'DoroPet_296.exe')
    entry['redirect'] = url('/index.json')
    DOCS['/entry.json'] = entry
    DOCS['/index.json'] = {'index': [url('/alice.json'), url('/bob.json'), url('/bad.json')]}
    DOCS['/alice.json'] = manifest(300, 'alice.exe')
    DOCS['/bob.json'] = manifest(298, 'bob.exe')
    DOCS['/bad.json'] = {'version_code': 'not-an-int', 'exe_url': 'https://x'}
    DOCS['/plain.json'] = manifest(297, 'plain.exe')
    DOCS['/pure-redirect.json'] = {'redirect': url('/plain.json')}
    DOCS['/loop.json'] = {'redirect': url('/loop.json')}
    DOCS['/bad-redirect.json'] = dict(manifest(299, 'fallback.exe'),
                                      redirect='http://example.com/evil.json')
    DOCS['/chain1.json'] = {'redirect': url('/chain2.json')}
    DOCS['/chain2.json'] = {'redirect': url('/chain3.json')}
    DOCS['/chain3.json'] = {'redirect': url('/chain4.json')}
    DOCS['/chain4.json'] = {'redirect': url('/chain5.json')}
    DOCS['/chain5.json'] = manifest(310, 'far.exe')
    DOCS['/empty-index.json'] = {'index': [url('/bad.json')]}
    DOCS['/index-http.json'] = {'index': ['http://example.com/nope.json']}
    DOCS['/min-gated.json'] = dict(manifest(301, 'gated.exe'), min_version_code=290)
    DOCS['/min-index.json'] = {'index': [url('/min-gated.json')]}
    DOCS['/dead-redirect.json'] = dict(manifest(299, 'base.exe'),
                                       redirect=url('/does-not-exist.json'))


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        path = self.path.split('?')[0]
        if path == '/exe/alice.bin':
            body = b'alice-exe'
            self.send_response(200)
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        doc = DOCS.get(path)
        if doc is None:
            body = b'not found'
            self.send_response(404)
        else:
            body = json.dumps(doc, ensure_ascii=False).encode('utf-8')
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def free_port():
    s = socket.socket()
    s.bind(('127.0.0.1', 0))
    p = s.getsockname()[1]
    s.close()
    return p


print('=== 联网更新 v2.9.6 多源解析测试 ===')

P = free_port()
make_docs()
srv = ThreadingHTTPServer(('127.0.0.1', P), Handler)
threading.Thread(target=srv.serve_forever, daemon=True).start()

try:
    check('常量与上限', u.CURRENT_CODE == 299 and u.MAX_REDIRECTS == 3 and u.MAX_MANIFESTS == 16)

    # 1. 旧单清单完全兼容
    m, meta = u.fetch_manifest(url('/plain.json'), with_meta=True)
    check('单清单兼容', m['version_code'] == 297 and meta['mode'] == 'single')
    r = u.check(url('/plain.json'), current_code=295)
    check('单清单发现新版', r['ok'] and r['available'] and r['version_code'] == 297)
    check('单清单已是最新', not u.check(url('/plain.json'), current_code=297)['available'])

    # 2. 解锁版跳板：合法清单 + redirect，客户端跟随到 index 并择优
    r = u.check(url('/entry.json'), current_code=295)
    check('跳板跟随到 index', r['ok'] and r['mode'] == 'index', 'mode=%s' % r.get('mode'))
    check('取最大 version_code', r['available'] and r['version_code'] == 300,
          'code=%s' % r.get('version_code'))
    check('坏清单被跳过', len(r['candidates']) == 2 and len(r['warnings']) == 1,
          'candidates=%d warnings=%d' % (len(r['candidates']), len(r['warnings'])))
    check('选中 alice 的 exe', 'alice.exe' in r['exe_url'])
    check('已是最高版本不提示', not u.check(url('/entry.json'), current_code=300)['available'])
    rmin = u.check(url('/min-index.json'), current_code=0)
    check('min_version_code 仍生效', rmin['ok'] and not rmin['available'],
          'min=%s' % rmin.get('min_version_code'))
    check('达到门槛可更新', u.check(url('/min-index.json'), current_code=295)['available'])

    m2, meta2 = u.fetch_manifest(url('/entry.json'), with_meta=True)
    check('fetch_manifest 也跟随', m2['version_code'] == 300 and meta2['redirects'] == 1)

    # 3. 纯跳板（没有清单字段）
    m3 = u.fetch_manifest(url('/pure-redirect.json'))
    check('纯跳板跟随', m3['version_code'] == 297)

    # 4. 循环与跳数上限
    rl = u.check(url('/loop.json'), current_code=295)
    check('自环不死循环', not rl['ok'] and ('成环' in rl['error'] or '成环' in ' '.join(rl['warnings'])),
          (rl['error'] or ' '.join(rl['warnings']))[:60])
    rc = u.check(url('/chain1.json'), current_code=295)
    check('跳数上限生效', not rc['ok'], rc['error'][:60])

    # 5. 非法 redirect 回退到跳板自身清单
    rb = u.check(url('/bad-redirect.json'), current_code=295)
    check('非法 redirect 回退', rb['ok'] and rb['available'] and rb['version_code'] == 299,
          'mode=%s' % rb.get('mode'))
    check('忽略非法跳转标记正确', rb['mode'] == 'redirect-ignored' and
          any('不合法' in w for w in rb['warnings']), 'mode=%s' % rb['mode'])

    # 5b. redirect 目标不可达时回退到跳板自身的合法清单
    rd = u.check(url('/dead-redirect.json'), current_code=295)
    check('跳转失败回跳板清单', rd['ok'] and rd['available'] and rd['version_code'] == 299,
          'mode=%s' % rd.get('mode'))
    check('回退模式标记', rd['mode'] == 'redirect-fallback' and
          any('回退' in w for w in rd['warnings']))
    check('回退后哈希有效', len(rd['sha256']) == 64 and rd['size'] > 0)

    # 6. 空索引与公网 http 清单都必须被拒
    re_ = u.check(url('/empty-index.json'), current_code=295)
    check('空索引报错', not re_['ok'] and bool(re_['error']), re_['error'][:60])
    ri = u.check(url('/index-http.json'), current_code=295)
    check('公网 HTTP 清单被白名单拒绝', not ri['ok'] and bool(ri['warnings']))

    # 7. 下载链路仍按选中清单的 sha256 校验
    import tempfile
    import shutil
    dest = tempfile.mkdtemp(prefix='doropet_ms_dl_')
    try:
        staged = u.download(url('/exe/alice.bin'), sha(b'alice-exe'), len(b'alice-exe'),
                            dest_dir=dest)
        check('真实下载并暂存', os.path.isfile(staged) and u.hash_file(staged) == sha(b'alice-exe'))
        try:
            u.download(url('/exe/alice.bin'), sha(b'wrong'), dest_dir=dest)
            ok = False
        except u.UpdateError:
            ok = True
        check('错哈希拒绝下载', ok)
    finally:
        shutil.rmtree(dest, ignore_errors=True)
    check('选中清单哈希合法', len(r['sha256']) == 64 and r['size'] == 1300)
finally:
    srv.shutdown()

print('\n=== 汇总 %d PASS / %d FAIL ===' % (PASS, FAIL))
sys.exit(1 if FAIL else 0)
