# -*- coding: utf-8 -*-
"""用 Live2DViewerEX 自带的 Cubism Core 直接解析 moc3（纯 ctypes，不会崩）。
用法: python probe_core.py <moc3路径> [dll路径]
"""
import ctypes
import sys

moc_path = sys.argv[1]
dll_path = sys.argv[2] if len(sys.argv) > 2 else (
    r'E:\SteamLibrary\steamapps\common\Live2DViewerEX\bin\exstudio'
    r'\exstudio_Data\Plugins\x86_64\Live2DCubismCore.dll')

data = open(moc_path, 'rb').read()
print('moc3:', moc_path)
print('  size =', len(data), ' ver byte =', data[4])

core = ctypes.CDLL(dll_path)
core.csmGetVersion.restype = ctypes.c_uint32
core.csmGetLatestMocVersion.restype = ctypes.c_uint32
core.csmGetMocVersion.restype = ctypes.c_uint32
core.csmGetMocVersion.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
core.csmHasMocConsistency.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
core.csmHasMocConsistency.restype = ctypes.c_int
core.csmReviveMocInPlace.restype = ctypes.c_void_p
core.csmReviveMocInPlace.argtypes = [ctypes.c_void_p, ctypes.c_uint32]

v = core.csmGetVersion()
print('  Core version: %d.%d.%d (raw 0x%08x)' % (v >> 16, (v >> 8) & 0xff, v & 0xff, v))
print('  Core latestMocVersion(enum):', core.csmGetLatestMocVersion())

# 64 字节对齐缓冲
buf = ctypes.create_string_buffer(len(data), 64)
ctypes.memmove(buf, data, len(data))
mv = core.csmGetMocVersion(ctypes.cast(buf, ctypes.c_void_p), len(data))
print('  moc3 fileVersion(enum):', mv)
ok = core.csmHasMocConsistency(ctypes.cast(buf, ctypes.c_void_p), len(data))
print('  csmHasMocConsistency:', bool(ok))
moc = core.csmReviveMocInPlace(ctypes.cast(buf, ctypes.c_void_p), len(data))
print('  csmReviveMocInPlace ->', hex(moc) if moc else 'NULL(拒绝)')
