# -*- coding: utf-8 -*-
"""抓取 DoroPet 指定 PID 的所有可见窗口（PrintWindow PW_RENDERFULLCONTENT）"""
import ctypes
import ctypes.wintypes as wt
import sys

u = ctypes.windll.user32
g = ctypes.windll.gdi32


def find_wins(pid):
    out = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, wt.HWND, wt.LPARAM)
    def cb(hwnd, _):
        p = wt.DWORD()
        u.GetWindowThreadProcessId(hwnd, ctypes.byref(p))
        if p.value == pid and u.IsWindowVisible(hwnd):
            buf = ctypes.create_unicode_buffer(256)
            u.GetWindowTextW(hwnd, buf, 256)
            r = wt.RECT()
            u.GetWindowRect(hwnd, ctypes.byref(r))
            out.append((hwnd, buf.value, r.left, r.top,
                        r.right - r.left, r.bottom - r.top))
        return True

    u.EnumWindows(cb, 0)
    return out


class BMIH(ctypes.Structure):
    _fields_ = [('biSize', ctypes.c_uint32), ('biWidth', ctypes.c_int32),
                ('biHeight', ctypes.c_int32), ('biPlanes', ctypes.c_uint16),
                ('biBitCount', ctypes.c_uint16), ('biCompression', ctypes.c_uint32),
                ('biSizeImage', ctypes.c_uint32), ('biXPelsPerMeter', ctypes.c_int32),
                ('biYPelsPerMeter', ctypes.c_int32), ('biClrUsed', ctypes.c_uint32),
                ('biClrImportant', ctypes.c_uint32), ('bmiColors', ctypes.c_uint32 * 3)]


def grab(hwnd, w, h, path):
    hdc = u.GetWindowDC(hwnd)
    mem = g.CreateCompatibleDC(hdc)
    bmp = g.CreateCompatibleBitmap(hdc, w, h)
    g.SelectObject(mem, bmp)
    ok = u.PrintWindow(hwnd, mem, 2)
    bmi = BMIH(ctypes.sizeof(BMIH) - 12, w, -h, 1, 32, 0, 0, 0, 0, 0, 0)
    buf = ctypes.create_string_buffer(w * h * 4)
    g.GetDIBits(mem, bmp, 0, h, buf, ctypes.byref(bmi), 0)
    from PIL import Image
    img = Image.frombuffer('RGBA', (w, h), buf.raw, 'raw', 'BGRA', 0, 1)
    img.save(path)
    return ok, img.size


if __name__ == '__main__':
    pid = int(sys.argv[1])
    prefix = sys.argv[2] if len(sys.argv) > 2 else 'win'
    wins = [w for w in find_wins(pid) if w[4] > 20 and w[5] > 20]
    print('窗口:', wins)
    for i, (hwnd, title, x, y, w, h) in enumerate(wins):
        ok, size = grab(hwnd, w, h, f'{prefix}_{i}.png')
        print(f'  #{i} title={title!r} rect=({x},{y},{w},{h}) saved={size} ok={ok}')
