# -*- coding: utf-8 -*-
"""v16：把 invalid 也纳入 6h 冷却回炉（补上 v15 最后一环）。

真终态：done / skipped / manual / hit（不再包含 invalid）
冷却态：renewing / waiting / invalid —— 6h 冷却，过期按最旧优先每轮放回 ≤30 个 pending。
解决「判定后才下新单」被 invalid 终态永久盖住的问题（如 9704041721）。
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
OUT = env_path('OUT', r'D:/pyrt_rebuild/zhima-pyrt-v16.exe')
MOD = 'api_server.claim.claim_store'

NEW_SKIP = """    def skip_openids(self) -> list[str]:
        \"\"\"本批收集时要跳过的 openid：真终态 + 6 小时冷却内的 renewing/waiting/invalid。

        冷却期满按最旧优先每轮最多回炉 30 个 pending —— 覆盖「判定后才下新单」的客户，
        同时不会一次性把池子全部拉回造成积压。
        \"\"\"
        placeholders = ','.join(('?' for _ in _TERMINAL_CUSTOMER_STATUSES))
        _cool_statuses = ('renewing', 'waiting', 'invalid')
        cool_ph = ','.join(('?' for _ in _cool_statuses))
        now = _now_seconds()
        cool = 21600
        with self._lock:
            with self._connect() as connection:
                rows = connection.execute(f'SELECT DISTINCT openid FROM auto_customers WHERE status IN ({placeholders})', _TERMINAL_CUSTOMER_STATUSES).fetchall()
                cooling = connection.execute(
                    f'SELECT openid FROM auto_customers WHERE status IN ({cool_ph}) AND last_processed_at > ?',
                    (*_cool_statuses, now - cool),
                ).fetchall()
                stale = connection.execute(
                    f'SELECT openid, app_id, nickname, device_nos, first_seen_at, last_processed_at FROM auto_customers WHERE status IN ({cool_ph}) AND last_processed_at <= ? ORDER BY last_processed_at ASC LIMIT 30',
                    (*_cool_statuses, now - cool),
                ).fetchall()
                for r in stale:
                    connection.execute("UPDATE auto_customers SET status='pending', last_processed_at=? WHERE openid=? AND app_id=?", (now, r['openid'], r['app_id']))
                    payload = {'openid': r['openid'], 'app_id': r['app_id'], 'nickname': r['nickname'],
                               'device_nos': json.loads(r['device_nos'] or '[]'), 'status': 'pending',
                               'first_seen_at': r['first_seen_at'] or 0, 'last_processed_at': now}
                    connection.execute('INSERT INTO auto_sync_outbox (kind, payload, created_at, attempts) VALUES (?,?,?,0)',
                                       ('customer', json.dumps(payload, ensure_ascii=False), now))
        skip = {str(row['openid']) for row in rows}
        skip.update(str(row['openid']) for row in cooling)
        return sorted(skip)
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
          '_TERMINAL_CUSTOMER_STATUSES': ('done', 'skipped', 'manual', 'hit'),
          'list': list, 'dict': dict, 'str': str, 'int': int}
    wrapped = 'from __future__ import annotations\n' + textwrap.dedent(NEW_SKIP)
    exec(compile(wrapped, '<patch>', 'exec'), ns)
    new_code = ns['skip_openids'].__code__
    co2 = v12.replace_code(co, 'skip_openids', new_code)
    f = v12.find_code(co2, 'skip_openids')
    assert f is not None and "'invalid'" in str(f.co_consts), '验证失败'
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
