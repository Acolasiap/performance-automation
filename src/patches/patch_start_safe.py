# -*- coding: utf-8 -*-
"""v9：给 /proxy/claim-auto/start handler 加 try/except 保护，避免异常时连接断开。

基于当前 v8 exe，函数级替换 claim_automation._handle_claim_auto_start。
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

EXE = env_path('EXE', r"D:/pyrt_rebuild/zhima-pyrt-devno-sync.exe")
OUT = env_path('OUT', r"D:/pyrt_rebuild/zhima-pyrt-start-safe.exe")
SRC = env_path('SRC', r"D:\pylingual_out\decompiled_claim_automation.py")
MOD = 'api_server.claim.claim_automation'

NEW_START = '''    def _handle_claim_auto_start(self):
        """POST /proxy/claim-auto/start — 开始一次运行（带异常保护）。"""
        try:
            payload = self._read_body_json() or {}
            if not self._require_claim_automation('开始核对'):
                return
            if not isinstance(payload, dict):
                self._send_json({'ok': False, 'error': 'body 必须是 JSON 对象'}, 400)
                return
            try:
                limit = int(payload.get('limit') or runner.LIMIT_UNLIMITED)
            except (TypeError, ValueError):
                self._send_json({'ok': False, 'error': 'limit 必须是整数（0 或不传＝不限量）'}, 400)
                return None
            mode = str(payload.get('mode') or runner.MODE_REGISTER)
            resume_from = str(payload.get('resume') or '')
            engine = claim_engine()
            try:
                with upstream_metrics.automation_scope():
                    run_id = engine.start(limit=limit, mode=mode, resume_from=resume_from)
            except runner.ClaimRunError as error:
                self._send_json({'ok': False, 'error': str(error)}, 409)
                return None
            self._send_json({'ok': True, 'run_id': run_id, 'run': engine.summary()})
        except Exception as _exc:
            import traceback as _tb
            msg = str(_exc)
            try:
                self._send_json({'ok': False, 'error': '启动异常: ' + msg,
                                 '_trace': _tb.format_exc()[-600:]}, 500)
            except Exception:
                pass
'''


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
    orig = v4.find_code(co, '_handle_claim_auto_start')
    new_code = v4.compile_func(NEW_START, '_handle_claim_auto_start', {})
    co2 = v4.replace_code(co, '_handle_claim_auto_start', new_code)
    new_fn = v4.find_code(co2, '_handle_claim_auto_start')
    print('原 co_names 覆盖:', set(orig.co_names) <= set(new_fn.co_names))
    print('新增 _trace:', '_trace' in new_fn.co_consts)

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
