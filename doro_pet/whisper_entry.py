# -*- coding: utf-8 -*-
"""语音识别子进程的打包入口（独立 exe，避免与 PyQt5 同包时 ctranslate2 崩溃）"""
import whisper_worker

if __name__ == '__main__':
    whisper_worker.main()
