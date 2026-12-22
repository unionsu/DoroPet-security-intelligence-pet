# -*- coding: utf-8 -*-
"""Live2DViewerEX (.lpk) 创意工坊模型包导入适配层

背景
----
Live2DViewerEX 的 workshop 目录里通常是三样东西：
    <id>.lpk          资源包（zip，内部文件名是 md5 哈希，.bin3 经过流式加密）
    config.json       工坊元数据（fileId / metaData，解密密钥的一部分）
    <预览图>.png      明文封面图

本模块做的是「格式兼容」：把 .lpk 解包并还原成一个普通文件夹，把哈希文件名
还原成带正确扩展名的资源、并把 model3.json 里的哈希引用改写成真实文件名，
再按内容判定接下来能不能用 Cubism 渲染组件驱动：

    *.model3.json + MOC3  → live2d   可动（呼吸/眨眼/视线跟随/点击动作）
    model.json + moc      → static   Cubism 2 老格式，当前 SDK 5 不支持 → 静态立绘
    只有贴图 / 其它       → static   静态立绘

只处理用户本机已经拥有的模型包，不联网、不下载、不修改原文件。
"""
import hashlib
import json
import os
import re
import zipfile

ENC_REF = re.compile(r'[0-9a-f]{32}\.bin3?')
# 资源引用可能是「sounds/<md5>.bin3」「<md5>」「<md5>.wav」，统一还原成解包后的真实文件名
REF_RE = re.compile(r'(?:[A-Za-z0-9_\-\.]+[/\\])*([0-9a-fA-F]{32})(?:\.[A-Za-z0-9]{1,5})?')
AUDIO_EXTS = ('.wav', '.mp3', '.ogg', '.flac', '.m4a', '.aac', '.wma')
PLAIN_EXTS = ('.png', '.jpg', '.webp', '.json', '.moc', '.moc3') + AUDIO_EXTS
_BAD_CHARS = re.compile(r'[\\/<>:"|?*]')


# ---------------------------------------------------------------- 解密核心
def genkey(s):
    ret = 0
    for ch in s:
        ret = (ret * 31 + ord(ch)) & 0xffffffff
        if ret & 0x80000000:
            ret = ret | 0xffffffff00000000
    return ret


def decrypt(key, data):
    """按 1024 字节分块的流式异或（每块重置密钥状态）；加密是同一运算"""
    out = bytearray()
    for start in range(0, len(data), 1024):
        k = key
        for b in data[start:start + 1024]:
            k = (65535 & ((2531011 + 214013 * k) >> 16)) & 0xffffffff
            out.append((k & 0xff) ^ b)
    return bytes(out)


def guess_ext(data):
    if data[:4] == b'\x89PNG':
        return '.png'
    if data[:3] == b'\xff\xd8\xff':
        return '.jpg'
    if data.startswith(b'MOC3'):
        return '.moc3'
    if data.startswith(b'moc'):
        return '.moc'
    if data[:4] == b'RIFF' and data[8:12] == b'WEBP':
        return '.webp'
    # ---- 模型自带的配音 / 音效 ----
    if data[:4] == b'RIFF' and data[8:12] == b'WAVE':
        return '.wav'
    if data[:4] == b'OggS':
        return '.ogg'
    if data[:4] == b'fLaC':
        return '.flac'
    if data[:3] == b'ID3' or (
            len(data) > 1 and data[0] == 0xff and (data[1] & 0xe0) == 0xe0):
        return '.mp3'
    if data[4:8] == b'ftyp':
        return '.m4a'
    if data[:4] == b'\x30\x26\xb2\x75':
        return '.wma'
    if data[:1] in (b'{', b'['):
        try:
            json.loads(data.decode('utf-8'))
            return '.json'
        except Exception:
            pass
    return '.bin'


# ---------------------------------------------------------------- 包识别
def find_sources(path):
    """返回 (lpk 文件, workshop config.json 或 None)；不是 lpk 源则返回 (None, None)"""
    if not path or not os.path.exists(path):
        return None, None
    if os.path.isfile(path):
        if path.lower().endswith('.lpk'):
            cfg = os.path.join(os.path.dirname(path), 'config.json')
            return path, (cfg if os.path.exists(cfg) else None)
        return None, None
    lpks = [os.path.join(path, f) for f in sorted(os.listdir(path))
            if f.lower().endswith('.lpk')]
    if not lpks:
        return None, None
    cfg = os.path.join(path, 'config.json')
    return lpks[0], (cfg if os.path.exists(cfg) else None)


def is_lpk_source(path):
    return find_sources(path)[0] is not None


def _read_mlve(z):
    """包内描述文件：标准名是 md5('config.mlve')，老包可能直接叫 config.mlve"""
    names = set(z.namelist())
    cands = [hashlib.md5(b'config.mlve').hexdigest(), 'config.mlve']
    cands += [n for n in names if not os.path.splitext(n)[1]]
    for n in cands:
        if n not in names:
            continue
        try:
            d = json.loads(z.read(n).decode('utf-8-sig'))
            if isinstance(d, dict) and d.get('type'):
                return d
        except Exception:
            continue
    return None


def _key_for(mlve, cfg, filename):
    fid = str((cfg or {}).get('fileId') or '')
    meta = str((cfg or {}).get('metaData') or '')
    mid = str(mlve.get('id') or '')
    if str(mlve.get('type')) == 'STM_1_0':
        return genkey(mid + fid + filename + meta)
    return genkey(mid + filename)


# ---------------------------------------------------------------- 解包
def _safe(name):
    name = _BAD_CHARS.sub('_', os.path.basename(name.replace('\\', '/')))
    return name or 'resource'


def sanitize_model3_json(text):
    """Live2DViewerEX 导出的 .model3.json 是紧凑 JSON，其中的扩展字段
    （Controllers / 带 Motions 的结构）会让渲染组件内置的 CubismJson
    解析器在 C++ 层段错误（Python try/except 拦不住）。
    实测同样内容用缩进重排后解析稳定通过——加载前做一次规范化。
    解析失败（本来就不是 JSON）则原样返回。"""
    try:
        obj = json.loads(text)
        if isinstance(obj, dict):
            return json.dumps(obj, ensure_ascii=False, indent=1)
    except Exception:
        pass
    return text


def unpack(path, outdir):
    """解包到 outdir → (目录, 报告 dict)；失败抛异常"""
    lpk, cfg_path = find_sources(path)
    if not lpk:
        raise ValueError('不是 Live2DViewerEX 的 .lpk 模型包')
    cfg = None
    if cfg_path:
        try:
            cfg = json.load(open(cfg_path, encoding='utf-8'))
        except Exception:
            cfg = None
    cfg = dict(cfg or {})
    if not str(cfg.get('fileId') or '').strip():
        # 有些包把 fileId 写在 lpk 文件名里
        cfg['fileId'] = os.path.splitext(os.path.basename(lpk))[0]

    z = zipfile.ZipFile(lpk)
    try:
        mlve = _read_mlve(z)
        if not mlve:
            raise ValueError('包内找不到 config.mlve 描述文件，可能不是标准 lpk')
        encrypted = str(mlve.get('encrypt', 'true')).lower() == 'true'
        names = z.namelist()

        # 1) 解开所有 .bin3（不论描述里有没有列全）
        resources = {}
        for n in names:
            if not (n.endswith('.bin3') or ENC_REF.fullmatch(n)):
                continue
            data = z.read(n)
            resources[n] = (decrypt(_key_for(mlve, cfg, n), data)
                            if encrypted else data)
        # 2) 明文资源（封面、未加密的贴图/模型描述）
        for n in names:
            if n in resources:
                continue
            data = z.read(n)
            if guess_ext(data) in PLAIN_EXTS:
                resources[n] = data

        # 3) 规划输出文件名：JSON 里的标准 model3.json 要恢复本名，否则渲染组件认不出
        trans, model3_idx, used = {}, 0, set()
        for n, data in resources.items():
            ext = guess_ext(data)
            base = _safe(n)
            stem_base = base
            if stem_base.lower().endswith(('.bin3', '.bin')):
                stem_base = os.path.splitext(stem_base)[0]
            out = ''
            if ext == '.json':
                try:
                    obj = json.loads(data.decode('utf-8'))
                except Exception:
                    obj = None
                if isinstance(obj, dict) and obj.get('FileReferences'):
                    model3_idx += 1
                    out = 'model%d.model3.json' % model3_idx
                elif base.lower().endswith('.model3.json'):
                    out = base
                elif base.lower().endswith('.json'):
                    out = base
                else:
                    out = 'model%d.json' % (len(trans) + 1)
            elif base.lower().endswith(ext):
                out = base
            if not out:
                out = stem_base + ext
            stem, dot, suffix = out.rpartition('.')
            i = 1
            while out.lower() in used:
                out = '%s_%d.%s' % (stem, i, suffix) if dot else '%s_%d' % (stem, i)
                i += 1
            used.add(out.lower())
            trans[n] = out

        # 4) 落盘；JSON 里的哈希引用（含 Sound / 目录前缀）改写成真实文件名
        refmap = {}
        for n, out in trans.items():
            stem = os.path.splitext(os.path.basename(n))[0]
            refmap[stem.lower()] = out
            refmap[os.path.basename(n).lower()] = out
            refmap[n.lower()] = out

        def _rewrite(m):
            key = m.group(1).lower()
            return refmap.get(key, m.group(0))

        os.makedirs(outdir, exist_ok=True)
        written = []
        for n, data in resources.items():
            out = trans[n]
            if out.lower().endswith('.model3.json'):
                s = data.decode('utf-8', 'replace')
                s = REF_RE.sub(_rewrite, s)
                s = sanitize_model3_json(s)
                data = s.encode('utf-8')
            elif out.lower().endswith('.json'):
                s = data.decode('utf-8', 'replace')
                s = REF_RE.sub(_rewrite, s)
                data = s.encode('utf-8')
            with open(os.path.join(outdir, out), 'wb') as fp:
                fp.write(data)
            written.append(out)

        audio = [f for f in written if f.lower().endswith(AUDIO_EXTS)]
        report = {'type': mlve.get('type'), 'encrypt': mlve.get('encrypt'),
                  'title': cfg.get('title') or mlve.get('name') or 'lpk',
                  'files': written, 'audio': len(audio), 'sounds': audio,
                  'decrypted': sum(
                      1 for n in resources if n.endswith('.bin3') or ENC_REF.fullmatch(n)),
                  'plain': sum(1 for n in resources
                               if not (n.endswith('.bin3') or ENC_REF.fullmatch(n)))}
        return outdir, report
    finally:
        z.close()


def classify(folder):
    """按文件内容判定可用层级 → (mode, 说明)"""
    files = []
    for base, _, fs in os.walk(folder):
        files += [os.path.join(base, f) for f in fs]
    m3 = [f for f in files if f.lower().endswith('.model3.json')]
    moc3 = [f for f in files if f.lower().endswith('.moc3')]
    m2 = [f for f in files if f.lower().endswith('.model.json')]
    moc = [f for f in files if f.lower().endswith('.moc')]
    imgs = [f for f in files if f.lower().endswith(('.png', '.jpg', '.webp'))]
    for mj in m3:
        try:
            d = json.load(open(mj, encoding='utf-8'))
            ref = (d.get('FileReferences') or {}).get('Moc') or d.get('model') or ''
            p = os.path.join(folder, str(ref).replace('\\', '/'))
            if ref and os.path.exists(p):
                with open(p, 'rb') as fp:
                    if fp.read(4) == b'MOC3':
                        return 'live2d', '标准 Cubism 3/4 模型（.model3.json + .moc3），可动'
        except Exception:
            pass
    if m3 or moc3:
        return 'static', '找到 Cubism 3/4 描述或 .moc3，但引用不完整，只能静态显示'
    if m2 or moc:
        return 'static', ('Cubism 2 老模型（model.json + .moc）：当前渲染组件基于 Cubism SDK 5，'
                          '只支持 .moc3，因此以静态立绘显示')
    if imgs:
        return 'static', '包内是贴图/换装素材（非骨骼模型），以静态立绘显示'
    return 'none', '解包后没有可用的模型或贴图'
