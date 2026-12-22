# -*- coding: utf-8 -*-
"""Live2D 形象支持（参考 Live2D Cubism + Wallpaper Engine 的桌宠交互）

- 导入 Cubism 3/4 模型包（*.model3.json + *.moc3 + textures/）到用户目录，支持多模型切换
- 用 live2d-py 在 QOpenGLWidget 里原生渲染：呼吸、眨眼、视线跟随、点击随机动作
- 缩放 / 不透明度 / 鼠标穿透 / 闲置降帧，均可在设置中心调
- 渲染组件不可用时降级：用模型包里的立绘贴图静态显示，绝不白屏
"""
import json
import os
import shutil

from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtGui import QPixmap, QPainter, QSurfaceFormat
from PyQt5.QtWidgets import QOpenGLWidget, QWidget

import config_manager as cm
import lpk_import
import live2d_audio

MODEL_ROOT = os.path.join(cm.APP_DIR, 'live2d')
W, H = 480, 680                      # Live2D 画布尺寸（放大版界面）

# 渲染库（live2d-py + PyOpenGL）只在真的要用 Live2D 形象时才导入：
# 启动省掉约 0.4 秒和 10MB 内存，用像素形象的用户完全用不到。
live2d = None
GL = None
HAS_LIVE2D = None                   # None = 还没试过
LIVE2D_ERR = ''


def _ensure():
    """第一次真正要用 Live2D 时才导入渲染库。"""
    global live2d, GL, HAS_LIVE2D, LIVE2D_ERR
    if HAS_LIVE2D is None:
        try:
            import live2d as _l2d
            from OpenGL import GL as _GL
            live2d, GL, HAS_LIVE2D, LIVE2D_ERR = _l2d, _GL, True, ''
        except Exception as e:       # 打包时若未带渲染库，走静态降级
            live2d = None
            GL = None
            HAS_LIVE2D = False
            LIVE2D_ERR = str(e)
    return HAS_LIVE2D


def available():
    return _ensure()


def unavailable_reason():
    _ensure()
    return LIVE2D_ERR


def ensure_root():
    os.makedirs(MODEL_ROOT, exist_ok=True)
    return MODEL_ROOT


# ---------------------------------------------------------------- 模型管理
def _find_model_json(folder):
    """只认 Cubism 3/4 的 .model3.json：SDK 5 不能驱动 Cubism 2 的 .moc。
    一个包里有多个描述文件时（如 Live2DViewerEX 解包结果），
    选「内容最丰富」的那个：动作组多者优先，其次带 HitAreas 的。"""
    cands = []
    try:
        names = [n for n in sorted(os.listdir(folder))
                 if n.lower().endswith('.model3.json')]
    except Exception:
        return None
    for name in names:
        p = os.path.join(folder, name)
        try:
            d = json.load(open(p, encoding='utf-8-sig'))
            fr = d.get('FileReferences') or {}
            n_motion = sum(len(v) for v in (fr.get('Motions') or {}).values()
                           if isinstance(v, list))
            hit = 1 if d.get('HitAreas') else 0
            cands.append((n_motion, hit, p))
        except Exception:
            cands.append((0, 0, p))
    return max(cands)[2] if cands else None


def _image_area(path):
    """不依赖 QPixmap：没有 QApplication 时创建 QPixmap 会让进程直接崩掉"""
    try:
        with open(path, 'rb') as fp:
            h = fp.read(26)
        if h[:4] == b'\x89PNG' and len(h) >= 24:
            return int.from_bytes(h[16:20], 'big') * int.from_bytes(h[20:24], 'big')
    except Exception:
        pass
    try:
        return os.path.getsize(path)      # 非 PNG：用体积近似
    except Exception:
        return 0


def _largest_image(folder):
    """选最像「完整立绘」的一张图：优先不透明占比高的，其次面积大的。
    纯按面积选会选中 atlas 部件图集（透明区多），显示成满屏碎片。"""
    cands = []
    for base, _, files in os.walk(folder):
        for f in files:
            if f.lower().endswith(('.png', '.jpg', '.webp')):
                p = os.path.join(base, f)
                op, area = _portrait_score(p)
                cands.append((op, area, p))
    if not cands:
        return ''
    pool = [c for c in cands if c[0] >= 0.6] or cands
    pool.sort(key=lambda c: (round(c[0], 2), c[1]), reverse=True)
    return pool[0][2]


MOC3_OK_VERSIONS = (1, 2, 3, 4, 5)
# moc3 头部第 5 字节是「格式版本枚举」（与 Cubism Core 的 csmGetMocVersion 返回值一致）：
#   1 = Cubism 3.0~3.2   2 = Cubism 3.3   3 = Cubism 4.0~4.1   4 = Cubism 4.2   5 = Cubism 5.0+
# Cubism Core 5 向下兼容以上全部版本（旧模型可以完整驱动，动作/物理/语音都在）。
# 真正危险的是损坏的 moc3（C++ 层段错误，拦不住），由 probe_model 探针兜底。


def moc3_supported(model3_path):
    """预检 moc3 头：magic 与版本字节合法才允许进渲染。
    注意：老格式（v1/v2 = Cubism 3.x）是被 SDK 5 支持的，不再降级。"""
    try:
        d = json.load(open(model3_path, encoding='utf-8'))
        ref = (d.get('FileReferences') or {}).get('Moc') or ''
        if not ref:
            return False, '模型描述里没有 Moc 字段'
        p = os.path.join(os.path.dirname(model3_path), ref)
        if not os.path.exists(p):
            return False, '缺少模型主体文件：' + ref
        with open(p, 'rb') as fp:
            head = fp.read(5)
        if head[:4] != b'MOC3':
            return False, '模型主体不是 .moc3 格式（可能是 Cubism 2 的 .moc）'
        if head[4] not in MOC3_OK_VERSIONS:
            return False, 'moc3 头部损坏或版本无法识别（v%d），交给渲染组件会闪退' % head[4]
        return True, ''
    except Exception as e:
        return False, '读取模型信息失败：%s' % e


def _validate(folder, model_json):
    """检查 moc / 贴图是否齐全"""
    try:
        d = json.load(open(model_json, encoding='utf-8'))
    except Exception as e:
        return f'模型描述文件不是合法 JSON：{e}'
    ref = (d.get('FileReferences') or {}).get('Moc') or d.get('model') or ''
    if ref and not os.path.exists(os.path.join(folder, ref)):
        return f'缺少模型主体文件：{ref}'
    texs = (d.get('FileReferences') or {}).get('Textures') or d.get('textures') or []
    if texs:
        miss = [t for t in texs if not os.path.exists(os.path.join(folder, t))]
        if miss:
            return '缺少贴图：' + '、'.join(miss[:3])
    return None


def import_model(path):
    """导入 .model3.json 或整个模型文件夹 → 返回 (相对路径, 错误)"""
    if not path or not os.path.exists(path):
        return None, '路径不存在'
    if lpk_import.is_lpk_source(path):
        rel, _mode, note = import_lpk(path)
        return rel, None if rel else note
    src_dir = path if os.path.isdir(path) else os.path.dirname(path)
    mj = path if path.lower().endswith('.model3.json') else _find_model_json(src_dir)
    if not mj or not os.path.exists(mj):
        if lpk_import.ENC_REF.search(str(path)) or any(
                f.lower().endswith('.lpk') for f in os.listdir(src_dir) if os.path.isfile(os.path.join(src_dir, f))):
            return None, ('这是 Live2DViewerEX 的 .lpk 包，请改用「导入 Live2DViewerEX 包」按钮，'
                          '或先把包解成标准 Cubism 模型文件夹。')
        old = [f for f in os.listdir(src_dir) if f.lower().endswith('.model.json')]
        if old:
            return None, ('这是 Cubism 2 的 .model.json + .moc 老模型；当前渲染组件基于 Cubism SDK 5，'
                          '只支持 .model3.json + .moc3。请换用新版模型包。')
        return None, '没找到 .model3.json（Cubism 3/4 标准模型包）'
    ok, why = moc3_supported(mj)
    if not ok:
        return None, why + '。可改用「导入 Live2DViewerEX 包」按钮（损坏模型会自动转静态立绘）。'
    err = _validate(src_dir, mj)
    if err:
        return None, err
    name = os.path.splitext(os.path.splitext(os.path.basename(mj))[0])[0] or 'model'
    dst = os.path.join(ensure_root(), name)
    try:
        if os.path.isdir(dst):
            shutil.rmtree(dst, ignore_errors=True)
        shutil.copytree(src_dir, dst)
    except Exception as e:
        return None, f'复制失败：{e}'
    rel = os.path.join(name, os.path.basename(mj))
    if not os.path.exists(os.path.join(MODEL_ROOT, rel)):
        return None, '导入后找不到模型文件'
    return rel, None


def import_lpk(path):
    """导入 Live2DViewerEX 包 → (相对路径, 模式 live2d/static/none, 说明)"""
    import re as _re
    name = _re.sub(r'[\\/<>:"|?*]', '_', os.path.basename(
        os.path.dirname(path) if os.path.isfile(path) else path.rstrip('/\\'))) or 'lpk'
    tmp = os.path.join(ensure_root(), '_unpack_' + name)
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        folder, report = lpk_import.unpack(path, tmp)
        mode, note = lpk_import.classify(folder)
        if mode == 'none':
            shutil.rmtree(tmp, ignore_errors=True)
            return None, mode, note
        label = _re.sub(r'[\\/<>:"|?*]', '_', str(report.get('title') or name)) or name
        dst = os.path.join(ensure_root(), label)
        shutil.rmtree(dst, ignore_errors=True)
        shutil.move(tmp, dst)
        if mode == 'live2d':
            mj = _find_model_json(dst)
            rel = os.path.join(label, os.path.basename(mj))
            ok, why = moc3_supported(os.path.join(MODEL_ROOT, rel))
            if not ok:
                # 头部损坏 / 缺文件的包：交给渲染组件是段错误（拦不住），
                # 退回静态立绘并说明原因，不能让程序崩掉。
                img = _largest_image(dst)
                if not img:
                    shutil.rmtree(dst, ignore_errors=True)
                    return None, 'none', why + '，且包内没有可用贴图'
                rel = os.path.relpath(img, MODEL_ROOT)
                mode = 'static'
                return rel, mode, note + '；' + why + '，已自动转为静态立绘'
        else:
            img = _largest_image(dst)
            if not img:
                shutil.rmtree(dst, ignore_errors=True)
                return None, 'none', '解包后没有可用贴图'
            rel = os.path.relpath(img, MODEL_ROOT)
        extra = f"（解密 {report['decrypted']} 个资源，共 {len(report['files'])} 个文件）"
        if report.get('audio'):
            extra += f"；检出 {report['audio']} 个配音/音效文件，可在形象页开启模型语音"
        return rel, mode, note + extra
    except Exception as e:
        shutil.rmtree(tmp, ignore_errors=True)
        return None, 'none', f'解包失败：{e}'

def list_models():
    out = []
    if not os.path.isdir(MODEL_ROOT):
        return out
    for d in sorted(os.listdir(MODEL_ROOT)):
        p = os.path.join(MODEL_ROOT, d)
        if not os.path.isdir(p) or d.startswith('_unpack_'):
            continue
        mj = _find_model_json(p)
        # 有 .model3.json 但旧版/损坏的 moc3 不能交给 SDK：与 import_lpk 的
        # 降级路径保持一致——按静态立绘列出（rel 指向选中的立绘图），
        # 否则导入返回的 rel（指向图片）与列表条目（指向 model3.json）不一致，
        # 设置中心下拉框会匹配不上，保存时把 live2d_model 写成空值，
        # 表现为「点保存没反应」。
        if mj and moc3_supported(mj)[0]:
            out.append((d, os.path.join(d, os.path.basename(mj)), mj))
        else:
            img = _largest_image(p)      # 静态形象（Cubism 2 / 旧版 moc3 / 纯贴图包）
            if img:
                out.append((d + '（静态）', os.path.relpath(img, MODEL_ROOT), img))
    return out


def model_path(rel):
    if not rel:
        return ''
    return rel if os.path.isabs(rel) else os.path.join(MODEL_ROOT, rel)


def _portrait_score(path):
    """立绘候选评分 → (不透明占比, 像素面积)。
    atlas（部件图集）有大量透明区，只按面积选会把图集当立绘，
    显示出来就是满屏碎片。用 QImage 解码采样统计不透明比例；
    解析失败时按「全不透明」处理，退回旧的面积排序。"""
    area = _image_area(path)
    try:
        from PyQt5.QtGui import QImage
        img = QImage(path)
        if not img.isNull():
            w, h = img.width(), img.height()
            step = max(1, min(w, h) // 48)
            total = op = 0
            for y in range(0, h, step):
                for x in range(0, w, step):
                    total += 1
                    if img.pixelColor(x, y).alpha() > 16:
                        op += 1
            if total:
                return (op / total, area)
    except Exception:
        pass
    return (1.0, area)


def preview_image(rel):
    """降级用的立绘：优先选「不透明占比高」的完整立绘，
    避免 atlas 部件图集（大量透明区）被误选后显示成满屏碎片。"""
    p = model_path(rel)
    root = p if os.path.isdir(p) else os.path.dirname(p)
    if not os.path.isdir(root):
        return ''
    cands = []
    for base, _, files in os.walk(root):
        for f in files:
            if f.lower().endswith(('.png', '.jpg', '.webp')):
                q = os.path.join(base, f)
                op, area = _portrait_score(q)
                cands.append((op, area, q))
    if not cands:
        return ''
    pool = [c for c in cands if c[0] >= 0.6] or cands
    pool.sort(key=lambda c: (round(c[0], 2), c[1]), reverse=True)
    return pool[0][2]


def delete_model(rel):
    name = rel.split(os.sep)[0] if rel else ''
    p = os.path.join(MODEL_ROOT, name)
    if name and os.path.isdir(p) and p.startswith(MODEL_ROOT):
        shutil.rmtree(p, ignore_errors=True)


# ---------------------------------------------------------------- 加载安全门禁
def ensure_model3_sanitized(model3_path):
    """渲染前确保 .model3.json 是「缩进重排」过的（幂等，一次即改）。

    Live2DViewerEX 导出的紧凑 JSON（含 Controllers / Motions 扩展结构）
    会触发渲染组件 CubismJson 解析器的 C++ 段错误；同样内容缩进重排后
    稳定。老版本导入的模型没有经过这一步，渲染前补做。"""
    try:
        raw = open(model3_path, encoding='utf-8-sig').read()
        if '\n ' in raw:            # 已是缩进格式
            return True
        obj = json.loads(raw)
        if not isinstance(obj, dict):
            return True
        tmp = model3_path + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as fp:
            fp.write(json.dumps(obj, ensure_ascii=False, indent=1))
        os.replace(tmp, model3_path)
        return True
    except Exception:
        return False


def probe_model(model3_abs, timeout=45):
    """子进程探针：用真实 GL 窗口把模型完整加载一遍（含随机动作）。

    损坏的 moc3 / 缺资源会让 C++ 层段错误，进程内 try/except 拦不住；
    放到一次性子进程里加载，崩了也只死探针，主程序安然无恙。
    结果缓存在模型目录 .doro_probe.json，模型文件变动后自动失效。
    返回 (能否安全渲染, 说明)。"""
    import subprocess
    import sys as _sys
    import time as _time
    if not model3_abs or not os.path.isfile(model3_abs):
        return False, '模型描述文件不存在'
    cache = os.path.join(os.path.dirname(model3_abs), '.doro_probe.json')
    try:
        m3_t = os.path.getmtime(model3_abs)
        c = json.load(open(cache, encoding='utf-8'))
        d = json.load(open(model3_abs, encoding='utf-8'))
        moc_t = os.path.getmtime(os.path.join(
            os.path.dirname(model3_abs),
            (d.get('FileReferences') or {}).get('Moc') or ''))
        if c.get('m3') == m3_t and c.get('moc') == moc_t:
            return bool(c.get('ok')), c.get('note') or ''
    except Exception:
        pass
    if getattr(_sys, 'frozen', False):
        cmd = [_sys.executable, '--l2d-probe', model3_abs]
    else:
        cmd = [_sys.executable, os.path.abspath(_sys.argv[0]),
               '--l2d-probe', model3_abs]
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=timeout)
        ok = r.returncode == 0
        note = 'probe rc=%d' % r.returncode
    except subprocess.TimeoutExpired:
        ok, note = False, '探针超时'
    except Exception as e:
        ok, note = False, '探针启动失败：%s' % e
    try:
        d = json.load(open(model3_abs, encoding='utf-8'))
        moc_t = os.path.getmtime(os.path.join(
            os.path.dirname(model3_abs),
            (d.get('FileReferences') or {}).get('Moc') or ''))
        with open(cache, 'w', encoding='utf-8') as fp:
            json.dump({'ok': ok, 'note': note, 'm3': os.path.getmtime(model3_abs),
                       'moc': moc_t}, fp)
    except Exception:
        pass
    return ok, note


def render_ready(rel):
    """渲染前的总门禁：sanitize + 探针。返回 (可渲染, 原因)。"""
    p = model_path(rel)
    if not str(rel).lower().endswith('.model3.json'):
        return True, ''                      # 静态立绘无风险
    ok, why = moc3_supported(p)
    if not ok:
        return False, why
    if not ensure_model3_sanitized(p):
        return False, '模型描述文件无法规范化'
    return probe_model(p)


# ---------------------------------------------------------------- 鼠标穿透
def set_click_through(hwnd, on):
    """WS_EX_TRANSPARENT：开启后桌宠不挡鼠标，托盘菜单仍可用"""
    try:
        import ctypes
        u = ctypes.windll.user32
        GWL_EXSTYLE, WS_EX_TRANSPARENT, WS_EX_LAYERED = -20, 0x20, 0x80000
        style = u.GetWindowLongW(int(hwnd), GWL_EXSTYLE)
        if on:
            u.SetWindowLongW(int(hwnd), GWL_EXSTYLE, style | WS_EX_TRANSPARENT | WS_EX_LAYERED)
        else:
            u.SetWindowLongW(int(hwnd), GWL_EXSTYLE, style & ~WS_EX_TRANSPARENT)
        return True
    except Exception:
        return False


# ---------------------------------------------------------------- 渲染画布
class Live2DCanvas(QOpenGLWidget):
    """嵌在 Pet 窗口里的 OpenGL 画布；鼠标事件交给父窗口 Pet 处理"""

    def __init__(self, parent, rel_path, fps=30):
        super().__init__(parent)
        self.rel_path = rel_path
        self.model = None
        self.ready = False
        self.error = ''
        self.fps = fps
        # 模型自带语音（.model3.json 的 Sound 字段）
        self.voice_enabled = True
        self.voice_fallback = False
        self.voice_callback = None
        self._audio_info = None
        self._last_sound = ''
        self.setFixedSize(W, H)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setAutoFillBackground(False)
        fmt = QSurfaceFormat()
        fmt.setAlphaBufferSize(8)
        fmt.setSamples(4)
        self.setFormat(fmt)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.update)
        self.timer.start(max(16, int(1000 / max(5, fps))))

    def initializeGL(self):
        if not _ensure():
            self.error = '渲染组件不可用'
            return
        try:
            # 双保险：旧版/损坏的 moc3 交给 SDK 是段错误不是异常，必须提前拦
            ok, why = moc3_supported(model_path(self.rel_path))
            if not ok:
                self.error = why
                return
            live2d.init()
            live2d.glInit()
            self.model = live2d.Model()
            self.model.LoadModelJson(model_path(self.rel_path))
            self.model.Resize(self.width(), self.height())
            try:
                self.model.SetAutoBreath(True)
                self.model.SetAutoBlink(True)
            except Exception:
                pass
            self.ready = True
        except Exception as e:
            self.error = f'模型加载失败：{e}'
            self.ready = False

    def resizeGL(self, w, h):
        if self.model and self.ready:
            try:
                self.model.Resize(w, h)
            except Exception:
                pass

    def paintGL(self):
        if GL is None:              # 渲染库不可用时直接跳过，避免空指针
            return
        GL.glClearColor(0, 0, 0, 0)
        GL.glClear(GL.GL_COLOR_BUFFER_BIT | GL.GL_DEPTH_BUFFER_BIT)
        GL.glEnable(GL.GL_BLEND)
        GL.glBlendFunc(GL.GL_SRC_ALPHA, GL.GL_ONE_MINUS_SRC_ALPHA)
        if self.model and self.ready:
            try:
                self.model.Update()
                self.model.Draw()
            except Exception as e:
                self.error = f'绘制失败：{e}'
                self.ready = False

    def set_fps(self, fps):
        self.fps = max(5, min(60, int(fps)))
        self.timer.setInterval(max(16, int(1000 / self.fps)))

    def set_model(self, rel):
        self.rel_path = rel
        self.ready = False
        self.model = None
        self._audio_info = None
        self._last_sound = ''
        self.update()   # 触发重绘；initializeGL 只在首次调用，需重建
        try:
            if _ensure() and self.context() and self.context().isValid():
                ok, why = moc3_supported(model_path(rel))
                if not ok:
                    self.error = why
                    return
                self.makeCurrent()
                self.model = live2d.Model()
                self.model.LoadModelJson(model_path(rel))
                self.model.Resize(self.width(), self.height())
                self.model.SetAutoBreath(True)
                self.model.SetAutoBlink(True)
                self.ready = True
                self.doneCurrent()
        except Exception as e:
            self.error = f'模型加载失败：{e}'

    def eye_track(self, gx, gy):
        """全局鼠标坐标 → 模型视线跟随（Wallpaper Engine 那种效果）"""
        if not self.ready:
            return
        try:
            g = self.window().geometry()
            x = (gx - g.left()) / max(1, g.width()) * 2 - 1
            y = (gy - g.top()) / max(1, g.height()) * 2 - 1
            self.model.Drag(max(-1, min(1, x)), max(-1, min(1, -y)))
        except Exception:
            pass

    # ---- 模型自带语音 ----
    def set_voice_options(self, enabled=True, fallback=False, callback=None):
        self.voice_enabled = bool(enabled)
        self.voice_fallback = bool(fallback)
        self.voice_callback = callback
        self._audio_info = None

    def _info(self):
        if self._audio_info is None:
            try:
                self._audio_info = live2d_audio.describe(self.rel_path)
            except Exception:
                self._audio_info = {'bound': [], 'sounds': [], 'captions': []}
        return self._audio_info

    def _on_motion_start(self, group, no):
        """live2d-py 的 StartRandomMotion 回调：拿到真正被选中的动作，音画才对得上"""
        try:
            if not (self.voice_enabled and self.voice_callback):
                return
            sound = ''
            try:
                sound = self.model.GetMotionSound(group, no) or ''
            except Exception:
                pass
            path = live2d_audio.resolve_sound(self.rel_path, sound) if sound else ''
            if path:
                self._last_sound = path
                try:
                    self.voice_callback(path, group, no)
                except Exception:
                    pass
            else:
                self._play_fallback()
        except Exception:
            pass                       # 回调来自 C++ 层，绝不把异常抛回渲染循环

    def _play_fallback(self):
        """没写 Sound 的模型：可选随机播包内音频（默认关，避免乱出声）"""
        if not (self.voice_enabled and self.voice_fallback and self.voice_callback):
            return
        path = live2d_audio.pick_any_sound(self.rel_path, self._last_sound)
        if path:
            self._last_sound = path
            try:
                self.voice_callback(path, '', -1)
            except Exception:
                pass

    def tap(self):
        """点一下触发随机动作，并同步播放该动作绑定的语音"""
        if not self.ready:
            self._play_fallback()
            return
        try:
            self.model.StartRandomMotion(priority=2, onStart=self._on_motion_start)
        except TypeError:          # 旧版 SDK 没有 onStart 回调
            try:
                self.model.StartRandomMotion(priority=2)
            except Exception:
                pass
            self._play_fallback()
        except Exception:
            self._play_fallback()


class StaticPreview(QWidget):
    """无渲染组件时的降级画布：直接画模型立绘，保持窗口尺寸一致"""
    def __init__(self, parent, rel):
        super().__init__(parent)
        self.rel = rel
        self.pm = QPixmap(preview_image(rel)) if rel else QPixmap()
        self.setFixedSize(W, H)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.voice_enabled = True
        self.voice_fallback = False
        self.voice_callback = None
        self._last_sound = ''

    def set_voice_options(self, enabled=True, fallback=False, callback=None):
        self.voice_enabled = bool(enabled)
        self.voice_fallback = bool(fallback)
        self.voice_callback = callback

    def tap(self):
        """静态立绘不会动，但包里带配音时点击仍能出声"""
        if not (self.voice_enabled and self.voice_callback):
            return
        path = live2d_audio.pick_any_sound(self.rel, self._last_sound)
        if path:
            self._last_sound = path
            try:
                self.voice_callback(path, '', -1)
            except Exception:
                pass

    def paintEvent(self, e):
        if self.pm.isNull():
            return
        p = QPainter(self)
        pm = self.pm.scaled(self.width(), self.height(), Qt.KeepAspectRatio,
                            Qt.SmoothTransformation)
        p.drawPixmap((self.width() - pm.width()) // 2,
                     (self.height() - pm.height()) // 2, pm)
