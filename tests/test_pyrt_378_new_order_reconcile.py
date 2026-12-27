# -*- coding: utf-8 -*-
"""1.1.378 判定后新单回炉补全（skipped 纳入 + 元数据刷新 + 优先查最近活跃）真实打包字节码测试（5 组）。"""
import os
import sys
import time
import json
import types
import sqlite3
import threading
import datetime
import dis

sys.path[:0] = [r'D:/2026-12-04-23-31-49/tests', r'D:/2026-12-04-23-31-49', r'D:/upgrade_343']

import test_pyrt_370_guide as g370
import test_pyrt_375_negation as t375

EXE_378 = r'D:/upgrade_343/out/zhima-pyrt-378.exe'
NS = types.SimpleNamespace


def _find_unique(co, name):
    hits = []

    def walk(c):
        for k in c.co_consts:
            if isinstance(k, types.CodeType):
                if k.co_name == name:
                    hits.append(k)
                walk(k)
    walk(co)
    assert len(hits) == 1, f'{name} found {len(hits)} times, expected 1'
    return hits[0]


def get_method(exe, mod, cls, fn):
    mco = t375.load_mod_co(exe, mod)
    cur = _find_unique(mco, cls) if cls else mco
    return _find_unique(cur, fn)


class _ConnProxy:
    """_connect() 门面：兼容 with / close()，close 不真关（供测试收尾查询）。"""

    def __init__(self, conn):
        self._conn = conn

    def execute(self, *a, **k):
        return self._conn.execute(*a, **k)

    def executemany(self, *a, **k):
        return self._conn.executemany(*a, **k)

    def commit(self):
        self._conn.commit()

    def close(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        if exc_type is None:
            self._conn.commit()
        else:
            self._conn.rollback()
        return False


def _new_conn():
    conn = sqlite3.connect(':memory:', check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute('''CREATE TABLE auto_customers (
        openid TEXT NOT NULL, app_id TEXT NOT NULL, nickname TEXT DEFAULT '', device_nos TEXT DEFAULT '[]',
        status TEXT DEFAULT 'pending', first_seen_at INTEGER DEFAULT 0, last_processed_at INTEGER DEFAULT 0,
        star_pending INTEGER DEFAULT 0, last_chat_ms INTEGER DEFAULT 0, source TEXT DEFAULT 'star',
        last_live_check_at INTEGER DEFAULT 0, PRIMARY KEY (openid, app_id))''')
    conn.execute('''CREATE TABLE auto_sync_outbox (
        id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT, payload TEXT, created_at INTEGER, attempts INTEGER DEFAULT 0)''')
    conn.execute('''CREATE TABLE auto_claims (order_no TEXT PRIMARY KEY, openid TEXT, device_no TEXT)''')
    conn.execute('''CREATE TABLE auto_device_queries (device_no TEXT PRIMARY KEY, checked_at INTEGER, payload TEXT)''')
    conn.commit()
    return conn


class _StoreShim:
    def __init__(self, conn):
        self.conn = conn
        self._lock = threading.RLock()
        self.events = []
        self.upserts = []
        self.proxy = _ConnProxy(conn)

    def _connect(self):
        return self.proxy

    def customer_status(self, openid, app_id):
        r = self.conn.execute('SELECT status FROM auto_customers WHERE openid=? AND app_id=?', (openid, app_id)).fetchone()
        return str(r['status']) if r is not None and r['status'] is not None else None

    def upsert_customer(self, openid, app_id, nickname, device_nos, status=None, last_chat_ms=0, source=None):
        self.upserts.append((openid, app_id, nickname, list(device_nos or []), status, last_chat_ms))
        ex = self.conn.execute('SELECT status FROM auto_customers WHERE openid=? AND app_id=?', (openid, app_id)).fetchone()
        if ex is None:
            self.conn.execute(
                'INSERT INTO auto_customers (openid, app_id, nickname, device_nos, status, first_seen_at, last_chat_ms, source) VALUES (?,?,?,?,?,?,?,?)',
                (openid, app_id, nickname, json.dumps(device_nos or [], ensure_ascii=False), status or 'pending', int(time.time()), int(last_chat_ms or 0), source or 'star'))
        else:
            self.conn.execute('UPDATE auto_customers SET nickname=?, device_nos=? WHERE openid=? AND app_id=?',
                              (nickname, json.dumps(device_nos or [], ensure_ascii=False), openid, app_id))
            if status is not None:
                self.conn.execute('UPDATE auto_customers SET status=? WHERE openid=? AND app_id=?', (status, openid, app_id))
            if int(last_chat_ms or 0) > 0:
                self.conn.execute('UPDATE auto_customers SET last_chat_ms=? WHERE openid=? AND app_id=?', (int(last_chat_ms), openid, app_id))
        self.conn.commit()

    def update_run(self, *a, **k):
        pass

    def log_event(self, phase, result, run_id=None):
        self.events.append((phase, result, run_id))

    def star_pending_customers(self):
        return []


def test_skip_openids_only_true_terminal(exe):
    co = get_method(exe, 'api_server.claim.claim_store', 'ClaimAutomationStore', 'skip_openids')
    conn = _new_conn()
    now = int(time.time())
    rows = [
        ('D1', 'A', 'done', now - 100),
        ('H1', 'A', 'hit', now - 100),
        ('M1', 'A', 'manual', now - 100),
        ('K1', 'A', 'skipped', now - 100),
        ('R_OLD', 'A', 'renewing', now - 25000),
        ('R_NEW', 'A', 'renewing', now - 1000),
        ('W_NEW', 'A', 'waiting', now - 1000),
        ('I_NEW', 'A', 'invalid', now - 1000),
    ]
    for oid, aid, st, p in rows:
        conn.execute('INSERT INTO auto_customers (openid, app_id, nickname, device_nos, status, last_processed_at, first_seen_at) VALUES (?,?,?,?,?,?,?)',
                     (oid, aid, oid, '["D1"]', st, p, 1))
    conn.commit()
    st = _StoreShim(conn)
    fn = types.FunctionType(co, {'_now_seconds': lambda: now, 'json': json, 'str': str, '__builtins__': __builtins__})
    got = fn(st)
    assert got == ['D1', 'H1', 'M1'], f'skip_openids should only skip done/hit/manual, got {got}'
    for oid in ('K1', 'R_NEW', 'W_NEW', 'I_NEW'):
        s = st.customer_status(oid, 'A')
        assert s == {'K1': 'skipped', 'R_NEW': 'renewing', 'W_NEW': 'waiting', 'I_NEW': 'invalid'}[oid], f'{oid} status mutated: {s}'
    assert st.customer_status('R_OLD', 'A') == 'pending', 'stale renewing (>6h) must be requeued pending'
    r = conn.execute('SELECT last_processed_at FROM auto_customers WHERE openid=?', ('R_OLD',)).fetchone()
    assert int(r[0]) == now, 'requeued customer last_processed_at must be now'
    ob = conn.execute('SELECT kind, payload FROM auto_sync_outbox').fetchall()
    assert len(ob) == 1 and ob[0]['kind'] == 'customer' and 'R_OLD' in ob[0]['payload'], f'outbox wrong: {[dict(x) for x in ob]}'
    print('[PASS] T1 skip_openids 只跳过 done/hit/manual；skipped/冷却态回传页面；6h 到期 renewing 仍每轮≤30 回炉并写 outbox')


def test_on_collect_refresh_meta_only(exe):
    co = get_method(exe, 'api_server.claim.runner.collect', 'CollectMixin', '_on_collect')
    conn = _new_conn()
    ins = [
        ('K1', 'A', 'skipped', '邓绍芳', '[]', 100, 555),
        ('K2', 'A', 'skipped', '旧名', '["86000072"]', 1000, 666),
        ('P1', 'A', 'pending', 'p', '["86000071"]', 10, 0),
    ]
    for oid, aid, s, nick, devs, chat, live in ins:
        conn.execute('INSERT INTO auto_customers (openid, app_id, nickname, device_nos, status, last_chat_ms, last_live_check_at, last_processed_at) VALUES (?,?,?,?,?,?,?,?)',
                     (oid, aid, nick, devs, s, chat, live, 50))
    conn.commit()
    store = _StoreShim(conn)
    bumps = []
    self_obj = NS(
        _store=store, _customers={}, _pending_screen=[], _collect_needed=10,
        _batch_collected=0, _collected_total=0, _stats={}, _stop_batching=False, _collecting=True,
        _switch_fail_cd={}, run_id='r378', _bump=lambda k: bumps.append(k),
        _fail_run=lambda *a, **k: None,
    )
    CS = NS(CUSTOMER_PENDING='pending', CUSTOMER_FAILED='failed')
    g = {'claim_store': CS, 'CustomerRef': lambda **kw: NS(**kw), 'str': str, 'int': int, 'isinstance': isinstance, 'dict': dict, 'Any': object, '__builtins__': __builtins__}
    fn = types.FunctionType(co, g)
    items = [
        {'openid': 'K1', 'app_id': 'A', 'nickname': '9720454338', 'device_nos': ['9720454338'], 'last_chat_time_ms': 200000},
        {'openid': 'K2', 'app_id': 'A', 'nickname': '旧名2', 'device_nos': [], 'last_chat_time_ms': 500},
        {'openid': 'P1', 'app_id': 'A', 'nickname': 'p2', 'device_nos': ['86000071'], 'last_chat_time_ms': 30000},
        {'openid': 'N1', 'app_id': 'A', 'nickname': 'n', 'device_nos': ['86000078'], 'last_chat_time_ms': 40000},
    ]
    fn(self_obj, True, {'items': items}, '')

    def q(oid):
        return conn.execute('SELECT * FROM auto_customers WHERE openid=?', (oid,)).fetchone()
    k1 = q('K1')
    assert k1['status'] == 'skipped', f'K1 status must stay skipped: {k1["status"]}'
    assert k1['nickname'] == '9720454338' and json.loads(k1['device_nos']) == ['9720454338'], f'K1 metadata not refreshed: {dict(k1)}'
    assert int(k1['last_chat_ms']) == 200000 and int(k1['last_live_check_at']) == 0, f'K1 chat/live wrong: {dict(k1)}'
    k2 = q('K2')
    assert k2['status'] == 'skipped' and k2['nickname'] == '旧名2', f'K2 wrong: {dict(k2)}'
    assert json.loads(k2['device_nos']) == ['86000072'], 'empty device_nos must NOT wipe existing devices'
    assert int(k2['last_chat_ms']) == 1000 and int(k2['last_live_check_at']) == 666, 'older chat must not regress; live unchanged'
    p1 = q('P1')
    assert p1['status'] == 'pending' and p1['nickname'] == 'p2' and int(p1['last_chat_ms']) == 30000, f'P1 wrong: {dict(p1)}'
    n1 = q('N1')
    assert n1 is not None and n1['status'] == 'pending' and json.loads(n1['device_nos']) == ['86000078'], f'N1 wrong: {dict(n1)}'
    queued = sorted(x.openid for x in self_obj._pending_screen)
    assert queued == ['N1', 'P1'], f'only pending/failed/new should be queued, got {queued}'
    assert bumps == ['collected', 'collected'], f'bump wrong: {bumps}'
    assert 'K1' not in self_obj._customers and 'K2' not in self_obj._customers, 'skipped rows must not enter _customers'
    print('[PASS] T2 _on_collect 对已存在非 pending/failed 客户只刷元数据（昵称/设备/最近聊天），设备从空变有重置 last_live_check_at=0，不覆盖旧设备、不改状态、不入队')


class _FakeClaimScreen(types.ModuleType):
    def __init__(self, orders_map, calls):
        super().__init__('api_server.claim.claim_screen')
        self.orders_map = orders_map
        self.calls = calls

    def fetch_orders(self, dev):
        self.calls.append(dev)
        return self.orders_map.get(dev, [])


def _run_seed_case(exe, rows, orders_map, claims, now):
    co = get_method(exe, 'api_server.claim.runner.verdict', 'VerdictMixin', '_seed_pending_stars')
    conn = _new_conn()
    for r in rows:
        conn.execute('INSERT INTO auto_customers (openid, app_id, nickname, device_nos, status, first_seen_at, last_processed_at, last_chat_ms, last_live_check_at) VALUES (?,?,?,?,?,?,?,?,?)',
                     (r['oid'], 'A', r['oid'], json.dumps(r['devs']), r['status'], 1, r['proc'], r['chat'], r['live']))
    for on in claims:
        conn.execute('INSERT INTO auto_claims (order_no, openid, device_no) VALUES (?,?,?)', (on, 'X', 'X'))
    conn.commit()
    store = _StoreShim(conn)
    calls = []
    fake_cs = _FakeClaimScreen(orders_map, calls)
    old = sys.modules.get('api_server.claim.claim_screen')
    sys.modules['api_server.claim.claim_screen'] = fake_cs
    try:
        self_obj = NS(_store=store, run_id='r378', _queue_star=lambda *a, **k: None)
        g = {'CustomerRef': lambda **kw: NS(**kw), 'str': str, 'int': int, 'isinstance': isinstance, 'dict': dict, '__builtins__': __builtins__}
        fn = types.FunctionType(co, g)
        fn(self_obj)
    finally:
        if old is None:
            sys.modules.pop('api_server.claim.claim_screen', None)
        else:
            sys.modules['api_server.claim.claim_screen'] = old
    return conn, store, calls, fake_cs


def test_seed_live_priority_and_skipped(exe):
    now = int(time.time())
    m0 = int(datetime.datetime.now().replace(day=1, hour=0, minute=0, second=0, microsecond=0).timestamp() * 1000)
    now_ms = now * 1000
    paid_ok = datetime.datetime.fromtimestamp(now - 120).strftime('%Y-%m-%d %H:%M:%S')
    paid_old = datetime.datetime.fromtimestamp(now - 7200).strftime('%Y-%m-%d %H:%M:%S')
    rows = [
        {'oid': 'S1', 'status': 'skipped', 'devs': ['DEV_SKIP'], 'proc': now - 3600, 'chat': now_ms - 60000, 'live': 0},
        {'oid': 'S2', 'status': 'renewing', 'devs': ['DEV_REN'], 'proc': now - 600, 'chat': now_ms - 86400000 * 2, 'live': 0},
        {'oid': 'S3', 'status': 'invalid', 'devs': ['DEV_OLD'], 'proc': now - 100000, 'chat': m0 + 1000, 'live': 0},
        {'oid': 'S4', 'status': 'renewing', 'devs': ['DEV_RECENT'], 'proc': now - 1000, 'chat': now_ms - 1000, 'live': now - 600},
        {'oid': 'S5', 'status': 'skipped', 'devs': [], 'proc': now - 3600, 'chat': now_ms - 1000, 'live': 0},
        {'oid': 'S6', 'status': 'done', 'devs': ['DEV_DONE'], 'proc': now - 3600, 'chat': now_ms - 1000, 'live': 0},
    ]
    orders = {
        'DEV_SKIP': [{'orderNo': 'NEW1', 'paidAt': paid_ok, 'orderStatus': '已支付'}],
        'DEV_REN': [{'orderNo': 'OLDREN', 'paidAt': paid_old, 'orderStatus': '已支付'}],
        'DEV_OLD': [{'orderNo': 'CLAIMED', 'paidAt': paid_ok, 'orderStatus': '已支付'}],
    }
    conn, store, calls, _ = _run_seed_case(exe, rows, orders, ['CLAIMED'], now)
    assert calls == ['DEV_SKIP', 'DEV_REN', 'DEV_OLD'], f'query order/selection wrong: {calls}'
    def st(oid):
        return conn.execute('SELECT status, last_processed_at, last_live_check_at FROM auto_customers WHERE openid=?', (oid,)).fetchone()
    s1 = st('S1')
    assert s1['status'] == 'pending', f'S1 (skipped + new order after decision) must be requeued: {dict(s1)}'
    assert now - 2 <= int(s1['last_processed_at']) <= now + 10, f'S1 last_processed_at must bump near now (no +3600 future): {s1["last_processed_at"]}'
    assert st('S2')['status'] == 'renewing' and st('S3')['status'] == 'invalid', 'old/claimed orders must not requeue'
    assert st('S4')['status'] == 'renewing' and int(st('S4')['last_live_check_at']) == now - 600, 'recent live check must be skipped'
    assert st('S5')['status'] == 'skipped' and int(st('S5')['last_live_check_at']) == 0, 'empty device row must not be queried/updated'
    assert st('S6')['status'] == 'done' and int(st('S6')['last_live_check_at']) == 0, 'done must never be touched'
    assert int(st('S1')['last_live_check_at']) == now and int(st('S2')['last_live_check_at']) == now and int(st('S3')['last_live_check_at']) == now, 'checked rows should update last_live_check_at'
    ob = conn.execute('SELECT kind, payload FROM auto_sync_outbox').fetchall()
    assert len(ob) == 1 and ob[0]['kind'] == 'customer' and 'S1' in ob[0]['payload'], f'outbox wrong: {[dict(x) for x in ob]}'
    assert any(p == 'reconcile_live' and '1' in str(r) for p, r, _ in store.events), f'reconcile_live log missing: {store.events}'
    print('[PASS] T3 实时查单：skipped 纳入；判定后新单即回炉（写 pending+outbox）；判定后新活跃优先、其余 last_live_check_at 公平轮转；空设备/近期已查/done 不查；旧单/已领单不回炉')


def test_seed_no_regression_enqueue(exe):
    # 当同一轮有多个 device 时，首个命中后不得误跳后续客户多设备查询（v21 内层 break 缺陷修复）
    now = int(time.time())
    now_ms = now * 1000
    paid_ok = datetime.datetime.fromtimestamp(now - 120).strftime('%Y-%m-%d %H:%M:%S')
    rows = [
        {'oid': 'A1', 'status': 'renewing', 'devs': ['D_A1'], 'proc': now - 3600, 'chat': now_ms - 1000, 'live': 0},
        {'oid': 'A2', 'status': 'skipped', 'devs': ['D_A2a', 'D_A2b'], 'proc': now - 3600, 'chat': now_ms - 90000, 'live': 0},
    ]
    orders = {
        'D_A1': [{'orderNo': 'N1', 'paidAt': paid_ok, 'orderStatus': '已支付'}],
        'D_A2a': [],
        'D_A2b': [{'orderNo': 'N2', 'paidAt': paid_ok, 'orderStatus': '已支付'}],
    }
    conn, store, calls, _ = _run_seed_case(exe, rows, orders, [], now)
    assert calls == ['D_A1', 'D_A2a', 'D_A2b'], f'after first hit must still check all devices of later customer: {calls}'
    assert conn.execute('SELECT status FROM auto_customers WHERE openid=?', ('A1',)).fetchone()[0] == 'pending'
    assert conn.execute('SELECT status FROM auto_customers WHERE openid=?', ('A2',)).fetchone()[0] == 'pending'
    assert conn.execute('SELECT count(*) FROM auto_sync_outbox').fetchone()[0] == 2
    print('[PASS] T4 多命中不早停：首个命中后仍逐设备查完后续客户（A2 第二设备 D_A2b 命中），两个客户均回炉+outbox')


def test_core_invariants(exe):
    rv = get_method(exe, 'api_server.claim.runner.verdict', 'VerdictMixin', '_record_verdict')
    nest = {k.co_name: k for k in rv.co_consts if isinstance(k, types.CodeType)}
    assert '_is_confirmed_guide' in nest and '_is_explanatory' in nest
    assert nest['_is_confirmed_guide'].co_freevars == () and nest['_is_explanatory'].co_freevars == ()
    sk = get_method(exe, 'api_server.claim.claim_store', 'ClaimAutomationStore', 'skip_openids')
    oc = get_method(exe, 'api_server.claim.runner.collect', 'CollectMixin', '_on_collect')
    sd = get_method(exe, 'api_server.claim.runner.verdict', 'VerdictMixin', '_seed_pending_stars')
    assert sk.co_argcount == 1 and oc.co_argcount == 4 and sd.co_argcount == 1, 'signatures changed'
    assert '_switch_fail_cd' in str(oc.co_consts) or '_switch_fail_cd' in oc.co_names, '371 cooldown logic missing'
    og = get_method(exe, 'api_server.claim.runner.collect', 'CollectMixin', '_on_goto')
    assert 'main_goto_failed' in str(og.co_consts), '371 goto fallback missing'
    print('[PASS] T5 核心零回退：_record_verdict 375 双闸闭包无损；三函数签名未变；371 冷却/goto 回退仍在')


def test_set_customer_status_monotonic(exe):
    co = get_method(exe, 'api_server.claim.claim_store', 'ClaimAutomationStore', 'set_customer_status')
    conn = _new_conn()
    conn.execute("INSERT INTO auto_customers (openid, app_id, nickname, device_nos, status, first_seen_at, last_processed_at) VALUES ('P','A','n','[\"86000001\"]','pending',1,?)", (9999999999,))
    conn.execute("INSERT INTO auto_customers (openid, app_id, nickname, device_nos, status, first_seen_at, last_processed_at) VALUES ('Q','A','q','[]','pending',1,?)", (100,))
    conn.commit()
    queued = []

    class _S(_StoreShim):
        def queue_sync(self, kind, payload):
            queued.append((kind, payload))

    st = _S(conn)
    fn = types.FunctionType(co, {'_now_seconds': lambda: 500, 'json': json, 'str': str, 'int': int, '__builtins__': __builtins__})
    fn(st, 'P', 'A', 'done', True, True)
    r = conn.execute("SELECT status, last_processed_at FROM auto_customers WHERE openid='P'").fetchone()
    assert r['status'] == 'done' and int(r['last_processed_at']) == 10000000000, f'future-pending LWW guard failed: {dict(r)}'
    assert queued and queued[-1][0] == 'customer' and queued[-1][1]['status'] == 'done' and queued[-1][1]['last_processed_at'] == 10000000000, f'queue payload wrong: {queued[-1]}'
    fn(st, 'Q', 'A', 'done', True, True)
    r2 = conn.execute("SELECT status, last_processed_at FROM auto_customers WHERE openid='Q'").fetchone()
    assert r2['status'] == 'done' and int(r2['last_processed_at']) == 500, f'normal now stamp wrong: {dict(r2)}'
    fn(st, 'Q', 'A', 'skipped', False, True)
    r3 = conn.execute("SELECT status, last_processed_at FROM auto_customers WHERE openid='Q'").fetchone()
    assert r3['status'] == 'skipped' and r3['last_processed_at'] is None, 'processed=False must keep stamp None as before'
    print('[PASS] T6 set_customer_status 终态 stamp=max(now,旧+1)：压过回炉 pending 防云 LWW 盖回；正常客户仍取 now；processed=False 行为不变')


def test_apply_cloud_state_strict_compare(exe):
    co = get_method(exe, 'api_server.claim.claim_store', 'ClaimAutomationStore', 'apply_cloud_state')
    instrs = list(dis.get_instructions(co))
    cmps = [(i.opname, i.argval) for i in instrs if i.opname == 'COMPARE_OP']
    assert sum(1 for _, a in cmps if a == '<=') == 1, f'apply_cloud_state must use <= for customer LWW guard: {cmps}'
    assert sum(1 for _, a in cmps if a == '<') == 1, f'device_cache checked_at < compare must remain untouched: {cmps}'
    assert co.co_argcount == 2 and co.co_varnames[0] == 'self' and co.co_varnames[1] == 'state', 'signature changed'
    print('[PASS] T7 apply_cloud_state 客户合并比较改 <=（等值旧云快照不覆盖本地元数据），其余比较与签名不变')


def run_suite(exe_path=None):
    exe = exe_path or EXE_378
    test_skip_openids_only_true_terminal(exe)
    test_on_collect_refresh_meta_only(exe)
    test_seed_live_priority_and_skipped(exe)
    test_seed_no_regression_enqueue(exe)
    test_core_invariants(exe)
    test_set_customer_status_monotonic(exe)
    test_apply_cloud_state_strict_compare(exe)
    return 7


if __name__ == '__main__':
    print('suite groups:', run_suite())
