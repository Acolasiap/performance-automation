# -*- coding: utf-8 -*-
"""v18：订单驱动幂等核对种子（在开跑时把「判定之后才出现的新订单」对应客户回炉 pending）。

以订单事实为主键，而不是以客户终态为准：
  - 扫 auto_device_queries 中本月已支付、且 order_no 不在 auto_claims 的订单；
  - 仅当订单 paidAt > 客户 last_processed_at + 60s（判定之后才下新单）时回炉；
  - 每轮最多回炉 30 个（最新订单优先），last_processed_at 设 now+3600 防云端旧终态覆盖；
  - 幂等由 auto_claims + 售后天然幂等兜底，不会重复提交。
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

SRC = env_path('SRC', r'C:/Users/Administrator/AppData/Roaming/zhima-desktop/zhima-hotpatch/pyrt/zhima-pyrt.exe')
OUT = env_path('OUT', r'D:/pyrt_rebuild/zhima-pyrt-v18.exe')
MOD = 'api_server.claim.runner.verdict'

NEW_SEED = """    def _seed_pending_stars(self) -> None:
        \"\"\"开跑时把「上次没清完的星标」重新排进队列（跨进程/跨批次续清）。

        只在会动平台数据的模式里调用（写模式 / 复查）—— 只读核对不许改星标。
        \"\"\"
        records = self._store.star_pending_customers()
        for record in records:
            self._queue_star(CustomerRef(openid=str(record.get('openid') or ''), app_id=str(record.get('app_id') or ''), nickname=str(record.get('nickname') or '')))
        if records:
            self._store.log_event('star', f'上次没清完的星标 {len(records)} 个，接着清', run_id=self.run_id)
        # === 订单驱动核对：把「判定之后才出现的新订单」对应客户回炉 pending ===
        import json as _json
        import time as _time
        import datetime as _dt
        now = int(_time.time())
        month = _dt.datetime.now().strftime('%Y-%m')
        store = self._store
        with store._lock:
            conn = store._connect()
            try:
                claimed = {str(r['order_no']) for r in conn.execute('SELECT order_no FROM auto_claims')}
                dev_orders = {}
                for r in conn.execute('SELECT device_no, payload FROM auto_device_queries'):
                    try:
                        p = _json.loads(r['payload'] or '{}')
                    except Exception:
                        continue
                    for o in (p.get('orders') or []):
                        on = str(o.get('orderNo') or '')
                        paid = str(o.get('paidAt') or '')
                        if not on or on in claimed or not paid.startswith(month) or o.get('orderStatus') != '已支付':
                            continue
                        try:
                            ts = _dt.datetime.strptime(paid[:19], '%Y-%m-%d %H:%M:%S').timestamp()
                        except Exception:
                            continue
                        dev_orders.setdefault(str(o.get('deviceNo') or r['device_no']), []).append((ts, on))
                picked = []
                if dev_orders:
                    rows = conn.execute('SELECT openid, app_id, nickname, device_nos, first_seen_at, status, last_processed_at FROM auto_customers').fetchall()
                    for r in rows:
                        st = str(r['status'] or '')
                        if st in ('pending', 'failed', 'processing', 'done', 'hit'):
                            continue
                        try:
                            devs = _json.loads(r['device_nos'] or '[]')
                        except Exception:
                            devs = []
                        last = int(r['last_processed_at'] or 0)
                        for d in devs:
                            for ts, on in dev_orders.get(str(d), ()):
                                if ts > last + 60:
                                    picked.append((ts, r, on))
                                    break
                            else:
                                continue
                            break
                picked.sort(key=lambda x: x[0], reverse=True)
                for ts, r, on in picked[:30]:
                    stamp = now + 3600
                    conn.execute("UPDATE auto_customers SET status='pending', last_processed_at=? WHERE openid=? AND app_id=?", (stamp, r['openid'], r['app_id']))
                    payload = {'openid': r['openid'], 'app_id': r['app_id'], 'nickname': r['nickname'],
                               'device_nos': _json.loads(r['device_nos'] or '[]'), 'status': 'pending',
                               'first_seen_at': r['first_seen_at'] or 0, 'last_processed_at': stamp}
                    conn.execute('INSERT INTO auto_sync_outbox (kind, payload, created_at, attempts) VALUES (?,?,?,0)',
                                 ('customer', _json.dumps(payload, ensure_ascii=False), now))
                conn.commit()
            finally:
                conn.close()
        if picked:
            self._store.log_event('reconcile', f'订单核对：判定后下新单回炉 {min(len(picked), 30)}/{len(picked)} 个客户', run_id=self.run_id)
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

    ns = {'CustomerRef': object, '_log_silent': lambda *a, **k: None}
    wrapped = 'from __future__ import annotations\n' + textwrap.dedent(NEW_SEED)
    exec(compile(wrapped, '<patch>', 'exec'), ns)
    new_code = ns['_seed_pending_stars'].__code__
    co2 = v12.replace_code(co, '_seed_pending_stars', new_code)
    f = v12.find_code(co2, '_seed_pending_stars')
    assert f is not None and 'reconcile' in str(f.co_consts), '验证失败'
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
