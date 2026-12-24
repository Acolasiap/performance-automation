# -*- coding: utf-8 -*-
"""给 .lnk 加 CommandLineArguments（无 COM，直接改二进制）。"""
import struct, sys, os, shutil

LNK = sys.argv[1]
NEW_ARGS = "--remote-debugging-port=9222 --remote-allow-origins=*"
data = bytearray(open(LNK, 'rb').read())
flags = struct.unpack_from('<I', data, 20)[0]

if flags & (1 << 5):
    print('已有 Args 字段，跳过')
    sys.exit(0)

# 定位 StringData 起点：跳过 IDList + LinkInfo
pos = 76
if flags & (1 << 0):
    pos += 2 + struct.unpack_from('<H', data, pos)[0]
if flags & (1 << 1):
    pos += struct.unpack_from('<I', data, pos)[0]

def rd(p):
    n = struct.unpack_from('<H', data, p)[0]
    return p + 2 + n*2, n

# 依次跳过 Name / RelPath / WorkDir，Args 插在 WorkDir 之后
for bit in (2, 3, 4):
    if flags & (1 << bit):
        pos, _ = rd(pos)
args_pos = pos
seg = struct.pack('<H', len(NEW_ARGS)) + NEW_ARGS.encode('utf-16le')
data[args_pos:args_pos] = seg
# 置 bit5 (HasArguments)
data[20:24] = struct.pack('<I', flags | (1 << 5))

bak = LNK + '.bak-before-9222'
if not os.path.exists(bak):
    shutil.copy2(LNK, bak)
    print('备份:', bak)
open(LNK, 'wb').write(data)
print('已写入 Args @', args_pos, ':', NEW_ARGS)
