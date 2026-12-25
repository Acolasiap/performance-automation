# -*- coding: utf-8 -*-
"""v20：在 v18 订单核对种子基础上，追加「本月冷却客户实时查奇成订单」。

v18 只扫 auto_device_queries 缓存；v15 禁缓存负向结论后，判定后 1 分钟才下单的单
（如 9571091774）缓存里没有，v18 看不到，只能等 6h 冷却。
v20 每轮按 last_chat_ms 降序取本月冷却态(renewing/waiting/invalid)前 8 个客户，
直接实时调用 claim_screen.fetch_orders(device_no)，发现 paidAt > last_processed_at+60s
且未登记的订单即回炉 pending（last_processed_at=now+3600 防云端覆盖，写 outbox）。
每轮最多 8 台 ≈ 23 秒，不积压、不动 done/hit、不动非本月客户。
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
import patch_v18_order_reconcile as v18
from patch_io import env_path, write_output

SRC = env_path('SRC', r'C:/Users/Administrator/AppData/Roaming/zhima-desktop/zhima-hotpatch/pyrt/zhima-pyrt.exe')
OUT = env_path('OUT', r'D:/pyrt_rebuild/zhima-pyrt-v20.exe')
MOD = 'api_server.claim.runner.verdict'

LIVE_BLOCK = """        # === 实时查本月冷却客户（v20）：不依赖设备缓存，发现新单立即回炉 ===
        try:
            import importlib as _il
            _cs = _il.import_module('api_server.claim.claim_screen')
            import datetime as _dt2
            import time as _t2
            now2 = int(_t2.time())
            m0 = int(_dt2.datetime.now().replace(day=1, hour=0, minute=0, second=0, microsecond=0).timestamp() * 1000)
            with self._store._lock:
                conn = self._store._connect()
                try:
                    claimed2 = {str(r['order_no']) for r in conn.execute('SELECT order_no FROM auto_claims')}
                    rows2 = conn.execute(
                        "SELECT openid, app_id, nickname, device_nos, first_seen_at, last_processed_at, last_chat_ms FROM auto_customers WHERE status IN ('renewing','waiting','invalid') AND last_chat_ms >= ? AND last_processed_at <= ? ORDER BY last_chat_ms DESC LIMIT 8",
                        (m0, now2 - 1800),
                    ).fetchall()
                finally:
                    conn.close()
            live_hit = []
            checked2 = []
            for r in rows2:
                try:
                    devs2 = _json.loads(r['device_nos'] or '[]')
                except Exception:
                    devs2 = []
                last2 = int(r['last_processed_at'] or 0)
                for d2 in devs2:
                    try:
                        orders2 = _cs.fetch_orders(str(d2))
                    except Exception:
                        continue
                    for o2 in orders2 or []:
                        on2 = str(o2.get('orderNo') or '')
                        paid2 = str(o2.get('paidAt') or '')
                        if not on2 or on2 in claimed2 or o2.get('orderStatus') != '已支付':
                            continue
                        try:
                            ts2 = _dt2.datetime.strptime(paid2[:19], '%Y-%m-%d %H:%M:%S').timestamp()
                        except Exception:
                            continue
                        if ts2 > last2 + 60:
                            live_hit.append((r, now2))
                            break
                    if live_hit:
                        break
                checked2.append(r)
                if len(live_hit) >= 8:
                    break
            # 实时查过但无新单的客户刷新时间戳，保证下一轮轮转到后面的客户
            if checked2:
                with self._store._lock:
                    conn = self._store._connect()
                    try:
                        for r in checked2:
                            conn.execute("UPDATE auto_customers SET last_processed_at=? WHERE openid=? AND app_id=? AND status IN ('renewing','waiting','invalid')",
                                         (now2, r['openid'], r['app_id']))
                        conn.commit()
                    finally:
                        conn.close()
            if live_hit:
                with self._store._lock:
                    conn = self._store._connect()
                    try:
                        for r, stamp in live_hit:
                            conn.execute("UPDATE auto_customers SET status='pending', last_processed_at=? WHERE openid=? AND app_id=?", (stamp + 3600, r['openid'], r['app_id']))
                            payload = {'openid': r['openid'], 'app_id': r['app_id'], 'nickname': r['nickname'],
                                       'device_nos': _json.loads(r['device_nos'] or '[]'), 'status': 'pending',
                                       'first_seen_at': r['first_seen_at'] or 0, 'last_processed_at': stamp + 3600}
                            conn.execute('INSERT INTO auto_sync_outbox (kind, payload, created_at, attempts) VALUES (?,?,?,0)',
                                         ('customer', _json.dumps(payload, ensure_ascii=False), stamp))
                        conn.commit()
                    finally:
                        conn.close()
                self._store.log_event('reconcile_live', f'实时查单回炉 {len(live_hit)} 个本月冷却客户', run_id=self.run_id)
        except Exception as _e:
            try:
                self._store.log_event('reconcile_live_err', str(_e)[:200], run_id=self.run_id)
            except Exception:
                pass
"""

FULL_SEED = v18.NEW_SEED.rstrip() + '\n' + LIVE_BLOCK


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

    ns = {'CustomerRef': object, '_log_silent': lambda *a, **k: None}
    wrapped = 'from __future__ import annotations\n' + textwrap.dedent(FULL_SEED)
    exec(compile(wrapped, '<patch>', 'exec'), ns)
    new_code = ns['_seed_pending_stars'].__code__
    co2 = v12.replace_code(co, '_seed_pending_stars', new_code)
    f = v12.find_code(co2, '_seed_pending_stars')
    assert f is not None and 'reconcile_live' in str(f.co_consts), '验证失败'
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
