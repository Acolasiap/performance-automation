# -*- coding: utf-8 -*-
"""1.1.368 pyrt 离线测试：直接加载 patch_368 产物 PYZ 内函数字节码执行验证。"""
import os
import sys
import json
import time
import types
import sqlite3
import threading

sys.path[:0] = ['D:/upgrade_343', 'D:/2026-12-04-23-31-49']
import patch_369_pyrt as p369

EXE = os.environ.get('PYRT_369_OUT', r'D:/upgrade_343/out/zhima-pyrt-369.exe')
data = open(EXE, 'rb').read()


def find_method_in_module(co, cls_name, method_name):
    for c in co.co_consts:
        if isinstance(c, types.CodeType):
            if c.co_name == cls_name:
                for cc in c.co_consts:
                    if isinstance(cc, types.CodeType) and cc.co_name == method_name:
                        return cc
            r = find_method_in_module(c, cls_name, method_name)
            if r:
                return r
    return None


co_store_mod, _ = p369.load_mod(data, p369.MOD_STORE)
co_base_mod, _ = p369.load_mod(data, p369.MOD_BASE)

co_reset_store = find_method_in_module(co_store_mod, 'ClaimAutomationStore', 'reset_processing_customers')
co_reset_if = find_method_in_module(co_base_mod, 'ClaimRunEngineBase', '_reset_in_flight_customers')
co_finish = find_method_in_module(co_base_mod, 'ClaimRunEngineBase', '_finish_run')
co_fail = find_method_in_module(co_base_mod, 'ClaimRunEngineBase', '_fail_run')
assert all([co_reset_store, co_reset_if, co_finish, co_fail]), 'method code objects not found in pyrt 369'


def make_reset_store_fn(now_val=10000):
    g = {
        '_now_seconds': lambda: now_val,
        'CUSTOMER_PROCESSING': 'processing',
        'CUSTOMER_PENDING': 'pending',
        'json': json,
    }
    return types.FunctionType(co_reset_store, g)


class DBStore:
    def __init__(self, db_path):
        self.db_path = db_path
        self._lock = threading.Lock()
        self.sync_calls = []

    def _connect(self):
        outer = self

        class _Ctx:
            def __enter__(self):
                self.conn = sqlite3.connect(outer.db_path)
                self.conn.row_factory = sqlite3.Row
                return self.conn

            def __exit__(self, exc_type, exc, tb):
                try:
                    if exc_type is None:
                        self.conn.commit()
                    else:
                        self.conn.rollback()
                finally:
                    self.conn.close()
                return False

        return _Ctx()

    def queue_sync(self, kind, payload, connection=None):
        self.sync_calls.append((kind, payload))


def test_reset_processing_syncs_and_updates_ts():
    db = r'D:/upgrade_343/_test_368_reset.sqlite'
    if os.path.exists(db):
        os.remove(db)
    con = sqlite3.connect(db)
    con.execute('CREATE TABLE auto_customers (openid TEXT, app_id TEXT, nickname TEXT, device_nos TEXT, status TEXT, first_seen_at INTEGER, last_processed_at INTEGER)')
    rows = [
        ('o1', 'a1', 'n1', '["123"]', 'processing', 500, 9000),
        ('o2', 'a1', 'n2', '["456"]', 'processing', 501, 20000),  # 未来时间，必须 +1 超过它
        ('o3', 'a1', 'n3', '[]', 'processing', 502, None),
        ('o4', 'a1', 'n4', '[]', 'done', 503, 8000),
    ]
    con.executemany('INSERT INTO auto_customers VALUES (?,?,?,?,?,?,?)', rows)
    con.commit()
    con.close()

    st = DBStore(db)
    fn = make_reset_store_fn(10000)
    cnt = fn(st)
    assert cnt == 3, f'expected reset 3, got {cnt}'
    c2 = sqlite3.connect(db)
    r = dict((x[0], (x[1], x[2])) for x in c2.execute('SELECT openid, status, last_processed_at FROM auto_customers'))
    c2.close()
    assert r['o1'] == ('pending', 10000), r['o1']
    assert r['o2'] == ('pending', 20001), r['o2']
    assert r['o3'][0] == 'pending' and r['o3'][1] >= 10000, r['o3']
    assert r['o4'] == ('done', 8000), f'done must not be touched: {r["o4"]}'
    assert len(st.sync_calls) == 3
    for kind, pl in st.sync_calls:
        assert kind == 'customer' and pl['status'] == 'pending' and pl['last_processed_at'] > 0
    os.remove(db)


class FakeStore:
    def __init__(self, reset_cnt=7):
        self.reset_cnt = reset_cnt
        self.events = []
        self.runs_updated = []
        self.reset_calls = 0

    def reset_processing_customers(self):
        self.reset_calls += 1
        return self.reset_cnt

    def log_event(self, phase, result, error=None, run_id=None):
        self.events.append((phase, result, run_id))

    def update_run(self, run_id, status=None, stats=None):
        self.runs_updated.append((run_id, status))


class FakeEngine:
    def __init__(self):
        self.run_id = 'run_test_368'
        self._finished = False
        self._terminal_status = None
        self._current = object()
        self._collecting = True
        self._stop_batching = False
        self._stats = {'collected': 5}
        self._recheck_scope = 'pickup'
        self._store = FakeStore()
        self.drained = 0
        self.released = 0

    def _drain_sync(self):
        self.drained += 1

    def _release_cloud_lock(self):
        self.released += 1


def make_engine_fns():
    cs = types.SimpleNamespace(RUN_COMPLETED='completed', RUN_FAILED='failed')
    g_base = {'claim_store': cs}
    f_reset = types.FunctionType(co_reset_if, g_base)
    f_finish = types.FunctionType(co_finish, g_base)
    f_fail = types.FunctionType(co_fail, g_base)
    return f_reset, f_finish, f_fail


def test_reset_in_flight_no_recheck_skip_and_safe():
    f_reset, _, _ = make_engine_fns()
    e = FakeEngine()
    assert e._recheck_scope == 'pickup'
    f_reset(e, 'stop', '用户停止')
    assert e._store.reset_calls == 1, 'recheck_scope must NOT skip reset anymore'
    assert len(e._store.events) == 1 and '7' in e._store.events[0][1]
    # store 抛异常也不冒泡影响收尾
    e._store.reset_processing_customers = lambda: (_ for _ in ()).throw(RuntimeError('db locked'))
    f_reset(e, 'fail', 'err')  # should not raise


def test_finish_run_recovers_processing():
    f_reset, f_finish, _ = make_engine_fns()
    e = FakeEngine()
    e._reset_in_flight_customers = types.MethodType(f_reset, e)
    f_finish(e)
    assert e._finished is True and e._terminal_status == 'completed'
    assert e._store.reset_calls == 1, 'finish_run must recover processing'
    assert e._store.runs_updated[-1] == ('run_test_368', 'completed')
    assert e.drained == 1 and e.released == 1


def test_fail_run_view_error_retries_then_fails():
    f_reset, _, f_fail = make_engine_fns()
    e = FakeEngine()
    e._reset_in_flight_customers = types.MethodType(f_reset, e)
    vmsg = '收集失败：未找到星标筛选入口（列表未渲染完或页面不在聊天视图）'
    for i in range(1, 5):
        f_fail(e, vmsg)
        assert e._finished is False, f'view error attempt {i} must not fail run'
        assert e._drain_count() == 0
    assert len([ev for ev in e._store.events if ev[0] == 'collect']) == 4
    # 第 5 次真正落 failed 并回收 processing
    f_fail(e, vmsg)
    assert e._finished is True and e._terminal_status == 'failed'
    assert e._drain_count() == 1
    assert e._store.reset_calls == 1, 'real fail must also recover processing'
    assert e._store.runs_updated[-1] == ('run_test_368', 'failed')


def _attach_helpers():
    FakeEngine._drain_count = lambda self: self.drained
    f_reset, _, _ = make_engine_fns()
    FakeEngine._reset_in_flight_customers = f_reset


def test_fail_run_non_view_errors_fail_immediately():
    _, _, f_fail = make_engine_fns()
    e1 = FakeEngine()
    f_fail(e1, '收集失败：HTTP 502 上游不可用')
    assert e1._finished is True and e1._terminal_status == 'failed'
    e2 = FakeEngine()
    f_fail(e2, '读消息超时')
    assert e2._finished is True



def test_claim_engine_boot_unconditional_reset():
    co_auto, _ = p369.load_mod(data, p369.MOD_AUTO)
    co_ce = None
    for c in co_auto.co_consts:
        if isinstance(c, types.CodeType) and c.co_name == 'claim_engine':
            co_ce = c
    assert co_ce is not None

    class S:
        def __init__(self):
            self.reset_calls = 0
            self.events = []
        def active_run(self):
            return None  # 没有活动 run：原代码这里直接跳过 reset
        def reset_processing_customers(self):
            self.reset_calls += 1
            return 49
        def log_event(self, phase, result, error=None, run_id=None):
            self.events.append((phase, result, run_id))

    s = S()
    g = {
        '_ENGINE': None, '_RECOVERED': False,
        'claim_store_instance': lambda: s,
        'runner': types.SimpleNamespace(ClaimRunEngine=lambda store, log=None: object()),
        'erp': types.SimpleNamespace(append_proxy_log=lambda *a, **kw: None),
        'claim_store': types.SimpleNamespace(RUN_STOPPED='stopped'),
        'claim_cloud': types.SimpleNamespace(lock=lambda *a: True),
        'str': str, 'bool': bool, 'Exception': Exception,
    }
    fn = types.FunctionType(co_ce, g)
    eng = fn()
    assert eng is not None
    assert s.reset_calls == 1, f'boot with active_run=None must still reset once, got {s.reset_calls}'
    assert any(ev[0] == 'recover' and '49' in str(ev[1]) for ev in s.events)


if __name__ == '__main__':
    _attach_helpers()
    test_reset_processing_syncs_and_updates_ts()
    test_reset_in_flight_no_recheck_skip_and_safe()
    test_finish_run_recovers_processing()
    test_fail_run_view_error_retries_then_fails()
    test_fail_run_non_view_errors_fail_immediately()
    test_claim_engine_boot_unconditional_reset()
    print('ALL pyrt 369 tests PASSED (6 groups)')
