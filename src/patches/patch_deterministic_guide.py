# -*- coding: utf-8 -*-
"""v12（B方案）：普通订单引导判定加确定性前置 + AI 兜底。

1) claim_verify.GUIDE_KEYWORDS 扩展，纳入「扫码/下单/支付链接/款项说明/补差」等强支付引导词，
   避免「去支付宝扫码下单」这类消息在候选粗筛阶段被丢掉。
2) verdict._record_verdict 在非 custom 分支、调用 jev.judge_guidance 之前加确定性前置：
   命中明确引导话术 → 直接 guided=true (probability=1.0, error=deterministic_guide)；
   未命中 → 仍走原 AI 判定。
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
from patch_io import env_path, write_output

EXE = env_path('EXE', r'C:/Users/Administrator/AppData/Local/Programs/回声工作台-veb354419c1/回声工作台/zhima-desktop/resources/pyrt/zhima-pyrt.exe')
OUT = env_path('OUT', r'D:/pyrt_rebuild/zhima-pyrt-v12.exe')
VERDICT_SRC = env_path('VERDICT_SRC', r'D:/pylingual_out/decomp_current/decompiled_current_verdict.py')
MOD_VERDICT = 'api_server.claim.runner.verdict'
MOD_VERIFY = 'api_server.claim.claim_verify'

OLD_KEYWORDS = ('续费', '到期', '复机', '充值', '停机', '欠费', '流量用完', '用超', '欠流量', '订购', '套餐', '再买', '续', '包月', '续期')
NEW_KEYWORDS = OLD_KEYWORDS + ('扫码', '下单', '支付链接', '款项说明', '补差', '付款', '二维码', 'billNo=')

# 插在「else: if verdict.get('guidance_required') ...」之后、原 AI 调用之前
ANCHOR = """        else:
            if verdict.get('guidance_required') and verdict.get('eligible'):
"""

DETERMINISTIC_HEAD = """                _cands = list(verdict.get('guide_candidates') or [])
                def _is_confirmed_guide(m):
                    c = str(m.get('content') or '')
                    if any(x in c for x in ('退款', '电池购买链接', '请问一下你现在有在用什么套餐')):
                        return False
                    _pos = ('重新订购套餐', '订购套餐', '套餐订购', '续费', '复机', '催充值',
                            '请充值', '请及时充值', '充值即可', '充值后', '支付链接',
                            'billNo=zb', 'pay.html', 'jump_billz', '款项说明',
                            '扫码下单', '去支付宝扫码', '扫码支付', '扫码充值')
                    if any(x in c for x in _pos):
                        return True
                    if ('套餐到期' in c or '到期了' in c or '快到期' in c) and any(x in c for x in ('订购', '续费', '充值', '再买', '下单')):
                        return True
                    return False
                _hit = next((m for m in _cands if _is_confirmed_guide(m)), None)
                if _hit is not None:
                    verdict['eligible'] = True
                    verdict['reason'] = claim_verify.REASON_ELIGIBLE_GUIDED
                    verdict['anchor_msg_id'] = str(_hit.get('msg_id') or verdict.get('anchor_msg_id') or '')
                    verdict['guidance_required'] = False
                    reason = claim_verify.REASON_ELIGIBLE_GUIDED
                    detail['guidance'] = {'available': True, 'guided': True, 'probability': 1.0,
                                          'msg_id': verdict['anchor_msg_id'], 'error': 'deterministic_guide'}
                else:
"""


def compile_func(src, name):
    """仅编译取 code object：注解延迟，函数体全局名在定义时不求值。"""
    wrapped = 'from __future__ import annotations\n' + textwrap.dedent(src)
    ns = {}
    exec(compile(wrapped, '<patch>', 'exec'), ns)
    return ns[name].__code__


def find_code(co, name):
    stack = [co]
    while stack:
        cur = stack.pop()
        for k in cur.co_consts:
            if isinstance(k, types.CodeType):
                if k.co_name == name:
                    return k
                stack.append(k)
    return None


def replace_code(co, old_name, new_code):
    consts = []
    for k in co.co_consts:
        if isinstance(k, types.CodeType):
            consts.append(new_code if k.co_name == old_name else replace_code(k, old_name, new_code))
        else:
            consts.append(k)
    return co.replace(co_consts=tuple(consts))


def replace_const(co, old_value, new_value, required=True):
    consts = []
    hit = 0
    for k in co.co_consts:
        if k == old_value and isinstance(k, tuple):
            consts.append(new_value); hit += 1
        elif isinstance(k, types.CodeType):
            consts.append(replace_const(k, old_value, new_value, required=False))
        else:
            consts.append(k)
    if required and hit != 1:
        raise SystemExit(f'常量替换命中 {hit} 次（期望 1）')
    return co.replace(co_consts=tuple(consts))


def main():
    data = open(EXE, 'rb').read()
    cp, pkg_start, pkg_len, toc_off, toc_len, pyver, pylib, entries = v5.parse_exe(data)
    pe = next(e for e in entries if e['name'] == 'PYZ.pyz')
    pyz = data[pkg_start + pe['off']:pkg_start + pe['off'] + pe['clen']]
    magic4 = pyz[4:8]
    tp = struct.unpack('!i', pyz[8:12])[0]
    toc = list(marshal.loads(pyz[tp:]))
    toc_dict = dict(toc)

    # --- 1. verdict._record_verdict ---
    t, mp, ml = toc_dict[MOD_VERDICT]
    raw = zlib.decompress(pyz[mp:mp + ml])
    header = raw[:16] if raw[:4] == bytes.fromhex('cb0d0d0a') else b''
    co = marshal.loads(raw[len(header):])
    src = open(VERDICT_SRC, encoding='utf-8').read()
    fn = v5.extract_func(src, '_record_verdict')
    if ANCHOR not in fn:
        raise SystemExit('_record_verdict 锚点未找到')
    # 原 AI 分支整体缩进 +4，挂到 else: 下
    ai_start = fn.index(ANCHOR) + len(ANCHOR)
    ai_end = fn.index("\n        if verdict.get('eligible'):", ai_start)
    ai_body = fn[ai_start:ai_end]
    ai_body_indented = '\n'.join(('    ' + l if l.strip() else l) for l in ai_body.splitlines())
    new_fn = fn[:ai_start] + DETERMINISTIC_HEAD + ai_body_indented + fn[ai_end:]
    new_code = compile_func(new_fn, '_record_verdict')
    co_verdict = replace_code(co, '_record_verdict', new_code)
    fv = find_code(co_verdict, '_record_verdict')
    assert fv and 'deterministic_guide' in fv.co_consts and 'jev' in fv.co_names
    print('verdict._record_verdict 已替换；含 deterministic_guide + jev 兜底')

    # --- 2. claim_verify.GUIDE_KEYWORDS ---
    t2, mp2, ml2 = toc_dict[MOD_VERIFY]
    raw2 = zlib.decompress(pyz[mp2:mp2 + ml2])
    header2 = raw2[:16] if raw2[:4] == bytes.fromhex('cb0d0d0a') else b''
    co_verify = marshal.loads(raw2[len(header2):])
    co_verify = replace_const(co_verify, OLD_KEYWORDS, NEW_KEYWORDS)
    print('claim_verify.GUIDE_KEYWORDS 已扩展:', len(NEW_KEYWORDS), '词')

    blobs = {
        MOD_VERDICT: zlib.compress(header + marshal.dumps(co_verdict), 9),
        MOD_VERIFY: zlib.compress(header2 + marshal.dumps(co_verify), 9),
    }

    # --- 3. 重建 PYZ ---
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

    # --- 4. 验证重建结果 ---
    d2 = open(OUT, 'rb').read()
    cp2, ps2, _, _, _, _, _, en2 = v5.parse_exe(d2)
    pe2 = next(e for e in en2 if e['name'] == 'PYZ.pyz')
    pz2 = d2[ps2 + pe2['off']:ps2 + pe2['off'] + pe2['clen']]
    t2 = struct.unpack('!i', pz2[8:12])[0]
    toc2 = dict(marshal.loads(pz2[t2:]))
    _, mp, ml = toc2[MOD_VERDICT]
    r = zlib.decompress(pz2[mp:mp + ml])
    c = marshal.loads(r[16:] if r[:4] == bytes.fromhex('cb0d0d0a') else r)
    f = find_code(c, '_record_verdict')
    print('验证 _record_verdict:', 'OK' if f else 'MISS',
          'deterministic_guide:', 'deterministic_guide' in f.co_consts,
          'jev 兜底:', 'jev' in f.co_names)
    _, mp, ml = toc2[MOD_VERIFY]
    r = zlib.decompress(pz2[mp:mp + ml])
    c = marshal.loads(r[16:] if r[:4] == bytes.fromhex('cb0d0d0a') else r)
    print('验证 GUIDE_KEYWORDS:', NEW_KEYWORDS in c.co_consts)


if __name__ == '__main__':
    main()
