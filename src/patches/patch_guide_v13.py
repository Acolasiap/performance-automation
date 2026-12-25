# -*- coding: utf-8 -*-
"""v13：在 v12 基础上补齐确定性引导词表与粗筛关键词。

覆盖捡漏误判样例中的措辞变体：
「重新订购设备套餐」「订购新的套餐」「扫设备背面的码」「扫描设备后方二维码进入套餐订购页面」等。
"""
import os as _self_os, sys as _self_sys
_self_dir = _self_os.path.dirname(_self_os.path.abspath(__file__))
if _self_dir not in _self_sys.path:
    _self_sys.path.insert(0, _self_dir)
import os, sys, struct, marshal, zlib, types, textwrap, hashlib

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
import patch_custom_v5 as v5
import patch_deterministic_guide as v12
from patch_io import env_path, write_output

EXE = env_path('EXE', r'C:/Users/Administrator/AppData/Local/Programs/回声工作台-veb354419c1/回声工作台/zhima-desktop/resources/pyrt/zhima-pyrt.exe')
OUT = env_path('OUT', r'D:/pyrt_rebuild/zhima-pyrt-v13.exe')
V12_SRC = env_path('V12_SRC', r'D:/pylingual_out/decomp_v12/decompiled_v12_verdict.py')
MOD_VERDICT = 'api_server.claim.runner.verdict'
MOD_VERIFY = 'api_server.claim.claim_verify'

OLD_POS = """_pos = ('重新订购套餐', '订购套餐', '套餐订购', '续费', '复机', '催充值', '请充值', '请及时充值', '充值即可', '充值后', '支付链接', 'billNo=zb', 'pay.html', 'jump_billz', '款项说明', '扫码下单', '去支付宝扫码', '扫码支付', '扫码充值')"""
NEW_POS = """_pos = ('重新订购套餐', '重新订购设备套餐', '重新订购', '订购套餐', '订购设备套餐', '订购新的套餐', '订购新套餐', '套餐订购', '套餐订购页面', '进入套餐订购页面', '续费', '复机', '催充值', '请充值', '请及时充值', '充值即可', '充值后', '支付链接', 'billNo=zb', 'pay.html', 'jump_billz', '款项说明', '扫码下单', '去支付宝扫码', '扫码支付', '扫码充值', '扫设备背面的码', '扫描设备后方二维码', '扫描设备后盖', '套餐界面')"""

OLD_COMBO = """if '套餐到期' in c or '到期了' in c or '快到期' in c:
                                    if any((x in c for x in ['订购', '续费', '充值', '再买', '下单'])):
                                        return True"""
NEW_COMBO = """if '套餐到期' in c or '到期了' in c or '快到期' in c or '流量用完' in c or '使用完了' in c or '停机' in c:
                                    if any((x in c for x in ['订购', '续费', '充值', '再买', '下单', '扫码', '二维码', '套餐界面'])):
                                        return True"""

OLD_KEYWORDS = v12.NEW_KEYWORDS
NEW_KEYWORDS = OLD_KEYWORDS + ('背面的码', '后方二维码', '后盖', '套餐界面', '新的套餐', '设备套餐', '使用完了', '同步')


def main():
    data = open(EXE, 'rb').read()
    cp, pkg_start, pkg_len, toc_off, toc_len, pyver, pylib, entries = v5.parse_exe(data)
    pe = next(e for e in entries if e['name'] == 'PYZ.pyz')
    pyz = data[pkg_start + pe['off']:pkg_start + pe['off'] + pe['clen']]
    magic4 = pyz[4:8]
    tp = struct.unpack('!i', pyz[8:12])[0]
    toc = list(marshal.loads(pyz[tp:]))
    toc_dict = dict(toc)

    # --- 1. verdict._record_verdict 词表与组合条件 ---
    t, mp, ml = toc_dict[MOD_VERDICT]
    raw = zlib.decompress(pyz[mp:mp + ml])
    header = raw[:16] if raw[:4] == bytes.fromhex('cb0d0d0a') else b''
    co = marshal.loads(raw[len(header):])
    src = open(V12_SRC, encoding='utf-8').read()
    fn = v5.extract_func(src, '_record_verdict')
    if OLD_POS not in fn: raise SystemExit('OLD_POS 未找到')
    if OLD_COMBO not in fn: raise SystemExit('OLD_COMBO 未找到')
    fn2 = fn.replace(OLD_POS, NEW_POS, 1).replace(OLD_COMBO, NEW_COMBO, 1)
    new_code = v12.compile_func(fn2, '_record_verdict')
    co2 = v12.replace_code(co, '_record_verdict', new_code)
    fv = v12.find_code(co2, '_record_verdict')
    fi = v12.find_code(fv, '_is_confirmed_guide')
    has_new = bool(fi) and any(isinstance(k, tuple) and '重新订购设备套餐' in k for k in fi.co_consts)
    assert fv and has_new and 'jev' in fv.co_names
    print('verdict._record_verdict 词表已补齐')

    # --- 2. claim_verify.GUIDE_KEYWORDS ---
    t2, mp2, ml2 = toc_dict[MOD_VERIFY]
    raw2 = zlib.decompress(pyz[mp2:mp2 + ml2])
    header2 = raw2[:16] if raw2[:4] == bytes.fromhex('cb0d0d0a') else b''
    co_verify = marshal.loads(raw2[len(header2):])
    co_verify = v12.replace_const(co_verify, OLD_KEYWORDS, NEW_KEYWORDS)
    print('claim_verify.GUIDE_KEYWORDS 已扩展:', len(NEW_KEYWORDS), '词')

    blobs = {
        MOD_VERDICT: zlib.compress(header + marshal.dumps(co2), 9),
        MOD_VERIFY: zlib.compress(header2 + marshal.dumps(co_verify), 9),
    }

    body = bytearray(b'\0' * 5)
    pos = 17
    new_toc = []
    for name, (t, p, l) in toc:
        comp = blobs.get(name, pyz[p:p + l])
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
    cookie = v5.MAGIC + struct.pack('!IIii64s', len(out) + 88, to, len(tb), pyver, pylib)
    out.extend(cookie)
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    write_output(OUT, bytes(data[:pkg_start]) + bytes(out))
    print('写出', OUT, os.path.getsize(OUT), 'md5', hashlib.md5(open(OUT, 'rb').read()).hexdigest().upper(),
          'PYZ magic4', new_pyz[4:8].hex())

    d2 = open(OUT, 'rb').read()
    cp2, ps2, _, _, _, _, _, en2 = v5.parse_exe(d2)
    pe2 = next(e for e in en2 if e['name'] == 'PYZ.pyz')
    pz2 = d2[ps2 + pe2['off']:ps2 + pe2['off'] + pe2['clen']]
    t2 = struct.unpack('!i', pz2[8:12])[0]
    toc2 = dict(marshal.loads(pz2[t2:]))
    _, mp, ml = toc2[MOD_VERDICT]
    r = zlib.decompress(pz2[mp:mp + ml])
    c = marshal.loads(r[16:] if r[:4] == bytes.fromhex('cb0d0d0a') else r)
    f = v12.find_code(c, '_record_verdict')
    fi2 = v12.find_code(f, '_is_confirmed_guide')
    has_new2 = bool(fi2) and any(isinstance(k, tuple) and '重新订购设备套餐' in k for k in fi2.co_consts)
    print('验证 _record_verdict:', 'OK' if f else 'MISS',
          '新词:', has_new2, 'jev 兜底:', 'jev' in f.co_names)
    _, mp, ml = toc2[MOD_VERIFY]
    r = zlib.decompress(pz2[mp:mp + ml])
    c = marshal.loads(r[16:] if r[:4] == bytes.fromhex('cb0d0d0a') else r)
    print('验证 GUIDE_KEYWORDS:', NEW_KEYWORDS in c.co_consts)


if __name__ == '__main__':
    main()
