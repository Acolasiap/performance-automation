# -*- coding: utf-8 -*-
"""v17：设备缓存 TTL 封顶 600 秒（10 分钟），防止云端回灌的旧 available 缓存盖住客户下新单。

v15 已禁止负向结论缓存；但正向 available 缓存同样会「漏掉缓存之后的新订单」
（9704041721：01:45 缓存只有 01:39 旧单，01:53 新单被云端旧缓存回灌盖住，重复判 invalid_after_order）。
把 get_device_query 的有效 TTL 硬封顶 600 秒，任何来源（本机/云端）的旧缓存都自动失效并实时查单。
"""
import os as _self_os, sys as _self_sys
_self_dir = _self_os.path.dirname(_self_os.path.abspath(__file__))
if _self_dir not in _self_sys.path:
    _self_sys.path.insert(0, _self_dir)
import os, sys, struct, marshal, zlib, hashlib, textwrap, json

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
import patch_custom_v5 as v5
import patch_deterministic_guide as v12
from patch_io import env_path, write_output

SRC = env_path('SRC', r'C:/Users/Administrator/AppData/Roaming/zhima-desktop/zhima-hotpatch/pyrt/zhima-pyrt.exe')
OUT = env_path('OUT', r'D:/pyrt_rebuild/zhima-pyrt-v17.exe')
MOD = 'api_server.claim.claim_store'

NEW_GET = """    def get_device_query(self, device_no: str, ttl_seconds: int) -> Optional[dict[str, Any]]:
        ttl_seconds = min(int(ttl_seconds or 0), 600)
        with self._lock:
            with self._connect() as connection:
                row = connection.execute('SELECT checked_at, payload FROM auto_device_queries WHERE device_no = ?', (device_no,)).fetchone()
        if row is None:
            return
        else:
            if _now_seconds() - int(row['checked_at']) > ttl_seconds:
                return
            else:
                payload = json.loads(row['payload'] or '{}')
                if str(payload.get('decision') or '') in ('closed', 'no_order', 'error'):
                    return
                return payload
"""


def main():
    data = open(SRC, 'rb').read()
    cp, ps, pl, to, tl, pyver, pylib, entries = v5.parse_exe(data)
    pe = next(e for e in entries if e['name'] == 'PYZ.pyz')
    pyz = data[ps + pe['off']:ps + pe['off'] + pe['clen']]
    magic4 = pyz[4:8]
    tp = struct.unpack('!i', pyz[8:12])[0]
    toc = list(marshal.loads(pyz[tp:]))
    toc_dict = dict(toc)
    t, mp, ml = toc_dict[MOD]
    raw = zlib.decompress(pyz[mp:mp + ml])
    header = raw[:16] if raw[:4] == bytes.fromhex('cb0d0d0a') else b''
    co = marshal.loads(raw[len(header):])

    ns = {'_log_silent': lambda *a, **k: None, 'json': json,
          '_now_seconds': lambda: int(__import__('time').time()),
          'Optional': __import__('typing').Optional, 'Any': __import__('typing').Any,
          'list': list, 'dict': dict, 'str': str, 'int': int}
    wrapped = 'from __future__ import annotations\n' + textwrap.dedent(NEW_GET)
    exec(compile(wrapped, '<patch>', 'exec'), ns)
    co2 = v12.replace_code(co, 'get_device_query', ns['get_device_query'].__code__)
    f = v12.find_code(co2, 'get_device_query')
    assert f is not None and 600 in f.co_consts, '验证失败'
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
            b = data[ps + e['off']:ps + e['off'] + e['clen']]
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
    write_output(OUT, bytes(data[:ps]) + bytes(out))
    print('写出', OUT, os.path.getsize(OUT), 'md5', hashlib.md5(open(OUT, 'rb').read()).hexdigest().upper(),
          'magic4', new_pyz[4:8].hex())


if __name__ == '__main__':
    main()
