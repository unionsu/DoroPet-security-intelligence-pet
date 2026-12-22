# -*- coding: utf-8 -*-
"""抓取 DoroPet 主窗口画面（PrintWindow PW_RENDERFULLCONTENT，GL 分层窗口专用）"""
import ctypes
import ctypes.wintypes as wt
import sys

import win32con  # noqa
from PIL import Image

u = ctypes.windll.user32
g = ctypes.windll.gdi32


def find_pet():
    out = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, wt.HWND, wt.LPARAM)
    def cb(hwnd, _):
        pid = wt.DWORD()
        u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value == TARGET_PID:
            buf = ctypes.create_unicode_buffer(256)
            u.GetWindowTextW(hwnd, buf, 256)
            r = wt.RECT()
            u.GetWindowRect(hwnd, ctypes.byref(r))
            out.append((hwnd, buf.value, r.left, r.top,
                        r.right - r.left, r.bottom - r.top))
        return True

    u.EnumWindows(cb, 0)
    return out


TARGET_PID = int(sys.argv[1])
SHOT = sys.argv[2] if len(sys.argv) > 2 else 'pet_shot.png'

wins = [w for w in find_pet() if w[4] > 20 and w[5] > 20]
print('窗口:', wins)
if not wins:
    sys.exit('没找到 DoroPet 主窗口')

hwnd, title, x, y, w, h = wins[0]
hdc = u.GetWindowDC(hwnd)
mem = g.CreateCompatibleDC(hdc)
bmp = g.CreateCompatibleBitmap(hdc, w, h)
g.SelectObject(mem, bmp)
ok = u.PrintWindow(hwnd, mem, 2)      # PW_RENDERFULLCONTENT
print('PrintWindow ok =', ok)

class BMIH(ctypes.Structure):
    _fields_ = [('biSize', ctypes.c_uint32), ('biWidth', ctypes.c_int32),
                ('biHeight', ctypes.c_int32), ('biPlanes', ctypes.c_uint16),
                ('biBitCount', ctypes.c_uint16), ('biCompression', ctypes.c_uint32),
                ('biSizeImage', ctypes.c_uint32), ('biXPelsPerMeter', ctypes.c_int32),
                ('biYPelsPerMeter', ctypes.c_int32), ('biClrUsed', ctypes.c_uint32),
                ('biClrImportant', ctypes.c_uint32), ('bmiColors', ctypes.c_uint32 * 3)]

bmi = BMIH(ctypes.sizeof(BMIH) - 12, w, -h, 1, 32, 0, 0, 0, 0, 0, 0)
buf = ctypes.create_string_buffer(w * h * 4)
g.GetDIBits(mem, bmp, 0, h, buf, ctypes.byref(bmi), 0)
img = Image.frombuffer('RGBA', (w, h), buf.raw, 'raw', 'BGRA', 0, 1)
img.save(SHOT)
print('已保存', SHOT, img.size)
