# -*- coding: utf-8 -*-
"""v10：客户已失效或无法加载时直接判 invalid 终态，避免每轮反复重试空转。

基于当前 v9 exe，函数级替换 collect._on_goto。
"""
import os as _self_os, sys as _self_sys
_self_dir = _self_os.path.dirname(_self_os.path.abspath(__file__))
if _self_dir not in _self_sys.path:
    _self_sys.path.insert(0, _self_dir)
import struct, marshal, zlib, os, sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
import patch_custom_v4 as v4
from patch_io import env_path, write_output

EXE = env_path('EXE', r"C:/Users/Administrator/AppData/Local/Programs/回声工作台-veb354419c1/回声工作台/zhima-desktop/resources/pyrt/zhima-pyrt.exe")
OUT = env_path('OUT', r"D:/pyrt_rebuild/zhima-pyrt-switch-stale.exe")
SRC = env_path('SRC', r"D:\pylingual_out\decompiled_collect.py")
MOD = 'api_server.claim.runner.collect'

OLD = """                if not ok:
                    self._bump('failed')
                    self._settle(customer, claim_store.CUSTOMER_FAILED, 'switch_failed', {'error': error})
                    self._pop_awaiting()
                    return"""
NEW = """                if not ok:
                    self._bump('failed')
                    _err_txt = str(error or '')
                    _stale = ('客户已失效' in _err_txt) or ('无法加载' in _err_txt)
                    _end_status = claim_store.CUSTOMER_INVALID if _stale else claim_store.CUSTOMER_FAILED
                    self._settle(customer, _end_status, 'switch_failed', {'error': error})
                    self._pop_awaiting()
                    return"""


def main():
    data = open(EXE, 'rb').read()
    cp, pkg_start, pkg_len, toc_off, toc_len, pyver, pylib, entries = v4.parse_exe(data)
    pe = next(e for e in entries if e['name'] == 'PYZ.pyz')
    pyz = data[pkg_start + pe['off']:pkg_start + pe['off'] + pe['clen']]
    magic4 = pyz[4:8]
    tp = struct.unpack('!i', pyz[8:12])[0]
    toc = marshal.loads(pyz[tp:])
    toc_dict = dict(toc)

    typ, mp, ml = toc_dict[MOD]
    raw = zlib.decompress(pyz[mp:mp + ml])
    header = raw[:16] if raw[:4] == bytes.fromhex('cb0d0d0a') else b''
    co = marshal.loads(raw[len(header):])

    src = open(SRC, encoding='utf-8').read()
    fn = v4.extract_func(src, '_on_goto')
    if OLD not in fn:
        raise SystemExit('_on_goto 锚点未找到')
    fn2 = fn.replace(OLD, NEW, 1)
    new_code = v4.compile_func(fn2, '_on_goto', {})
    co2 = v4.replace_code(co, '_on_goto', new_code)
    nf = v4.find_code(co2, '_on_goto')
    print('验证 CUSTOMER_INVALID:', 'CUSTOMER_INVALID' in nf.co_names,
          '客户已失效:', any('客户已失效' in str(c) for c in nf.co_consts))
    if 'CUSTOMER_INVALID' not in nf.co_names:
        raise SystemExit('新 code 缺少 CUSTOMER_INVALID')

    new_comp = zlib.compress(header + marshal.dumps(co2), 9)
    body = bytearray(b'\0' * 5)
    pos = 17
    new_toc = []
    for name, (t, p, l) in toc:
        comp = new_comp if name == MOD else pyz[p:p + l]
        new_toc.append((name, (t, pos, len(comp))))
        body.extend(comp); pos += len(comp)
    new_pyz = b'PYZ\0' + magic4 + struct.pack('!i', pos) + bytes(body) + marshal.dumps(new_toc)

    out = bytearray()
    nes = []
    for e in entries:
        if e['name'] == 'PYZ.pyz':
            off = len(out); clen = len(new_pyz)
            out.extend(new_pyz)
            nes.append({**e, 'off': off, 'clen': clen, 'ulen': len(new_pyz)})
        else:
            off = len(out)
            blob = data[pkg_start + e['off']:pkg_start + e['off'] + e['clen']]
            out.extend(blob)
            nes.append({**e, 'off': off})
        pad = (-len(out)) % 16
        out.extend(b'\0' * pad)
    def align(n): return (n + 15) & ~15
    to = len(out); tb = bytearray()
    for e in nes:
        nm = e['name'].encode() + b'\0'; es = align(struct.calcsize('!iIIIBc') + len(nm))
        en = struct.pack('!iIIIBc', es, e['off'], e['clen'], e['ulen'], e['cflag'], e['type']) + nm
        en += b'\0' * (es - len(en)); tb.extend(en)
    out.extend(tb)
    cookie = v4.MAGIC + struct.pack('!IIii64s', len(out) + 88, to, len(tb), pyver, pylib)
    out.extend(cookie)
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    write_output(OUT, bytes(data[:pkg_start]) + bytes(out))
    print('写出', OUT, os.path.getsize(OUT), 'PYZ magic4', new_pyz[4:8])
    print('DONE')


if __name__ == '__main__':
    main()
