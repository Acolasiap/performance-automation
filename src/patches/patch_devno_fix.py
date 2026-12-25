# -*- coding: utf-8 -*-
"""修复业绩自动化 BACKFILL 客户设备号被按字符拆开的问题。

1. 后端 collect._on_collect：兼容字符串 device_nos（按 [^\\dCcMm]+ 切分），
   而不是 [str(x) for x in string] 把字符串拆成单字符。
2. 基于当前运行 exe 做单函数级替换，其余模块保持原字节码。

用法：D:/py312/python.exe patch_devno_fix.py
"""
import os as _self_os, sys as _self_sys
_self_dir = _self_os.path.dirname(_self_os.path.abspath(__file__))
if _self_dir not in _self_sys.path:
    _self_sys.path.insert(0, _self_dir)
import struct, marshal, zlib, os, sys, types
_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
import patch_custom_v4 as v4
from patch_io import env_path, write_output

EXE = env_path('EXE', r"C:/Users/Administrator/AppData/Local/Programs/回声工作台-veb354419c1/回声工作台/zhima-desktop/resources/pyrt/zhima-pyrt.exe")
OUT = env_path('OUT', r"D:/pyrt_rebuild/zhima-pyrt-devno-fix.exe")
MAGIC = v4.MAGIC
DECOMPILED = env_path('DECOMPILED', r"D:\pylingual_out\decompiled_collect.py")
OLD_LINE = "                        device_nos = [str(item) for item in row.get('device_nos') or [] if item]"
NEW_BLOCK = """                        import re as _dev_re
                        _raw_devs = row.get('device_nos') or []
                        if isinstance(_raw_devs, str):
                            device_nos = [s for s in _dev_re.split(r'[^\\dCcMm]+', _raw_devs) if s]
                        elif isinstance(_raw_devs, (list, tuple)):
                            device_nos = []
                            for _d in _raw_devs:
                                if isinstance(_d, str) and _dev_re.fullmatch(r'[0-9CcMm]{5,14}', _d):
                                    device_nos.append(_d)
                                else:
                                    device_nos.extend(s for s in _dev_re.split(r'[^\\dCcMm]+', str(_d or '')) if s)
                        else:
                            device_nos = []"""


def main():
    data = open(EXE, 'rb').read()
    cp, pkg_start, pkg_len, toc_off, toc_len, pyver, pylib, entries = v4.parse_exe(data)
    pe = next(e for e in entries if e['name'] == 'PYZ.pyz')
    pyz = data[pkg_start + pe['off']:pkg_start + pe['off'] + pe['clen']]
    magic4 = pyz[4:8]
    tp = struct.unpack('!i', pyz[8:12])[0]
    toc = marshal.loads(pyz[tp:])
    toc_dict = dict(toc)

    mod = 'api_server.claim.runner.collect'
    typ, mp, ml = toc_dict[mod]
    raw = zlib.decompress(pyz[mp:mp + ml])
    header = raw[:16] if raw[:4] == bytes.fromhex('cb0d0d0a') else b''
    co = marshal.loads(raw[len(header):])

    src = open(DECOMPILED, encoding='utf-8').read()
    fn = v4.extract_func(src, '_on_collect')
    if OLD_LINE not in fn:
        raise SystemExit('未找到 device_nos 原始解析行')
    fn2 = fn.replace(OLD_LINE, NEW_BLOCK, 1)
    new_code = v4.compile_func(fn2, '_on_collect', {})
    co2 = v4.replace_code(co, '_on_collect', new_code)
    _fc = v4.find_code(co2, '_on_collect')
    if '_dev_re' not in _fc.co_varnames:
        raise SystemExit('新 code 未包含 _dev_re')

    new_comp = zlib.compress(header + marshal.dumps(co2), 9)
    body = bytearray(b'\0' * 5)
    pos = 17
    new_toc = []
    for name, (t, p, l) in toc:
        comp = new_comp if name == mod else pyz[p:p + l]
        new_toc.append((name, (t, pos, len(comp))))
        body.extend(comp)
        pos += len(comp)
    new_pyz = b'PYZ\0' + magic4 + struct.pack('!i', pos) + bytes(body) + marshal.dumps(new_toc)

    out = bytearray()
    nes = []
    for e in entries:
        if e['name'] == 'PYZ.pyz':
            off = len(out)
            clen = len(new_pyz)
            out.extend(new_pyz)
            pad = (-len(out)) % 16
            out.extend(b'\0' * pad)
            nes.append({**e, 'off': off, 'clen': clen, 'ulen': len(new_pyz)})
        else:
            off = len(out)
            blob = data[pkg_start + e['off']:pkg_start + e['off'] + e['clen']]
            out.extend(blob)
            pad = (-len(out)) % 16
            out.extend(b'\0' * pad)
            nes.append({**e, 'off': off})
    def align(n): return (n + 15) & ~15
    to = len(out)
    tb = bytearray()
    for e in nes:
        nm = e['name'].encode() + b'\0'
        es = align(struct.calcsize('!iIIIBc') + len(nm))
        en = struct.pack('!iIIIBc', es, e['off'], e['clen'], e['ulen'], e['cflag'], e['type']) + nm
        en += b'\0' * (es - len(en))
        tb.extend(en)
    out.extend(tb)
    cookie = MAGIC + struct.pack('!IIii64s', len(out) + 88, to, len(tb), pyver, pylib)
    out.extend(cookie)
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    write_output(OUT, bytes(data[:pkg_start]) + bytes(out))
    print('写出', OUT, os.path.getsize(OUT))

    # 验证
    d2 = open(OUT, 'rb').read()
    cp2, ps2, _, _, _, _, _, en2 = v4.parse_exe(d2)
    p = next(e for e in en2 if e['name'] == 'PYZ.pyz')
    pz2 = d2[ps2 + p['off']:ps2 + p['off'] + p['clen']]
    t2 = struct.unpack('!i', pz2[8:12])[0]
    toc2 = dict(marshal.loads(pz2[t2:]))
    typ, mp, ml = toc2[mod]
    r = zlib.decompress(pz2[mp:mp + ml])
    c = marshal.loads(r[16:] if r[:4] == bytes.fromhex('cb0d0d0a') else r)
    f = v4.find_code(c, '_on_collect')
    print('验证 _on_collect 含 _dev_re:', '_dev_re' in f.co_varnames, 'code长度', len(f.co_code))
    # 全模块验证
    for m, fn_name in [('api_server.claim.custom_bridge', 'fetch_custom_orders'),
                       ('api_server.claim.runner.verdict', '_record_verdict'),
                       ('api_server.claim.runner.submit', '_finish_submit'),
                       ('api_server.claim.claim_automation', '_handle_claim_auto_status')]:
        t, mp, ml = toc2[m]
        rr = zlib.decompress(pz2[mp:mp + ml])
        cc = marshal.loads(rr[16:] if rr[:4] == bytes.fromhex('cb0d0d0a') else rr)
        print('验证', m.split('.')[-1], fn_name, '->', 'OK' if v4.find_code(cc, fn_name) else 'MISS')
    print('DONE')


if __name__ == '__main__':
    main()
