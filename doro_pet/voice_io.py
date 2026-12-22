# -*- coding: utf-8 -*-
"""Doro 语音输入 / 语音输出
- 语音输入：麦克风录音（sounddevice）→ 自动静音检测 → 交给独立子进程里的
  本地 Whisper 识别。放在子进程是因为 Qt 与 ctranslate2 在同进程会段错误。
- 语音输出：微软 Edge TTS 在线合成（国内直连可用），生成 mp3 后交给主窗口播放。
"""
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import wave

os.environ.setdefault('HF_ENDPOINT', 'https://hf-mirror.com')   # 模型镜像

from PyQt5.QtCore import QObject, pyqtSignal


class _LazyModule:
    """按需导入的重模块代理：第一次真正用到时才 import（省启动时间与内存）。"""

    def __init__(self, name):
        self._name = name
        self._mod = None

    def _load(self):
        if self._mod is None:
            import importlib
            self._mod = importlib.import_module(self._name)
        return self._mod

    def __getattr__(self, item):
        return getattr(self._load(), item)


np = _LazyModule('numpy')          # 只有录音 / 重采样才用得到
sd = _LazyModule('sounddevice')    # 只有开麦才用得到
HAS_MIC_LIB = None                 # None = 还没试过，用 mic_available() 判定


def mic_available():
    """sounddevice 能不能用（懒判定：真要开麦时才 import）。"""
    global HAS_MIC_LIB
    if HAS_MIC_LIB is None:
        try:
            import sounddevice  # noqa: F401
            HAS_MIC_LIB = True
        except Exception:
            HAS_MIC_LIB = False
    return HAS_MIC_LIB

BASE = os.path.dirname(os.path.abspath(__file__))
WORKER = os.path.join(BASE, 'whisper_worker.py')
TARGET_SR = 16000
TTS_VOICE = 'zh-CN-XiaoxiaoNeural'
CREATE_NO_WINDOW = 0x08000000 if os.name == 'nt' else 0


def _python_exe():
    """pythonw 启动时换成 python.exe，保证子进程管道正常"""
    exe = sys.executable or 'python'
    if os.path.basename(exe).lower().startswith('pythonw'):
        cand = os.path.join(os.path.dirname(exe), 'python.exe')
        if os.path.exists(cand):
            return cand
    return exe


def _worker_cmd():
    """识别子进程的启动命令：打包后用同目录的 DoroWhisper.exe（独立小 exe）"""
    if getattr(sys, 'frozen', False):
        base = os.path.dirname(sys.executable)
        for p in (os.path.join(base, 'DoroWhisper', 'DoroWhisper.exe'),
                  os.path.join(base, 'DoroWhisper.exe')):
            if os.path.exists(p):
                return [p]
        return [sys.executable, '--whisper-worker']   # 兜底
    return [_python_exe(), '-u', WORKER]


def _model_dir_arg():
    """把内置模型目录传给 DoroWhisper.exe（它在自己的 _internal 里看不到主程序的）"""
    base = os.path.dirname(sys.executable)
    for d in (os.path.join(getattr(sys, '_MEIPASS', base), 'models', 'faster-whisper-small'),
              os.path.join(base, 'models', 'faster-whisper-small')):
        if os.path.exists(os.path.join(d, 'model.bin')):
            return ['--model-dir', d]
    return []


def _resample(audio, sr_from, sr_to=TARGET_SR):
    if sr_from == sr_to or len(audio) < 2:
        return audio.astype(np.float32)
    n_out = int(len(audio) * sr_to / sr_from)
    return np.interp(np.linspace(0, len(audio) - 1, n_out),
                     np.arange(len(audio)), audio).astype(np.float32)


def _write_wav(path, audio, sr=TARGET_SR):
    data = np.clip(audio, -1.0, 1.0)
    pcm = (data * 32767).astype(np.int16)
    with wave.open(path, 'wb') as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm.tobytes())


# 虚拟/回环设备关键词（这些设备没有真实声音，必须跳过）
VIRTUAL_KEYS = ('pico', 'steam', 'virtual', 'cable', 'voicemeeter', 'wave',
                'stereo', '立体声混音', '声音映射器', 'sound mapper',
                'primary', '主声音', 'output')


def pick_input_device(hint=None):
    """挑一个有真实信号的麦克风：优先 WASAPI + Realtek/阵列；hint 可指定索引或名称片段"""
    if isinstance(hint, int):
        return hint
    try:
        devs = sd.query_devices()
        hosts = sd.query_hostapis()
    except Exception:
        return None
    best, best_score = None, -1
    for i, d in enumerate(devs):
        if d['max_input_channels'] < 1:
            continue
        name = d['name'].lower()
        api = hosts[d['hostapi']]['name'].lower()
        if hint and isinstance(hint, str) and hint.lower() in name:
            return i
        if any(k in name for k in VIRTUAL_KEYS):
            continue
        score = 0
        if 'wasapi' in api:
            score += 3
        elif 'mme' in api:
            score += 1
        if 'realtek' in name or '阵列' in name or 'array' in name:
            score += 2
        if score > best_score:
            best, best_score = i, score
    return best


class VoiceInput(QObject):
    """录音 → 静音检测自动停止 → 子进程 Whisper 转文字

    交互对齐常见桌面助手：按下立刻开麦（不等模型加载）、实时音量/计时、
    静音自动停、可取消；识别结果只回传文字，由界面填进输入框让用户确认再发。
    """
    finished = pyqtSignal(str)   # 识别文字；空串=取消/失败
    status = pyqtSignal(str)     # 状态提示（显示在聊天气泡里）
    level = pyqtSignal(float)    # 实时音量 0~1
    elapsed = pyqtSignal(float)  # 已录秒数
    state = pyqtSignal(str)      # idle / listening / transcribing

    def __init__(self, mic_hint=None):
        super().__init__()
        self.recording = False
        self.cancelled = False
        self.mic_hint = mic_hint
        self.max_seconds = 30
        self.silence_seconds = 1.2
        self._proc = None
        self._ready = False
        self._lock = threading.Lock()
        self._ipc = None      # 打包 exe 模式下的文件 IPC 目录
        self._ipc_seq = 0

    # ---------- 识别子进程管理 ----------
    def shutdown(self):
        """退出时收掉子进程与临时目录"""
        try:
            if self._proc is not None and self._proc.poll() is None:
                self._proc.kill()
        except Exception:
            pass
        if self._ipc:
            try:
                import shutil
                shutil.rmtree(self._ipc, ignore_errors=True)
            except Exception:
                pass

    def warm(self):
        """提前把识别引擎拉起来（后台），首次使用就不用等"""
        threading.Thread(target=self._ensure_worker, args=(False,), daemon=True).start()

    def _ensure_worker(self, verbose=True):
        with self._lock:
            if self._proc is not None and self._proc.poll() is None and self._ready:
                return True
            try:
                if self._proc is not None and self._proc.poll() is None:
                    self._proc.kill()
            except Exception:
                pass
            self._ready = False
            if verbose:
                self.status.emit('正在启动语音识别引擎（首次要加载模型，约几秒）…')
            env = dict(os.environ)
            env['HF_ENDPOINT'] = 'https://hf-mirror.com'
            env['PYTHONIOENCODING'] = 'utf-8'      # 子进程 stdout 强制 UTF-8
            env['PYTHONUTF8'] = '1'
            frozen = getattr(sys, 'frozen', False)
            try:
                if frozen:
                    # 窗口模式 exe 的 stdout 是空的，管道不可用 → 改用文件轮询
                    import tempfile
                    self._ipc = tempfile.mkdtemp(prefix='doro_ipc_')
                    self._proc = subprocess.Popen(
                        _worker_cmd() + ['--ipc-dir', self._ipc,
                                         '--parent-pid', str(os.getpid())]
                        + _model_dir_arg(),
                        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL, env=env,
                        creationflags=CREATE_NO_WINDOW)
                else:
                    self._proc = subprocess.Popen(
                        _worker_cmd(),
                        stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                        stderr=subprocess.DEVNULL, env=env,
                        encoding='utf-8', errors='replace', bufsize=1,
                        creationflags=CREATE_NO_WINDOW)
            except Exception as e:
                if verbose:
                    self.status.emit(f'语音引擎启动失败：{e}')
                return False
            if frozen:
                # 等 ready 文件（最多 90 秒：首次要加载 460MB 模型）
                ready = os.path.join(self._ipc, 'ready')
                t0 = time.time()
                while time.time() - t0 < 90:
                    if os.path.exists(ready):
                        self._ready = True
                        return True
                    if self._proc.poll() is not None:
                        break
                    time.sleep(0.2)
                if verbose:
                    self.status.emit('语音引擎加载失败（模型未就绪）')
                return False
            # 等 ready 行（最多 40 秒）
            t0 = time.time()
            while time.time() - t0 < 40:
                line = self._proc.stdout.readline()
                if not line:
                    break
                try:
                    msg = json.loads(line)
                except Exception:
                    continue
                if msg.get('ready'):
                    self._ready = True
                    return True
            if verbose:
                self.status.emit('语音引擎加载失败（检查 whisper_worker.py / 模型是否已下载）')
            return False

    def _transcribe_file(self, wav_path):
        if not self._ensure_worker():
            return ''
        try:
            if self._ipc:
                return self._transcribe_ipc(wav_path)
            self._proc.stdin.write(json.dumps({'wav': wav_path}) + '\n')
            self._proc.stdin.flush()
            line = self._proc.stdout.readline()
            if not line:
                self._ready = False
                return ''
            msg = json.loads(line)
            if msg.get('error'):
                self.status.emit(f'识别出错：{msg["error"]}')
            return (msg.get('text') or '').strip()
        except Exception:
            self._ready = False
            return ''

    def _transcribe_ipc(self, wav_path):
        """打包 exe 模式：写 req.json，轮询 res.json（模型加载慢，最多等 60 秒）"""
        req = os.path.join(self._ipc, 'req.json')
        res = os.path.join(self._ipc, 'res.json')
        try:
            if os.path.exists(res):
                os.remove(res)
        except OSError:
            pass
        tmp = req + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as fp:
            json.dump({'wav': wav_path}, fp)
        os.replace(tmp, req)
        t0 = time.time()
        while time.time() - t0 < 60:
            if os.path.exists(res):
                try:
                    with open(res, encoding='utf-8') as fp:
                        msg = json.load(fp)
                except Exception:
                    time.sleep(0.1)
                    continue
                try:
                    os.remove(res)
                except OSError:
                    pass
                if msg.get('error'):
                    self.status.emit(f'识别出错：{msg["error"]}')
                return (msg.get('text') or '').strip()
            if self._proc is None or self._proc.poll() is not None:
                self._ready = False
                return ''
            time.sleep(0.1)
        self.status.emit('识别超时，请再试一次')
        return ''

    # ---------- 录音 ----------
    def start(self):
        if self.recording:
            return
        if not mic_available():
            self.status.emit('（缺语音库：pip install sounddevice；可继续用文字输入）')
            self.state.emit('idle')
            self.finished.emit('')
            return
        self.cancelled = False
        self.recording = True
        self.state.emit('listening')
        # 立刻开麦：模型预热在后台线程进行，绝不让用户对着没反应的麦克风说话
        threading.Thread(target=self._run, daemon=True).start()

    def stop(self):
        """说完了：结束录音并送识别"""
        self.recording = False

    def cancel(self):
        """取消：丢弃这段录音，不识别、不填输入框"""
        self.cancelled = True
        self.recording = False

    def _run(self):
        frames = []
        spoke = False
        peak = 0.0
        quiet = 0.0
        noise = 0.0          # 环境噪声底
        n_blocks = 0
        t0 = time.time()

        def cb(indata, n, t, st):
            nonlocal spoke, quiet, peak, noise, n_blocks
            if not self.recording:
                raise sd.CallbackStop
            mono = indata[:, 0].astype(np.float32)
            frames.append(mono.copy())
            rms = float(np.sqrt(np.mean(mono ** 2)))
            peak = max(peak, rms)
            n_blocks += 1
            try:
                self.level.emit(min(1.0, rms * 8))
            except Exception:
                pass
            # 前 0.4 秒当噪声底，之后门限随噪声自适应（至少 0.015）
            if n_blocks <= 8:
                noise = max(noise, rms)
                return
            thr = max(0.008, noise * 1.6)
            if rms > thr:
                spoke = True
                quiet = 0.0
            elif spoke:
                quiet += n / self._sr

        # 挑真实麦克风（跳过 Pico / Steam / 立体声混音等虚拟设备）
        try:
            self.dev = pick_input_device(self.mic_hint)
            info = sd.query_devices(self.dev, kind='input')
            self._sr = int(info.get('default_samplerate') or 48000)
        except Exception as e:
            self.status.emit(f'找不到可用麦克风：{e}（检查 Windows 隐私设置 → 麦克风）')
            self.recording = False
            self.state.emit('idle')
            self.finished.emit('')
            return
        self.status.emit(f'🎤 正在聆听…（{info["name"]}；说完停顿一下自动结束，也可松手/再点一下结束）')
        try:
            with sd.InputStream(samplerate=self._sr, channels=1, dtype='float32',
                                blocksize=int(self._sr * 0.05), callback=cb,
                                device=self.dev):
                while (self.recording and quiet < self.silence_seconds
                       and time.time() - t0 < self.max_seconds):
                    try:
                        self.elapsed.emit(time.time() - t0)
                    except Exception:
                        pass
                    time.sleep(0.1)
        except Exception as e:
            self.status.emit(f'录音失败：{e}')
            self.recording = False
            self.state.emit('idle')
            self.finished.emit('')
            return

        self.recording = False
        if self.cancelled:
            self.status.emit('已取消录音')
            self.state.emit('idle')
            self.finished.emit('')
            return
        audio = np.concatenate(frames) if frames else np.zeros(1, np.float32)
        if peak < 0.004 or len(audio) < self._sr * 0.3:
            self.status.emit(f'（没听到声音，取消啦｜麦克风峰值 {peak:.3f}；可在设置里换设备）')
            self.state.emit('idle')
            self.finished.emit('')
            return

        self.status.emit('识别中…（首次要加载本地模型，稍等几秒）')
        self.state.emit('transcribing')
        if not self._ensure_worker():
            self.state.emit('idle')
            self.finished.emit('')
            return
        # 音量归一（小声说话也能识别）
        peak_amp = float(np.max(np.abs(audio))) or 1e-6
        if peak_amp < 0.5:
            audio = audio * min(4.0, 0.6 / peak_amp)
        audio = _resample(audio, self._sr)
        wav_path = os.path.join(tempfile.gettempdir(),
                                f'doro_mic_{int(time.time() * 1000)}.wav')
        try:
            _write_wav(wav_path, audio)
        except Exception as e:
            self.status.emit(f'写音频失败：{e}')
            self.state.emit('idle')
            self.finished.emit('')
            return
        text = self._transcribe_file(wav_path)
        try:
            os.remove(wav_path)
        except OSError:
            pass
        if self.cancelled:
            self.state.emit('idle')
            self.finished.emit('')
            return
        if not text:
            self.status.emit('（没听清，再说一次试试～）')
        self.state.emit('idle')
        self.finished.emit(text)


class Speaker(QObject):
    """文字 → Edge TTS mp3 → 主窗口 QMediaPlayer 播放"""
    playReady = pyqtSignal(str)   # mp3 文件路径

    def __init__(self):
        super().__init__()
        self.enabled = True
        self._busy = False

    def speak(self, text, force=False):
        """force=True 用于告警等高优先级播报：忙碌时也照播（会打断当前语音）"""
        if not self.enabled:
            return
        if self._busy and not force:
            return
        clean = re.sub(r'<[^>]+>', '', text)
        clean = re.sub(r'\s+', ' ', clean).strip()
        if not clean:
            return
        self._busy = True
        threading.Thread(target=self._run, args=(clean[:220],), daemon=True).start()

    def _run(self, text):
        try:
            import asyncio
            import edge_tts

            async def gen():
                c = edge_tts.Communicate(text, TTS_VOICE)
                # 每次用独立文件名，避免“插播”时两个线程写同一个 mp3 冲突
                path = os.path.join(
                    tempfile.gettempdir(), f'doro_tts_{int(time.time() * 1000)}.mp3')
                await c.save(path)
                return path

            path = asyncio.run(gen())
            self.playReady.emit(path)
            # 清理 10 分钟前的旧音频，防止临时目录堆积
            try:
                for fn in os.listdir(tempfile.gettempdir()):
                    if fn.startswith('doro_tts_') and fn.endswith('.mp3'):
                        fp = os.path.join(tempfile.gettempdir(), fn)
                        if time.time() - os.path.getmtime(fp) > 600:
                            os.remove(fp)
            except OSError:
                pass
        except Exception:
            # v2.9.9：edge-tts 要联网，断网时退回 Windows 自带 SAPI 合成 wav
            try:
                import doro_plus as dp
                ok, out = dp.offline_tts(text)
                if ok:
                    self.playReady.emit(out)
            except Exception:
                pass
        finally:
            self._busy = False
