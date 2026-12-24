# -*- coding: utf-8 -*-
"""只读分析 .lnk 结构。"""
import struct, sys

LNK = sys.argv[1]
data = open(LNK, 'rb').read()
flags = struct.unpack_from('<I', data, 20)[0]
print('LinkFlags = 0x%08x' % flags)
names = {0:'IDList',1:'LinkInfo',2:'Name',3:'RelPath',4:'WorkDir',5:'Args',6:'Icon',7:'Unicode'}
for i in range(12):
    if flags & (1<<i): print('  bit',i,names.get(i,'?'),'=1')

pos = 76
if flags & (1<<0):
    sz = struct.unpack_from('<H', data, pos)[0]
    print('IDList size',sz,'at',pos)
    pos += 2 + sz
if flags & (1<<1):
    lsz = struct.unpack_from('<I', data, pos)[0]
    print('LinkInfo size',lsz,'at',pos)
    pos += lsz

def rd(pos):
    n = struct.unpack_from('<H', data, pos)[0]
    s = data[pos+2:pos+2+n*2].decode('utf-16le','ignore')
    return pos+2+n*2, s, n

str_start = pos
for label, bit in [('Name',2),('RelPath',3),('WorkDir',4),('Args',5),('Icon',6)]:
    if flags & (1<<bit):
        pos, s, n = rd(pos)
        print('%-8s @%d len=%d : %r' % (label, pos-2-n*2, n, s[:80]))
print('StringData end =', pos)
print('ExtraData starts =', pos, 'first4=', data[pos:pos+4].hex() if pos < len(data) else 'EOF')
