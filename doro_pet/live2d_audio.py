# -*- coding: utf-8 -*-
"""Live2D 模型包自带语音 / 台词的解析与播放

标准 Cubism 3/4 的 .model3.json 里，每个动作可以带一个 Sound 字段：

    "FileReferences": {
        "Motions": {
            "TapBody": [
                {"File": "motions/tap.motion3.json",
                 "Sound": "sounds/hello.wav",
                 "Text":  "你好呀～"}
            ]
        }
    }

Cubism 2 的 .model.json 用的是小写 file / sound。Live2DViewerEX 的 .lpk
把资源名改成 md5 哈希后再加密，所以本模块同时负责：
- 把 Sound 引用（可能是哈希名、可能缺扩展名、可能带目录）还原成本机真实文件
- 扫描包内散落的 wav/mp3/ogg 等音频，供静态降级模型随机播放
- 用独立的 QMediaPlayer 播放，不抢占 Doro 的 TTS 播报通道

只读取用户本机导入的模型，不联网、不下载、不改原文件。
"""
import json
import os
import random
import threading

AUDIO_EXTS = ('.wav', '.mp3', '.ogg', '.flac', '.m4a', '.aac', '.wma')
_TEXT_KEYS = ('Text', 'text', 'Caption', 'caption', 'Subtitle', 'subtitle',
              'Description', 'description')


def model_dir(rel):
    """相对路径 → 模型所在文件夹（与 live2d_view.MODEL_ROOT 保持一致）"""
    import live2d_view
    p = live2d_view.model_path(rel)
    return p if os.path.isdir(p) else os.path.dirname(p)


def _model_jsons(folder):
    out = []
    if not os.path.isdir(folder):
        return out
    for base, _, files in os.walk(folder):
        for f in files:
            low = f.lower()
            if low.endswith(('.model3.json', '.model.json')):
                out.append(os.path.join(base, f))
    return sorted(out)


def _iter_motions(obj):
    """兼容 Cubism 3/4 与 Cubism 2 的 motions 结构，产出 (组名, 序号, 条目)"""
    refs = obj.get('FileReferences') or {}
    motions = refs.get('Motions') or obj.get('motions') or {}
    if not isinstance(motions, dict):
        return
    for group, items in motions.items():
        if isinstance(items, dict):
            items = [items]
        if not isinstance(items, list):
            continue
        for no, it in enumerate(items):
            if isinstance(it, dict):
                yield str(group), no, it


def describe(rel):
    """扫描一个模型 → {dir, bound, sounds, captions, formats}

    bound: [{'group','no','sound','text','file','path'}]，path 为已还原的绝对路径
    """
    d = model_dir(rel)
    bound, sounds, captions = [], [], []
    if os.path.isdir(d):
        for base, _, files in os.walk(d):
            for f in files:
                if f.lower().endswith(AUDIO_EXTS):
                    sounds.append(os.path.join(base, f))
    sounds.sort()
    for mj in _model_jsons(d):
        try:
            obj = json.load(open(mj, encoding='utf-8-sig'))
        except Exception:
            continue
        if not isinstance(obj, dict):
            continue
        root = os.path.dirname(mj)
        for group, no, it in _iter_motions(obj):
            sound = it.get('Sound') or it.get('sound') or ''
            text = ''
            for k in _TEXT_KEYS:
                if it.get(k):
                    text = str(it[k])
                    break
            if not (sound or text):
                continue
            path = resolve_sound(rel, sound, root) if sound else ''
            bound.append({'group': group, 'no': no,
                          'sound': str(sound), 'text': text,
                          'file': str(it.get('File') or it.get('file') or ''),
                          'path': path})
            if text:
                captions.append(text)
    formats = sorted({os.path.splitext(s)[1].lower() for s in sounds})
    return {'dir': d, 'bound': bound, 'sounds': sounds,
            'captions': captions, 'formats': formats}


def resolve_sound(rel, ref, root=None):
    """Sound 字段 → 本机文件。

    兼容三种常见坑：
    1) 引用带目录，但 .lpk 解包后所有资源被平铺到同一层
    2) 引用是 md5 哈希 / 带 .bin3，实际文件已还原成 .wav/.mp3
    3) 引用没写扩展名，或大小写与磁盘不一致
    """
    ref = str(ref or '').strip().replace('\\', '/')
    if not ref:
        return ''
    roots = [r for r in (root, model_dir(rel), os.path.dirname(model_dir(rel)))
             if r and os.path.isdir(r)]
    cands = [ref, os.path.basename(ref)]
    stem = os.path.splitext(os.path.basename(ref))[0]
    for ext in AUDIO_EXTS:
        cands.append(stem + ext)
    for r in roots:
        for c in cands:
            p = os.path.normpath(os.path.join(r, c))
            if os.path.isfile(p):
                return p
    # 最后做一次大小写不敏感的递归查找（Windows 不敏感，跨盘/网络盘可能敏感）
    wanted = {c.lower() for c in cands}
    for r in roots:
        for base, _, files in os.walk(r):
            for f in files:
                if f.lower() in wanted:
                    return os.path.join(base, f)
    return ''


def pick_motion_sound(rel, group, no):
    """按动作组 / 序号取绑定的语音（live2d-py 的 onStart 回调会给出这两个值）"""
    for b in describe(rel).get('bound', []):
        if b['group'] == group and b['no'] == no and b['path']:
            return b['path']
    return ''


def pick_any_sound(rel, last=''):
    """静态降级 / 没写 Sound 时，从包内音频里随机挑一条（避免连着重复）"""
    sounds = describe(rel).get('sounds', [])
    if not sounds:
        return ''
    pool = [s for s in sounds if s != last] or sounds
    return random.choice(pool)


class ModelVoice:
    """模型语音播放器：QtMultimedia 优先，缺组件时 wav 用 winsound 兜底。

    与 Doro 自己的 TTS 播放器相互独立；TTS 播报（安全告警）优先级更高，
    由调用方在播放前判断。
    """

    def __init__(self):
        self.volume = 0.7
        self.player = None
        self._QUrl = None
        self._QMediaContent = None
        self._QMediaPlayer = None
        try:
            from PyQt5.QtWidgets import QApplication
            from PyQt5.QtCore import QUrl
            from PyQt5.QtMultimedia import QMediaPlayer, QMediaContent
            if QApplication.instance() is not None:
                self.player = QMediaPlayer()
                self._QUrl = QUrl
                self._QMediaContent = QMediaContent
                self._QMediaPlayer = QMediaPlayer
        except Exception:
            self.player = None

    def set_volume(self, v):
        try:
            self.volume = max(0.0, min(1.0, float(v)))
        except Exception:
            self.volume = 0.7
        if self.player is not None:
            try:
                self.player.setVolume(int(round(self.volume * 100)))
            except Exception:
                pass

    def is_playing(self):
        if self.player is None:
            return False
        try:
            return self.player.state() == self._QMediaPlayer.PlayingState
        except Exception:
            return False

    def stop(self):
        if self.player is not None:
            try:
                self.player.stop()
            except Exception:
                pass

    def play(self, path):
        """播放一个音频文件 → (ok, 说明)"""
        if not path or not os.path.isfile(path):
            return False, '语音文件不存在'
        if self.player is not None:
            try:
                self.player.setMedia(self._QMediaContent(
                    self._QUrl.fromLocalFile(os.path.abspath(path))))
                self.player.setVolume(int(round(self.volume * 100)))
                self.player.play()
                return True, os.path.basename(path)
            except Exception as e:
                return False, '播放组件异常：%s' % e
        # 兜底：winsound 只支持 wav，且会阻塞，所以放后台线程
        if not path.lower().endswith('.wav'):
            return False, '缺 QtMultimedia，非 wav 音频无法播放'
        try:
            import winsound
            threading.Thread(
                target=lambda: winsound.PlaySound(
                    path, winsound.SND_FILENAME | winsound.SND_ASYNC),
                daemon=True).start()
            return True, os.path.basename(path)
        except Exception as e:
            return False, '播放失败：%s' % e
