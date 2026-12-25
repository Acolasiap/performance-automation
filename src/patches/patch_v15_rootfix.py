# -*- coding: utf-8 -*-
"""v15 根治：负向设备结论不落缓存/不读缓存/不上云；renewing/waiting 改为 6h 冷却态自动回炉。

设计铁律：
  - closed / no_order / error 属「负向结论」，客户下新单后失效，绝不能缓存 6 小时；
  - 数据库级 BEFORE INSERT/UPDATE 触发器兜住所有写入路径（含云端 apply_cloud_state 的裸 SQL）；
  - put_device_query 拒写拒推，get_device_query 拒读；
  - skip_openids 把 renewing/waiting 由永久终态改为 6 小时冷却，过期按最旧优先每轮放回 ≤30 个 pending。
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

SRC_EXE = env_path('SRC_EXE', r'C:/Users/Administrator/AppData/Roaming/zhima-desktop/zhima-hotpatch/pyrt/zhima-pyrt.exe')
OUT = env_path('OUT', r'D:/pyrt_rebuild/zhima-pyrt-v15-rootfix.exe')
SRC = env_path('SRC', r'D:/pylingual_out/decomp_v15/decompiled_v15_claim_store.py')
MOD = 'api_server.claim.claim_store'

TRIGGERS = """            connection.execute("CREATE TRIGGER IF NOT EXISTS trg_no_neg_cache_ins BEFORE INSERT ON auto_device_queries WHEN json_extract(new.payload,'$.decision') IN ('closed','no_order','error') BEGIN SELECT RAISE(IGNORE); END")
            connection.execute("CREATE TRIGGER IF NOT EXISTS trg_no_neg_cache_upd BEFORE UPDATE ON auto_device_queries WHEN json_extract(new.payload,'$.decision') IN ('closed','no_order','error') BEGIN SELECT RAISE(IGNORE); END")
"""

NEW_GET = """    def get_device_query(self, device_no: str, ttl_seconds: int) -> Optional[dict[str, Any]]:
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

NEW_PUT = """    def put_device_query(self, device_no: str, payload: dict[str, Any], queue_sync: bool=True) -> None:
        if str(payload.get('decision') or '') in ('closed', 'no_order', 'error'):
            return
        checked_at = _now_seconds()
        with self._lock:
            with self._connect() as connection:
                connection.execute('INSERT INTO auto_device_queries (device_no, checked_at, payload) VALUES (?, ?, ?) ON CONFLICT(device_no) DO UPDATE SET checked_at = excluded.checked_at, payload = excluded.payload', (device_no, checked_at, json.dumps(payload, ensure_ascii=False)))
        if queue_sync:
            self.queue_sync('device_cache', {'device_no': device_no, 'checked_at': checked_at, 'payload': payload})
"""

NEW_SKIP = """    def skip_openids(self) -> list[str]:
        \"\"\"本批收集时要跳过的 openid：真终态 + 6 小时冷却内的 renewing/waiting。

        冷却期满的 renewing/waiting 自动回炉为 pending（每轮最多 30 个，按最旧优先），
        保证客户后续下新单时能被重新判定，且不会一次性把池子全部拉回造成积压。
        \"\"\"
        placeholders = ','.join(('?' for _ in _TERMINAL_CUSTOMER_STATUSES))
        now = _now_seconds()
        cool = 21600
        with self._lock:
            with self._connect() as connection:
                rows = connection.execute(f'SELECT DISTINCT openid FROM auto_customers WHERE status IN ({placeholders})', _TERMINAL_CUSTOMER_STATUSES).fetchall()
                cooling = connection.execute(
                    \"SELECT openid FROM auto_customers WHERE status IN ('renewing','waiting') AND last_processed_at > ?\",
                    (now - cool,),
                ).fetchall()
                stale = connection.execute(
                    \"SELECT openid, app_id, nickname, device_nos, first_seen_at, last_processed_at FROM auto_customers WHERE status IN ('renewing','waiting') AND last_processed_at <= ? ORDER BY last_processed_at ASC LIMIT 30\",
                    (now - cool,),
                ).fetchall()
                for r in stale:
                    connection.execute(\"UPDATE auto_customers SET status='pending', last_processed_at=? WHERE openid=? AND app_id=?\", (now, r['openid'], r['app_id']))
                    payload = {'openid': r['openid'], 'app_id': r['app_id'], 'nickname': r['nickname'],
                               'device_nos': json.loads(r['device_nos'] or '[]'), 'status': 'pending',
                               'first_seen_at': r['first_seen_at'] or 0, 'last_processed_at': now}
                    connection.execute('INSERT INTO auto_sync_outbox (kind, payload, created_at, attempts) VALUES (?,?,?,0)',
                                       ('customer', json.dumps(payload, ensure_ascii=False), now))
        skip = {str(row['openid']) for row in rows}
        skip.update(str(row['openid']) for row in cooling)
        return sorted(skip)
"""


def compile_method(src, name, ns):
    wrapped = 'from __future__ import annotations\n' + textwrap.dedent(src)
    exec(compile(wrapped, '<patch>', 'exec'), ns)
    return ns[name].__code__


def main():
    data = open(SRC_EXE, 'rb').read()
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

    src = open(SRC, encoding='utf-8').read()
    ns = {'_log_silent': lambda *a, **k: None, 'json': json,
          '_now_seconds': lambda: int(__import__('time').time()),
          'SOURCE_STAR': 'star',
          '_TERMINAL_CUSTOMER_STATUSES': ('done', 'skipped', 'manual', 'hit', 'invalid'),
          'Optional': __import__('typing').Optional, 'Any': __import__('typing').Any,
          'list': list, 'dict': dict, 'str': str, 'int': int, 'bool': bool}

    def patch_func(name, new_src):
        fn = v5.extract_func(src, name)
        assert fn, '未找到 ' + name
        code = compile_method(new_src, name, dict(ns))
        return v12.replace_code(co, name, code)

    # _initialize：追加触发器
    init_fn = v5.extract_func(src, '_initialize')
    assert init_fn.rstrip().endswith("connection.execute('CREATE INDEX IF NOT EXISTS idx_auto_commission_order ON auto_commission_rows(wx_order_number)')")
    co = patch_func('_initialize', init_fn + '\n' + TRIGGERS)
    co = patch_func('get_device_query', NEW_GET)
    co = patch_func('put_device_query', NEW_PUT)
    co = patch_func('skip_openids', NEW_SKIP)

    for name, kw in [('_initialize', 'trg_no_neg_cache_ins'), ('get_device_query', 'no_order'),
                     ('put_device_query', 'no_order'), ('skip_openids', '21600')]:
        f = v12.find_code(co, name)
        assert f is not None and (kw in f.co_consts or kw in str(f.co_consts)), '验证失败 ' + name
    print('4 个函数替换完成')

    blob = zlib.compress(header + marshal.dumps(co), 9)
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
          'PYZ magic4', new_pyz[4:8].hex())


if __name__ == '__main__':
    main()
