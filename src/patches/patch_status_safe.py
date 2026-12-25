# -*- coding: utf-8 -*-
"""status handler 加 try/except 保护：任何子调用异常都不再让连接断开。

基于当前 v5 exe，函数级替换 _handle_claim_auto_status。
"""
import os as _self_os, sys as _self_sys
_self_dir = _self_os.path.dirname(_self_os.path.abspath(__file__))
if _self_dir not in _self_sys.path:
    _self_sys.path.insert(0, _self_dir)
import struct, marshal, zlib, os, types, textwrap
from patch_io import env_path, write_output
from tests.pyrt_patch_core import parse_exe, find_code, replace_code, extract_func

SRC_EXE = env_path('SRC_EXE', r"D:/pyrt_rebuild/zhima-pyrt-custom-v5.exe")
OUT = env_path('OUT', r"D:/pyrt_rebuild/zhima-pyrt-status-safe.exe")
MAGIC = b"MEI\014\013\012\013\016"

SAFE_HANDLER = '''    def _handle_claim_auto_status(self, params):
        """GET /proxy/claim-auto/status — 带异常保护，任一子调用失败都返回可用结构。"""
        _errs = []
        def _safe(fn, default, label):
            try:
                return fn()
            except Exception as _e:
                _errs.append(label + ':' + type(_e).__name__ + ':' + str(_e)[:120])
                return default
        if not misc._has_claim_automation_feature():
            self._send_json({'ok': False, 'error': '当前账号未开通业绩登记自动化', 'feature': CLAIM_AUTOMATION_FEATURE}, 403)
            return
        engine = claim_engine()
        view = str(params.get('view') or '') if isinstance(params, dict) else ''
        if view == 'report':
            rep = _safe(lambda: engine.report(), {}, 'report')
            cloud = _safe(lambda: engine.cloud_status(), {}, 'cloud')
            up = _safe(lambda: upstream_metrics.payload(), {}, 'upstream')
            out = {'ok': True, 'cloud': cloud, 'upstream': up}
            out.update(rep)
            if _errs: out['_errors'] = _errs
            self._send_json(out)
        else:
            store = claim_store_instance()
            run = _safe(lambda: engine.summary(), None, 'summary')
            cloud = _safe(lambda: engine.cloud_status(), {}, 'cloud')
            runs = _safe(lambda: store.recent_runs(limit=5), [], 'recent_runs')
            events = _safe(lambda: store.recent_events(limit=10), [], 'events')
            out = {'ok': True, 'run': run, 'cloud': cloud, 'recent_runs': runs, 'events': events}
            if _errs: out['_errors'] = _errs
            self._send_json(out)
'''


def compile_func(src, name):
    from types import SimpleNamespace
    class _Any:
        def __getattr__(self, k): return 0
        def __call__(self, *a, **kw): return self
    ns = {}
    for k in ['misc', 'claim_engine', 'claim_store_instance', 'upstream_metrics',
              'CLAIM_AUTOMATION_FEATURE', 'str', 'Exception', 'dict']:
        ns[k] = _Any()
    wrapped = 'from __future__ import annotations\n' + textwrap.dedent(src)
    exec(compile(wrapped, '<patch>', 'exec'), ns)
    return ns[name].__code__


def main():
    data = bytearray(open(SRC_EXE, 'rb').read())
    cp, pkg_start, pkg_len, toc_off, toc_len, pyver, pylib, entries = parse_exe(data)
    pe = next(e for e in entries if e['name'] == 'PYZ.pyz')
    pyz_off = pkg_start + pe['off']
    pyz = bytes(data[pyz_off:pyz_off+pe['clen']])
    magic4 = pyz[4:8]
    tp = struct.unpack('!i', pyz[8:12])[0]
    toc = list(marshal.loads(pyz[tp:]))
    toc_dict = dict(toc)
    MOD = 'api_server.claim.claim_automation'
    typ, mp, ml = toc_dict[MOD]
    raw = zlib.decompress(pyz[mp:mp+ml])
    header = raw[:16] if raw[:4] == bytes.fromhex('cb0d0d0a') else b''
    co = marshal.loads(raw[len(header):])
    old = find_code(co, '_handle_claim_auto_status')
    print('原 handler code长度', len(old.co_code))
    new_code = compile_func(SAFE_HANDLER, '_handle_claim_auto_status')
    co2 = replace_code(co, '_handle_claim_auto_status', new_code)
    new_blob = zlib.compress(header + marshal.dumps(co2), 9)

    body = bytearray(b'\0' * 5); pos = 17; new_toc = []
    for name, (t, p, l) in toc:
        comp = new_blob if name == MOD else pyz[p:p+l]
        new_toc.append((name, (t, pos, len(comp))))
        body.extend(comp); pos += len(comp)
    new_pyz = b'PYZ\0' + magic4 + struct.pack('!i', pos) + bytes(body) + marshal.dumps(new_toc)
    out = bytearray(); nes = []
    for e in entries:
        if e['name'] == 'PYZ.pyz': comp, cf = new_pyz, 0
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
    write_output(OUT, bytes(data[:pkg_start])+bytes(out))
    print('写出', OUT, os.path.getsize(OUT))

    d2 = open(OUT,'rb').read()
    cp2, ps2, _, _, _, _, _, en2 = parse_exe(d2)
    pe2 = next(e for e in en2 if e['name']=='PYZ.pyz')
    pz2 = d2[ps2+pe2['off']:ps2+pe2['off']+pe2['clen']]
    t2 = struct.unpack('!i', pz2[8:12])[0]
    toc2 = dict(marshal.loads(pz2[t2:]))
    _,mp,ml = toc2[MOD]
    r = zlib.decompress(pz2[mp:mp+ml])
    c = marshal.loads(r[16:] if r[:4]==bytes.fromhex('cb0d0d0a') else r)
    f = find_code(c, '_handle_claim_auto_status')
    print('验证:', 'OK' if f else 'MISS', '含_errors:', any(isinstance(k,str) and '_errors' in k for k in f.co_consts))
    print('DONE')


if __name__ == '__main__':
    main()
