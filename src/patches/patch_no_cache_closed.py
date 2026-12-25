# -*- coding: utf-8 -*-
"""v14：screen_device 不缓存 DECISION_CLOSED / DECISION_NO_ORDER（无窗口内订单）。
避免客户后续下新单时 6 小时缓存仍返回旧「无订单」结论。
"""
import os as _self_os, sys as _self_sys
_self_dir = _self_os.path.dirname(_self_os.path.abspath(__file__))
if _self_dir not in _self_sys.path:
    _self_sys.path.insert(0, _self_dir)
import os, sys, struct, marshal, zlib, hashlib, textwrap

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
import patch_custom_v5 as v5
import patch_deterministic_guide as v12
from patch_io import env_path, write_output

EXE = env_path('EXE', r'C:/Users/Administrator/AppData/Local/Programs/回声工作台-veb354419c1/回声工作台/zhima-desktop/resources/pyrt/zhima-pyrt.exe')
OUT = env_path('OUT', r'D:/pyrt_rebuild/zhima-pyrt-nocacheclosed.exe')
SRC = env_path('SRC', r'D:/pylingual_out/decomp_screen/decompiled_current_claim_screen.py')
MOD = 'api_server.claim.claim_screen'

OLD = """    if not claimable:
        result.decision = DECISION_CLOSED if stale_orders(orders) else DECISION_NO_ORDER
        if store is not None:
            store.put_device_query(device_no, result.to_payload())
        return result"""
NEW = """    if not claimable:
        result.decision = DECISION_CLOSED if stale_orders(orders) else DECISION_NO_ORDER
        return result"""


def compile_func(src, name):
    wrapped = 'from __future__ import annotations\n' + textwrap.dedent(src)
    ns = {'_log_silent': lambda *a, **k: None}
    exec(compile(wrapped, '<patch>', 'exec'), ns)
    return ns[name].__code__


def main():
    data = open(EXE, 'rb').read()
    cp, pkg_start, pkg_len, toc_off, toc_len, pyver, pylib, entries = v5.parse_exe(data)
    pe = next(e for e in entries if e['name'] == 'PYZ.pyz')
    pyz = data[pkg_start + pe['off']:pkg_start + pe['off'] + pe['clen']]
    magic4 = pyz[4:8]
    tp = struct.unpack('!i', pyz[8:12])[0]
    toc = list(marshal.loads(pyz[tp:]))
    toc_dict = dict(toc)

    t, mp, ml = toc_dict[MOD]
    raw = zlib.decompress(pyz[mp:mp + ml])
    header = raw[:16] if raw[:4] == bytes.fromhex('cb0d0d0a') else b''
    co = marshal.loads(raw[len(header):])
    src = open(SRC, encoding='utf-8').read()
    fn = v5.extract_func(src, 'screen_device')
    if OLD not in fn:
        raise SystemExit('锚点未找到')
    fn2 = fn.replace(OLD, NEW, 1)
    new_code = compile_func(fn2, 'screen_device')
    co2 = v12.replace_code(co, 'screen_device', new_code)
    fv = v12.find_code(co2, 'screen_device')
    # put_device_query 只应在 available 分支出现 1 次
    cnt = fv.co_names.count('put_device_query')
    print('put_device_query 出现次数', cnt)
    if cnt != 1:
        raise SystemExit('替换验证失败')
    blob = zlib.compress(header + marshal.dumps(co2), 9)

    body = bytearray(b'\0' * 5)
    pos = 17
    new_toc = []
    for name, (t, p, l) in toc:
        comp = blob if name == MOD else pyz[p:p + l]
        new_toc.append((name, (t, pos, len(comp))))
        body.extend(comp); pos += len(comp)
    new_pyz = b'PYZ\0' + magic4 + struct.pack('!i', pos) + bytes(body) + marshal.dumps(new_toc)

    out = bytearray(); nes = []
    for e in entries:
        if e['name'] == 'PYZ.pyz':
            off = len(out); clen = len(new_pyz)
            out.extend(new_pyz)
            nes.append({**e, 'off': off, 'clen': clen, 'ulen': len(new_pyz), 'cflag': 0})
        else:
            off = len(out)
            b = data[pkg_start + e['off']:pkg_start + e['off'] + e['clen']]
            out.extend(b)
            nes.append({**e, 'off': off})
        out.extend(b'\0' * ((-len(out)) % 16))
    def align(n): return (n + 15) & ~15
    to = len(out); tb = bytearray()
    for e in nes:
        nm = e['name'].encode() + b'\0'; es = align(struct.calcsize('!iIIIBc') + len(nm))
        en = struct.pack('!iIIIBc', es, e['off'], e['clen'], e['ulen'], e['cflag'], e['type']) + nm
        en += b'\0' * (es - len(en)); tb.extend(en)
    out.extend(tb)
    cookie = v5.MAGIC + struct.pack('!IIii64s', len(out) + 88, to, len(tb), pyver, pylib)
    out.extend(cookie)
    write_output(OUT, bytes(data[:pkg_start]) + bytes(out))
    print('写出', OUT, os.path.getsize(OUT), 'md5', hashlib.md5(open(OUT, 'rb').read()).hexdigest().upper(),
          'PYZ magic4', new_pyz[4:8].hex())

    d2 = open(OUT, 'rb').read()
    cp2, ps2, _, _, _, _, _, en2 = v5.parse_exe(d2)
    pe2 = next(e for e in en2 if e['name'] == 'PYZ.pyz')
    pz2 = d2[ps2 + pe2['off']:ps2 + pe2['off'] + pe2['clen']]
    t2 = struct.unpack('!i', pz2[8:12])[0]
    toc2 = dict(marshal.loads(pz2[t2:]))
    _, mp, ml = toc2[MOD]
    r = zlib.decompress(pz2[mp:mp + ml])
    c = marshal.loads(r[16:] if r[:4] == bytes.fromhex('cb0d0d0a') else r)
    f = v12.find_code(c, 'screen_device')
    print('验证 screen_device:', 'OK' if f else 'MISS', 'put_device_query', f.co_names.count('put_device_query'))

if __name__ == '__main__':
    main()
