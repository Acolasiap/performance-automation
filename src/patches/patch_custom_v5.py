# -*- coding: utf-8 -*-
"""v5：自定义订单跳过 AI 引导判定（确定性：支付链接即引导）。

基于 v4 exe，函数级替换 verdict._record_verdict：
custom 时若有含支付链接的 guide_candidate，直接判 guided=true，不走 jev AI。
"""
import struct, marshal, zlib, os, types, textwrap, re

SRC_DIR = r"D:\pylingual_out"
EXE = r"D:/pyrt_rebuild/zhima-pyrt-custom-v4.exe"
OUT = r"D:/pyrt_rebuild/zhima-pyrt-custom-v5.exe"
MAGIC = b"MEI\014\013\012\013\016"

CUSTOM_GUIDANCE_BLOCK = '''        _is_custom = str(getattr(self, '_source', 'commission')) == 'custom'
        if _is_custom and verdict.get('guidance_required') and verdict.get('eligible'):
            candidates = list(verdict.get('guide_candidates') or [])
            def _is_pay_guide(m):
                c = str(m.get('content') or '')
                return ('billNo=' in c or '支付链接' in c or '款项说明' in c or 'pay.html' in c or 'jump_billz' in c)
            pay = next((m for m in candidates if _is_pay_guide(m)), None)
            if pay is not None:
                verdict['eligible'] = True
                verdict['reason'] = claim_verify.REASON_ELIGIBLE_GUIDED
                verdict['anchor_msg_id'] = str(pay.get('msg_id') or verdict.get('anchor_msg_id') or '')
                verdict['guidance_required'] = False
                reason = claim_verify.REASON_ELIGIBLE_GUIDED
                detail['guidance'] = {'available': True, 'guided': True, 'probability': 1.0,
                                      'msg_id': verdict['anchor_msg_id'], 'error': 'custom_payment_link_deterministic'}
            else:
                verdict['eligible'] = False
                verdict['guidance_required'] = False
                reason = claim_verify.REASON_INVALID_NO_GUIDANCE
                verdict['reason'] = reason
                detail['guidance'] = {'available': True, 'guided': False, 'probability': 0.1,
                                      'msg_id': None, 'error': 'custom_no_payment_link'}
        elif'''


def extract_func(src, name):
    lines = src.splitlines(keepends=True)
    start = None
    for i, l in enumerate(lines):
        if l.strip().startswith('def ' + name + '('):
            start = i; break
    if start is None: raise SystemExit('找不到函数 ' + name)
    indent = len(lines[start]) - len(lines[start].lstrip())
    out = [lines[start]]
    for j in range(start+1, len(lines)):
        l = lines[j]
        if not l.strip():
            out.append(l); continue
        cur = len(l) - len(l.lstrip())
        if cur <= indent and (l.strip().startswith('def ') or l.strip().startswith('class ') or l.strip().startswith('@')):
            break
        out.append(l)
    return ''.join(out)


def find_code(co, name):
    s = [co]
    while s:
        cur = s.pop()
        for k in cur.co_consts:
            if isinstance(k, types.CodeType):
                if k.co_name == name: return k
                s.append(k)
    return None


def replace_code(co, old_name, new_code):
    new_consts = []
    for k in co.co_consts:
        if isinstance(k, types.CodeType):
            if k.co_name == old_name:
                new_consts.append(new_code)
            else:
                new_consts.append(replace_code(k, old_name, new_code))
        else:
            new_consts.append(k)
    return co.replace(co_consts=tuple(new_consts))


def compile_func(src, name):
    from types import SimpleNamespace
    class _Any:
        def __getattr__(self, k): return 0
        def __call__(self, *a, **kw): return self
    ns = {}
    for k in ['claim_verify', 'jev', 'claim_store', 'constants', 'CustomerRef', 'Any', 'Optional', 'dict']:
        ns[k] = _Any()
    wrapped = 'from __future__ import annotations\n' + textwrap.dedent(src)
    exec(compile(wrapped, '<patch>', 'exec'), ns)
    return ns[name].__code__


def parse_exe(data):
    cp = data.rfind(MAGIC)
    magic, pkg_len, toc_off, toc_len, pyver, pylib = struct.unpack('!8sIIii64s', data[cp:cp+88])
    pkg_start = cp + 88 - pkg_len
    pos, end = pkg_start + toc_off, pkg_start + toc_off + toc_len
    entries = []
    while pos < end:
        elen = struct.unpack('!i', data[pos:pos+4])[0]
        nlen = struct.calcsize('!iIIIBc')
        epos, clen, ulen, cflag, typ = struct.unpack('!IIIBc', data[pos+4:pos+4+nlen-4])
        name = data[pos+4+nlen-4:pos+elen].split(b'\0')[0].decode('utf-8', 'replace')
        entries.append({'name': name, 'off': epos, 'clen': clen, 'ulen': ulen, 'cflag': cflag, 'type': typ})
        pos += elen
    return cp, pkg_start, pkg_len, toc_off, toc_len, pyver, pylib, entries


def main():
    data = bytearray(open(EXE, 'rb').read())
    cp, pkg_start, pkg_len, toc_off, toc_len, pyver, pylib, entries = parse_exe(data)
    pe = next(e for e in entries if e['name'] == 'PYZ.pyz')
    pyz_off = pkg_start + pe['off']
    pyz = bytes(data[pyz_off:pyz_off+pe['clen']])
    magic4 = pyz[4:8]
    tp = struct.unpack('!i', pyz[8:12])[0]
    toc = list(marshal.loads(pyz[tp:]))
    toc_dict = dict(toc)

    typ, mp, ml = toc_dict['api_server.claim.runner.verdict']
    raw = zlib.decompress(pyz[mp:mp+ml])
    header = raw[:16] if raw[:4] == bytes.fromhex('cb0d0d0a') else b''
    co = marshal.loads(raw[len(header):])
    # 读原函数完整源码，插入 custom 分支（保留后面全部状态回写逻辑）
    verdict_src = open(os.path.join(SRC_DIR, 'decompiled_verdict.py'), encoding='utf-8').read()
    orig_fn = extract_func(verdict_src, '_record_verdict')
    anchor = "        if verdict.get('guidance_required') and verdict.get('eligible'):"
    if anchor not in orig_fn:
        raise SystemExit('原函数 guidance 锚点未找到')
    new_fn = orig_fn.replace(anchor, CUSTOM_GUIDANCE_BLOCK + " verdict.get('guidance_required') and verdict.get('eligible'):", 1)
    print('原函数行数', len(orig_fn.splitlines()), '新函数行数', len(new_fn.splitlines()))
    new_code = compile_func(new_fn, '_record_verdict')
    co2 = replace_code(co, '_record_verdict', new_code)
    new_blob = zlib.compress(header + marshal.dumps(co2), 9)
    print('_record_verdict 替换完成')

    # 重建 PYZ
    body = bytearray(b'\0' * 5)
    pos = 17
    new_toc = []
    for name, (t, p, l) in toc:
        comp = new_blob if name == 'api_server.claim.runner.verdict' else pyz[p:p+l]
        new_toc.append((name, (t, pos, len(comp))))
        body.extend(comp); pos += len(comp)
    new_pyz = b'PYZ\0' + magic4 + struct.pack('!i', pos) + bytes(body) + marshal.dumps(new_toc)

    out = bytearray(); nes = []
    for e in entries:
        if e['name'] == 'PYZ.pyz':
            comp, cf = new_pyz, 0
        else:
            comp = bytes(data[pkg_start+e['off']:pkg_start+e['off']+e['clen']]); cf = e['cflag']
        off = len(out); out.extend(comp)
        ne = dict(e); ne['off'] = off; ne['clen'] = len(comp); ne['cflag'] = cf
        nes.append(ne)
    def align(n): return (n+15)&~15
    tb = bytearray()
    for e in nes:
        nm = e['name'].encode()+b'\0'; es = align(struct.calcsize('!iIIIBc')+len(nm))
        en = struct.pack('!iIIIBc', es, e['off'], e['clen'], e['ulen'], e['cflag'], e['type'])+nm
        en += b'\0'*(es-len(en)); tb.extend(en)
    to = len(out); out.extend(tb)
    cookie = MAGIC + struct.pack('!IIii64s', len(out)+88, to, len(tb), pyver, pylib)
    out.extend(cookie)
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    open(OUT, 'wb').write(bytes(data[:pkg_start])+bytes(out))
    print('写出', OUT, os.path.getsize(OUT))

    # 验证
    d2 = open(OUT,'rb').read()
    cp2, ps2, _, _, _, _, _, en2 = parse_exe(d2)
    pe2 = next(e for e in en2 if e['name']=='PYZ.pyz')
    pz2 = d2[ps2+pe2['off']:ps2+pe2['off']+pe2['clen']]
    t2 = struct.unpack('!i', pz2[8:12])[0]
    toc2 = dict(marshal.loads(pz2[t2:]))
    typ,mp,ml = toc2['api_server.claim.runner.verdict']
    r = zlib.decompress(pz2[mp:mp+ml])
    c = marshal.loads(r[16:] if r[:4]==bytes.fromhex('cb0d0d0a') else r)
    f = find_code(c, '_record_verdict')
    print('验证 _record_verdict:', 'OK' if f else 'MISS')
    # 确认含 custom 判定常量
    print('含 custom_payment_link_deterministic:', any(isinstance(k,str) and 'custom_payment_link' in k for k in f.co_consts))
    print('DONE')


if __name__ == '__main__':
    main()
