# -*- coding: utf-8 -*-
"""Whisper 识别子进程（独立进程，避免 Qt 与 ctranslate2 原生库冲突导致段错误）

两种通信方式：
1. 源码运行：stdin/stdout 每行一个 JSON（{"wav": "xxx.wav"} → {"text": "..."}）
2. 打包 exe 运行：带 --ipc-dir 参数时改用目录文件轮询
   —— 因为 Windows 窗口模式（无控制台）下子进程的 stdout 是空的，管道不可用：
   ready 文件表示模型加载完成；父进程写 req.json，本进程写 res.json。
"""
import json
import os
import sys
import time
import wave

os.environ.setdefault('HF_ENDPOINT', 'https://hf-mirror.com')

# 管道必须是 UTF-8，否则中文在 Windows 下按 GBK 输出会让父进程解码失败
try:
    sys.stdout.reconfigure(encoding='utf-8', newline='\n')
    sys.stdin.reconfigure(encoding='utf-8')
except Exception:
    pass

import numpy as np

_MODEL = None
_USE_VAD = False
_MODEL_DIR = None      # --model-dir 显式指定（打包版由主程序传入）
PROMPT = ('以下是普通话的句子，请用简体中文输出。常用词：'
          'Doro、桌宠、网页、浏览器、漏洞、SQL注入、XSS、'
          '恶意网站、防护、检测、脚本。')


def read_wav(path):
    """16bit 单声道 16k wav -> float32 numpy"""
    with wave.open(path, 'rb') as w:
        n = w.getnframes()
        raw = w.readframes(n)
        sr = w.getframerate()
    audio = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    if sr != 16000 and len(audio) > 1:
        n_out = int(len(audio) * 16000 / sr)
        audio = np.interp(np.linspace(0, len(audio) - 1, n_out),
                          np.arange(len(audio)), audio).astype(np.float32)
    return audio


def _model_dir():
    """优先用显式指定的模型目录，其次是打包自带的，最后退回按名字下载"""
    base = (os.path.dirname(sys.executable) if getattr(sys, 'frozen', False)
            else os.path.dirname(os.path.abspath(__file__)))
    for d in (_MODEL_DIR,
              os.path.join(getattr(sys, '_MEIPASS', base), 'models', 'faster-whisper-small'),
              os.path.join(base, 'models', 'faster-whisper-small')):
        if d and os.path.exists(os.path.join(d, 'model.bin')):
            return d
    return 'small'


def load_model():
    """加载识别模型（只做一次）"""
    global _MODEL, _USE_VAD
    if _MODEL is not None:
        return
    from faster_whisper import WhisperModel
    _MODEL = WhisperModel(_model_dir(), device='cpu', compute_type='int8')
    # Silero VAD 依赖 onnxruntime；打包版没带它时自动退化为「不做 VAD」
    # （静音裁剪本来由录音端的 RMS 检测完成，影响很小）
    try:
        import onnxruntime  # noqa: F401
        _USE_VAD = True
    except Exception:
        _USE_VAD = False


def transcribe(wav_path):
    """识别一个 wav，返回 {'text': ...}"""
    try:
        audio = read_wav(wav_path)
        segs, _ = _MODEL.transcribe(audio, language='zh', beam_size=2,
                                   vad_filter=_USE_VAD, initial_prompt=PROMPT)
        text = ''.join(s.text for s in segs).strip()
        if not text:      # VAD 可能把短句整段滤掉，关掉再试一次
            segs, _ = _MODEL.transcribe(audio, language='zh', beam_size=2,
                                        vad_filter=False, initial_prompt=PROMPT)
            text = ''.join(s.text for s in segs).strip()
        return {'text': text}
    except Exception as e:
        return {'text': '', 'error': f'{type(e).__name__}: {e}'}


# ---------------- 方式一：stdin / stdout ----------------
def run_stdio():
    load_model()
    print(json.dumps({'ready': True}), flush=True)
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except Exception:
            continue
        print(json.dumps(transcribe(req.get('wav', '')), ensure_ascii=False), flush=True)


# ---------------- 方式二：目录文件轮询（打包 exe 用） ----------------
def _parent_alive(ppid):
    """父进程是否还活着（避免桌宠退出后留下孤儿子进程占内存）"""
    if not ppid or os.name != 'nt':
        return True
    try:
        import ctypes
        k32 = ctypes.windll.kernel32
        h = k32.OpenProcess(0x1000, False, int(ppid))   # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        code = ctypes.c_ulong()
        k32.GetExitCodeProcess(h, ctypes.byref(code))
        k32.CloseHandle(h)
        return code.value == 259                         # STILL_ACTIVE
    except Exception:
        return True


def run_ipc(ipc_dir, parent_pid=0):
    os.makedirs(ipc_dir, exist_ok=True)
    req = os.path.join(ipc_dir, 'req.json')
    res = os.path.join(ipc_dir, 'res.json')
    ready = os.path.join(ipc_dir, 'ready')

    load_model()
    with open(ready, 'w', encoding='utf-8') as fp:
        fp.write('1')

    idle = 0
    while True:
        if os.path.exists(req):
            try:
                with open(req, encoding='utf-8') as fp:
                    data = json.load(fp)
            except Exception:
                data = {}
            try:
                os.remove(req)
            except OSError:
                pass
            out = transcribe(data.get('wav', ''))
            tmp = res + '.tmp'
            with open(tmp, 'w', encoding='utf-8') as fp:
                json.dump(out, fp, ensure_ascii=False)
            os.replace(tmp, res)          # 原子替换，父进程不会读到半个文件
            idle = 0
        else:
            idle += 1
            if idle % 40 == 0 and not _parent_alive(parent_pid):
                return                    # 桌宠已退出，子进程跟着退
            time.sleep(0.05)


def main():
    # ---- 打包 exe 是窗口模式，没有 stderr：把异常/原生崩溃写进日志 ----
    try:
        import faulthandler
        import traceback
        base = (os.path.dirname(sys.executable) if getattr(sys, 'frozen', False)
                else os.path.dirname(os.path.abspath(__file__)))
        logf = open(os.path.join(base, 'whisper_worker.log'), 'a', encoding='utf-8')
        faulthandler.enable(logf)
        sys.stderr = logf

        def _hook(t, v, tb):
            logf.write('\n===== %s =====\n' % time.strftime('%Y-%m-%d %H:%M:%S'))
            traceback.print_exception(t, v, tb, file=logf)
            logf.flush()
        sys.excepthook = _hook
    except Exception:
        pass

    argv = sys.argv[1:]
    global _MODEL_DIR
    if '--model-dir' in argv:
        k = argv.index('--model-dir')
        if k + 1 < len(argv):
            _MODEL_DIR = argv[k + 1]
    if '--ipc-dir' in argv:
        i = argv.index('--ipc-dir')
        d = argv[i + 1] if i + 1 < len(argv) else os.getcwd()
        ppid = 0
        if '--parent-pid' in argv:
            j = argv.index('--parent-pid')
            if j + 1 < len(argv):
                ppid = argv[j + 1]
        run_ipc(d, ppid)
    else:
        run_stdio()


if __name__ == '__main__':
    main()
