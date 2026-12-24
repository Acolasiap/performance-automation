# -*- coding: utf-8 -*-
"""生成最小 MEI/PYZ 假 exe 与假 code object，供离线单测使用。

不读取任何真实生产 exe，不写生产路径。
"""
import marshal
import struct
import zlib

MAGIC = b"MEI\014\013\012\013\016"
PYZ_MAGIC4 = bytes.fromhex("cb0d0d0a")


def make_code_with_nested(name='outer', inner_name='_record_verdict', consts=('sentinel',)):
    inner = compile('def %s():\n    return %r\n' % (inner_name, consts[0]), '<fake>', 'exec').co_consts[0]
    outer = compile('def %s():\n    return 1\n' % name, '<fake>', 'exec').co_consts[0]
    return outer.replace(co_consts=outer.co_consts + (inner,))


def make_pyz(modules, magic4=PYZ_MAGIC4, header=b''):
    """modules: {module_name: code_object} -> PYZ 字节。"""
    body = bytearray(b'\0' * 5)
    pos = 17
    toc = []
    for name, co in modules.items():
        blob = zlib.compress((header or (magic4 + b'\0' * 12)) + marshal.dumps(co), 9)
        toc.append((name, (0, pos, len(blob))))
        body.extend(blob)
        pos += len(blob)
    # 注意：PyInstaller PYZ 头 12 字节 + body 前 5 字节占位 = 17，
    # 上面 pos 从 17 起算并在循环内递增，故 TOC 偏移为最终 pos。
    return b'PYZ\0' + magic4 + struct.pack('!i', pos) + bytes(body) + marshal.dumps(toc)


def make_exe(pyz, entries=None, magic=MAGIC, pyver=312, pylib=b'python312.dll'.ljust(64, b'\0')):
    """entries: 除 PYZ.pyz 外的附加条目 [{name, data}] -> 完整假 exe 字节。"""
    extra = entries or []
    out = bytearray()
    nes = []
    for e in extra:
        pos = len(out)
        out.extend(e['data'])
        nes.append({'name': e['name'], 'off': pos, 'clen': len(e['data']),
                    'ulen': len(e['data']), 'cflag': 0, 'type': b'x'})
    pyz_off = len(out)
    out.extend(pyz)
    nes.append({'name': 'PYZ.pyz', 'off': pyz_off, 'clen': len(pyz),
                'ulen': len(pyz), 'cflag': 0, 'type': b'z'})

    def align(n):
        return (n + 15) & ~15

    tb = bytearray()
    for e in nes:
        nm = e['name'].encode() + b'\0'
        es = align(struct.calcsize('!iIIIBc') + len(nm))
        en = struct.pack('!iIIIBc', es, e['off'], e['clen'], e['ulen'], e['cflag'], e['type']) + nm
        en += b'\0' * (es - len(en))
        tb.extend(en)
    to = len(out)
    out.extend(tb)
    cookie = magic + struct.pack('!IIii64s', len(out) + 88, to, len(tb), pyver, pylib)
    out.extend(cookie)
    return bytes(out)
