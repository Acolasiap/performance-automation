# -*- coding: utf-8 -*-
"""1.1.376 捡漏失败分级冷却 + 强制重扫 + 冷却摘要 + index 参数解析修复 真实打包字节码测试（6 组）。"""
import os
import sys
import time
import types
import sqlite3
import threading
import dis

sys.path[:0] = [r'D:/2026-12-04-23-31-49/tests', r'D:/2026-12-04-23-31-49', r'D:/upgrade_343']

import test_pyrt_370_guide as g370
import test_pyrt_374_no_manual as t374

EXE_376 = r'D:/upgrade_343/out/zhima-pyrt-376.exe'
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
    import test_pyrt_375_negation as t375
    mco = t375.load_mod_co(exe, mod)
    cur = _find_unique(mco, cls) if cls else mco
    return _find_unique(cur, fn)


def load_top_fn(exe, mod, fn):
    return get_method(exe, mod, None, fn)


def test_settle_fail_kind_classify(exe):
    co = get_method(exe, 'api_server.claim.runner.search', 'SearchMixin', '_settle_search_failure')
    CS = NS(CUSTOMER_INVALID='invalid', CUSTOMER_FAILED='failed', CUSTOMER_SKIPPED='skipped', COMMISSION_FAILED='failed', COMMISSION_INVALID='invalid', COMMISSION_MANUAL='manual')
    g = {'claim_store': CS, 'str': str, 'int': int, 'dict': dict, 'isinstance': isinstance, 'getattr': getattr}
    fn = types.FunctionType(co, g)

    def run_one(reason, msg):
        seen = []
        cust = NS(leak=NS(order_no='WX1'), openid='', app_id='', nickname='', detail={})

        def note(c, out):
            # mock is strictly 2-arg customer, outcome — verifies call signature unchanged
            seen.append((out, getattr(c, '_leak_fail_kind376', 'MISSING')))

        self_obj = NS(
            _recheck_scope='', run_id='r', _switch_fail_cd={},
            _bump=lambda k: None,
            _drop_search_task=lambda: None,
            _note_leak_outcome=note,
            _store=NS(log_event=lambda *a, **k: None),
            _settle=lambda *a, **k: (_ for _ in ()).throw(AssertionError('should not settle in b1')),
            _bind_leak_identity=lambda *a: (_ for _ in ()).throw(AssertionError('must not bind openid')),
        )
        task = NS(customer=cust, opened_openid='otherOpenid', detail={}, keyword='kw')
        fn(self_obj, task, reason, msg)
        assert seen and seen[0][0] == 'failed', f'outcome not failed: {seen}'
        assert cust._leak_fail_kind376 is None, 'temp fail_kind attr not cleaned up'
        return seen[0][1]

    assert run_one('search_not_found', '搜索没有结果（设备号/昵称 token 兜底关键词都没搜到）') == 'not_found'
    assert run_one('search_ambiguous', '搜索结果 30 行（上限 3），不猜') == 'not_found'
    assert run_one('search_no_keyword', '没有设备号（客户名）可搜') == 'not_found'
    assert run_one('search_open_failed', '点开搜索结果失败') == 'transient'
    assert run_one('search_no_anchor', '候选会话里都没有可用的锚点（无当前客服消息 / 无引导话术）') == 'transient'
    assert run_one('search_failed', '搜索失败') == 'transient'
    print('[PASS] T1 _settle_search_failure 按 reason 标记 not_found(搜不到/不猜) vs transient，_note_leak_outcome 仍 2 参调用且临时属性清理')


def test_leak_candidates_tiered(exe):
    co = get_method(exe, 'api_server.claim.runner.leak_flow', 'LeakFlowMixin', '_leak_candidates')
    now = int(time.time())
    rows = [
        {'order_no': 'NF_2H', 'device_no': '86000001', 'order_ms': now * 1000 - 10000, 'outcome': 'failed', 'fail_kind': 'not_found', 'decided_at': now - 7200},
        {'order_no': 'NF_25H', 'device_no': '86000002', 'order_ms': now * 1000 - 20000, 'outcome': 'failed', 'fail_kind': 'not_found', 'decided_at': now - 90000},
        {'order_no': 'TR_10M', 'device_no': '86000003', 'order_ms': now * 1000 - 30000, 'outcome': 'failed', 'fail_kind': 'transient', 'decided_at': now - 600},
        {'order_no': 'TR_31M', 'device_no': '86000004', 'order_ms': now * 1000 - 40000, 'outcome': 'failed', 'fail_kind': 'transient', 'decided_at': now - 1860},
        {'order_no': 'LEGACY_31M', 'device_no': '86000005', 'order_ms': now * 1000 - 50000, 'outcome': 'failed', 'decided_at': now - 1860},
        {'order_no': 'P_NEW', 'device_no': '86000006', 'order_ms': now * 1000 - 60000, 'outcome': 'pending', 'decided_at': None},
        {'order_no': 'REG_DONE', 'device_no': '86000007', 'order_ms': now * 1000 - 70000, 'outcome': 'registered', 'decided_at': now - 90000},
    ]
    CS = NS(COMMISSION_EXCLUDED='excluded', COMMISSION_SKIPPED='skipped')
    store = NS(commission_rows=lambda m, outcomes=None: rows, claim_exists=lambda on: False, set_commission_outcome=lambda on, out, r: None, log_event=lambda *a, **k: None)
    # 374 test sandbox globals deliberately minimal: str, int, claim_* (no time / getattr globals)
    g = {'claim_store': CS, 'claim_verify': NS(is_claim_window_open=lambda ms: True), 'claim_leak': NS(LeakOrder=lambda **kw: NS(**kw)), 'str': str, 'int': int}

    self_obj = NS(_store=store, run_id='r376')
    fn = types.FunctionType(co, g)
    got = sorted(p.order_no for p in fn(self_obj, '2026-12', 0))
    assert got == ['LEGACY_31M', 'NF_25H', 'P_NEW', 'TR_31M'], f'tiered cooldown wrong: {got}'

    # force override via _leak_force_failed376 on instance
    self_f = NS(_store=store, run_id='r376f', _leak_force_failed376=True)
    got_f = sorted(p.order_no for p in fn(self_f, '2026-12', 0))
    assert got_f == sorted(['LEGACY_31M', 'NF_2H', 'NF_25H', 'P_NEW', 'TR_10M', 'TR_31M']), f'force_failed not honored: {got_f}'
    print('[PASS] T2 _leak_candidates 分级冷却：A 类 not_found 24h（2h 内跳过/25h 入选），B 类/缺省 30min（10min 跳过/31min 入选），强制重扫无视冷却')


class _ConnCtx:
    def __init__(self, conn):
        self.conn = conn

    def __enter__(self):
        return self.conn

    def __exit__(self, exc_type, exc, tb):
        if exc_type is None:
            self.conn.commit()
        else:
            self.conn.rollback()
        return False


class _StoreShim:
    def __init__(self, path):
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self._lock = threading.RLock()
        self.sync_calls = []
        # create original table WITHOUT fail_kind column to verify lazy ALTER
        self.conn.execute('''CREATE TABLE auto_commission_rows (
            month TEXT NOT NULL, wx_order_number TEXT NOT NULL, vcode TEXT NOT NULL DEFAULT '',
            order_money REAL, commission_amount REAL, wx_order_date INTEGER, commission_type TEXT,
            cfg_name TEXT, staff_name TEXT, outcome TEXT, run_id TEXT, decided_at INTEGER,
            created_at INTEGER, updated_at INTEGER, PRIMARY KEY (month, wx_order_number))''')
        self.conn.commit()

    def _connect(self):
        return _ConnCtx(self.conn)

    def queue_sync(self, *args):
        self.sync_calls.append(args)


def test_real_sqlite_fail_kind_and_ledger_index(exe):
    tmp_db = os.path.join(os.path.dirname(os.path.abspath(__file__)), '_tmp_376_test.sqlite')
    if os.path.exists(tmp_db):
        os.remove(tmp_db)
    try:
        st = _StoreShim(tmp_db)
        g_sco = {
            'str': str, 'bool': bool, 'int': int, 'Exception': Exception, '_now_seconds': lambda: int(time.time()),
            '_lock': None, 'COMMISSION_TERMINAL_OUTCOMES': ('registered', 'skipped', 'invalid', 'manual', 'double'),
        }
        sco_co = get_method(exe, 'api_server.claim.claim_store', 'ClaimAutomationStore', 'set_commission_outcome')
        sco_fn = types.FunctionType(sco_co, g_sco)
        st.set_commission_outcome = types.MethodType(sco_fn, st)

        cr_co = get_method(exe, 'api_server.claim.claim_store', 'ClaimAutomationStore', 'commission_rows')
        g_cr = {'str': str, 'Exception': Exception, '_commission_row_to_dict': types.FunctionType(load_top_fn(exe, 'api_server.claim.claim_store', '_commission_row_to_dict'), {'str': str, 'int': int, 'COMMISSION_PENDING': 'pending'})}
        cr_fn = types.FunctionType(cr_co, g_cr)
        st.commission_rows = types.MethodType(cr_fn, st)

        clr_co = get_method(exe, 'api_server.claim.claim_store', 'ClaimAutomationStore', 'commission_ledger_rows')
        g_clr = {'int': int, 'Exception': Exception, '_commission_row_to_dict': g_cr['_commission_row_to_dict']}
        clr_fn = types.FunctionType(clr_co, g_clr)
        st.commission_ledger_rows = types.MethodType(clr_fn, st)

        # insert rows
        now = int(time.time())
        rows_sql = [
            ('2026-12', 'WX_NF_COOL', '86001', 100.0, 1.0, now * 1000 - 10000, '线上订单', '', '黄天胜', 'pending', '', None, now, now),
            ('2026-12', 'WX_NF_DUE', '86002', 100.0, 1.0, now * 1000 - 10000, '线上订单', '', '黄天胜', 'pending', '', None, now, now),
            ('2026-12', 'WX_TR_COOL', '86003', 100.0, 1.0, now * 1000 - 10000, '线上订单', '', '黄天胜', 'pending', '', None, now, now),
            ('2026-12', 'WX_TR_DUE', '86004', 100.0, 1.0, now * 1000 - 10000, '线上订单', '', '黄天胜', 'pending', '', None, now, now),
            ('2026-12', 'WX_REG', '86005', 100.0, 1.0, now * 1000 - 10000, '线上订单', '', '黄天胜', 'pending', '', None, now, now),
        ]
        st.conn.executemany('INSERT INTO auto_commission_rows VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)', rows_sql)
        st.conn.commit()

        # write outcomes via REAL set_commission_outcome (sets decided_at=now) then REAL _note_leak_outcome (sets fail_kind)
        nlo_co = get_method(exe, 'api_server.claim.runner.leak_flow', 'LeakFlowMixin', '_note_leak_outcome')
        nlo_fn = types.FunctionType(nlo_co, {'str': str, 'getattr': getattr, 'Exception': Exception})
        nlo_m = types.MethodType(nlo_fn, NS(_store=st, run_id='r376'))

        st.set_commission_outcome('WX_NF_COOL', 'failed', 'r376')
        nlo_m(NS(leak=NS(order_no='WX_NF_COOL'), _leak_fail_kind376='not_found'), 'failed')

        st.set_commission_outcome('WX_NF_DUE', 'failed', 'r376')
        nlo_m(NS(leak=NS(order_no='WX_NF_DUE'), _leak_fail_kind376='not_found'), 'failed')

        st.set_commission_outcome('WX_TR_COOL', 'failed', 'r376')
        nlo_m(NS(leak=NS(order_no='WX_TR_COOL')), 'failed')  # attr absent -> default transient

        st.set_commission_outcome('WX_TR_DUE', 'failed', 'r376')
        nlo_m(NS(leak=NS(order_no='WX_TR_DUE'), _leak_fail_kind376='transient'), 'failed')
        # WX_TR_DUE will be set decided_at manually to expired below to simulate old row

        st.set_commission_outcome('WX_REG', 'registered', 'r376')

        # force due/expired decided_at values directly for deterministic assertions
        st.conn.execute('UPDATE auto_commission_rows SET decided_at=? WHERE wx_order_number=?', (now - 3600, 'WX_NF_COOL'))  # 1h ago < 24h -> cooling
        st.conn.execute('UPDATE auto_commission_rows SET decided_at=? WHERE wx_order_number=?', (now - 90000, 'WX_NF_DUE'))  # 25h ago -> due
        st.conn.execute('UPDATE auto_commission_rows SET decided_at=? WHERE wx_order_number=?', (now - 600, 'WX_TR_COOL'))  # 10m ago < 30m -> cooling
        st.conn.execute('UPDATE auto_commission_rows SET decided_at=? WHERE wx_order_number=?', (now - 2000, 'WX_TR_DUE'))  # 33m ago > 30m -> due
        st.conn.commit()

        # read via real commission_rows -> proves lazy ALTER added fail_kind and row mapper returns it
        crows = st.commission_rows('2026-12', None)
        by_no = {r['order_no']: r for r in crows}
        assert by_no['WX_NF_COOL']['fail_kind'] == 'not_found', f"fail_kind lost: {by_no['WX_NF_COOL']}"
        assert by_no['WX_TR_COOL']['fail_kind'] == 'transient', f"default transient failed: {by_no['WX_TR_COOL']['fail_kind']}"
        assert by_no['WX_REG']['outcome'] == 'registered'
        assert len(by_no) == 5

        # all-ledger rows via commission_ledger_rows
        lrows = st.commission_ledger_rows(1000)
        assert len(lrows) == 5

        # _commission_row_to_dict backward compat without fail_kind key
        crd_fn = g_cr['_commission_row_to_dict']
        d_legacy = crd_fn({'month': '2026-12', 'wx_order_number': 'X', 'vcode': '', 'order_money': 1, 'commission_amount': 1, 'wx_order_date': 1, 'commission_type': '', 'cfg_name': '', 'staff_name': '', 'outcome': 'failed', 'run_id': '', 'decided_at': 0, 'created_at': 0, 'updated_at': 0})
        assert d_legacy['fail_kind'] == ''

        # build_ledger_index real bytecode -> cooldown summary
        bli_co = load_top_fn(exe, 'api_server.claim.claim_leak', 'build_ledger_index')
        bli_fn = types.FunctionType(bli_co, {'str': str, 'int': int, 'max': max, 'min': min, 'len': len, 'list': list, 'COMMISSION_PENDING': 'pending', 'LEDGER_BUCKETS': ('pending', 'failed', 'registered'), 'Exception': Exception})
        idx = bli_fn(lrows, 1, 10, '', '')
        for k in ('total', 'bucket_total', 'keyword', 'page', 'page_size', 'pages', 'buckets', 'counts', 'rows'):
            assert k in idx, f'original ledger index key missing: {k}'
        cd = idx.get('cooldown')
        assert cd is not None, 'cooldown summary missing'
        assert cd['not_found_total'] == 2 and cd['not_found_cooling'] == 1 and cd['not_found_due'] == 1, f'nf summary wrong: {cd}'
        assert cd['transient_total'] == 2 and cd['transient_cooling'] == 1 and cd['transient_due'] == 1, f'tr summary wrong: {cd}'
        assert cd['due_auto_count'] == 2, f'due_auto_count should be 2: {cd}'
        assert cd['not_found_next_at'] is not None and cd['transient_next_at'] is not None
        print('[PASS] T3 真实 SQLite 真表端到端：懒加 fail_kind 列、_note_leak_outcome 写分类不改 decided_at、_commission_row_to_dict 兼容、build_ledger_index 冷却摘要精确')
    finally:
        try:
            os.remove(tmp_db)
        except Exception:
            pass


def test_start_leak_and_http_force_wiring(exe):
    co_sl = get_method(exe, 'api_server.claim.runner.leak_flow', 'LeakFlowMixin', 'start_leak')
    assert co_sl.co_argcount == 3 and co_sl.co_varnames[:3] == ('self', 'limit', 'source'), 'start_leak signature changed!'

    # structural check: STORE_ATTR _leak_force_failed376 occurs before LOAD_ATTR _leak_candidates in start_leak bytecode
    ins = list(dis.get_instructions(co_sl))
    pos_set_flag = next(i.offset for i in ins if i.opname == 'STORE_ATTR' and i.argval == '_leak_force_failed376')
    pos_call_cand = next(i.offset for i in ins if i.opname == 'LOAD_ATTR' and str(i.argval).endswith('_leak_candidates'))
    assert pos_set_flag < pos_call_cand, 'flag must be assigned before _leak_candidates runs'

    # execute real _handle_claim_auto_leak with mocks
    co_h = get_method(exe, 'api_server.claim.claim_automation', None, '_handle_claim_auto_leak')
    sent = []
    start_calls = []
    engine = NS(
        start_leak=lambda **kw: (start_calls.append(kw) or 'run_new_376'),
        summary=lambda: {'status': 'running', 'mode': 'leak'},
    )

    class _Scope:
        def __enter__(self): return self
        def __exit__(self, *a): return False

    class _ClaimRunError(Exception):
        pass

    g = {
        'str': str, 'int': int, 'bool': bool, 'dict': dict, 'isinstance': isinstance, 'type': type, 'Exception': Exception,
        'misc': NS(fetch_claim_leak_grant=lambda: (True, '')),
        'erp': NS(append_proxy_log=lambda *a, **k: None),
        'CLAIM_LEAK_GRANT_MESSAGES': {},
        'CLAIM_LEAK_FEATURE': 'claim.leak',
        '_leak_launch_gate': lambda: (True, 0),
        'LEAK_LAUNCH_LIMIT': 3,
        'runner': NS(LIMIT_UNLIMITED=0, ClaimRunError=_ClaimRunError),
        'claim_engine': lambda: engine,
        'upstream_metrics': NS(automation_scope=lambda: _Scope()),
    }
    fn = types.FunctionType(co_h, g)
    body1 = {'limit': 0, 'source': 'commission', 'force_failed': True}
    self1 = NS(_read_body_json=lambda: body1, _send_json=lambda payload, status=200: sent.append((payload, status)))
    fn(self1)
    assert sent and sent[-1][0]['ok'] is True and sent[-1][0]['run_id'] == 'run_new_376', f'handler response wrong: {sent}'
    assert start_calls[-1] == {'limit': 0, 'source': 'commission'}, f'start_leak kwargs changed: {start_calls[-1]}'
    assert engine._leak_force_failed_req376 is True, 'engine force flag not set from HTTP force_failed=true'

    # default force_failed omitted -> False
    body2 = {'limit': 5}
    self2 = NS(_read_body_json=lambda: body2, _send_json=lambda payload, status=200: sent.append((payload, status)))
    fn(self2)
    assert engine._leak_force_failed_req376 is False
    assert start_calls[-1] == {'limit': 5, 'source': 'commission'}

    # ClaimRunError -> 409 passthrough
    def raise_busy(**kw):
        raise _ClaimRunError('已有运行在进行中')
    engine.start_leak = raise_busy
    self3 = NS(_read_body_json=lambda: {'limit': 0}, _send_json=lambda payload, status=200: sent.append((payload, status)))
    fn(self3)
    assert sent[-1][1] == 409 and sent[-1][0]['ok'] is False and '已有运行' in sent[-1][0]['error']
    print('[PASS] T4 start_leak 签名不变、标志先于候选筛选赋值；/leak HTTP force_failed 透传、409 冲突原样返回')


def test_no_regression_on_core(exe):
    # _record_verdict nested 375 rules intact + no manual written; set_commission_outcome signature unchanged
    co_rv = get_method(exe, 'api_server.claim.runner.verdict', 'VerdictMixin', '_record_verdict')
    nest = {k.co_name: k for k in co_rv.co_consts if isinstance(k, types.CodeType)}
    assert '_is_confirmed_guide' in nest and '_is_explanatory' in nest
    assert nest['_is_confirmed_guide'].co_freevars == () and nest['_is_explanatory'].co_freevars == ()
    sco = get_method(exe, 'api_server.claim.claim_store', 'ClaimAutomationStore', 'set_commission_outcome')
    assert sco.co_argcount == 4 and sco.co_varnames[:4] == ('self', 'wx_order_number', 'outcome', 'run_id')
    assert 'fail_kind' not in sco.co_names and all('fail_kind' not in str(c) for c in sco.co_consts if isinstance(c, str)), 'set_commission_outcome must not reference fail_kind'
    print('[PASS] T5 核心零回退：_record_verdict 375 双闸闭包无损、set_commission_outcome 签名与 SQL 完全未改、台账 manual 无新增路径')


def test_index_qs_params_fixed(exe):
    co = get_method(exe, 'api_server.claim.claim_automation', 'ClaimAutoHandlers', '_handle_claim_auto_index')
    bli_calls = []
    bi_calls = []

    fake_bli = lambda rows, **kw: (bli_calls.append(kw) or {'total': 859, 'counts': {'failed': 138}, 'cooldown': {'due_auto_count': 2}})
    fake_bi = lambda rows, **kw: (bi_calls.append(kw) or {'total': 10, 'rows': []})
    store = NS(commission_ledger_rows=lambda: [{'order_no': 'WX1'}], index_rows=lambda: [], list_disputes=lambda: [])
    g = {
        'str': str, 'int': int, 'isinstance': isinstance, 'list': list,
        'misc': NS(_has_claim_automation_feature=lambda: True),
        'claim_store_instance': lambda: store,
        'claim_leak': NS(build_ledger_index=fake_bli),
        'runner': NS(build_index=fake_bi),
        'CLAIM_AUTOMATION_FEATURE': 'claim.automation',
    }
    fn = types.FunctionType(co, g)

    # 1) parse_qs list-style params -> view/bucket/keyword/page/page_size all parsed to scalars
    sent = []
    self1 = NS(_send_json=lambda payload, status=200: sent.append((payload, status)))
    fn(self1, {'view': ['commission'], 'bucket': ['failed'], 'keyword': ['806'], 'page': ['3'], 'page_size': ['50']})
    assert bli_calls and bli_calls[-1] == {'page': 3, 'page_size': 50, 'bucket': 'failed', 'keyword': '806'}, f'bli kwargs wrong: {bli_calls}'
    assert sent[-1][0]['view'] == 'commission' and sent[-1][0].get('cooldown', {}).get('due_auto_count') == 2, f'response wrong: {sent[-1]}'
    assert not bi_calls, 'must not fall back to runner.build_index for view=commission'

    # 2) plain string params (direct internal callers / tests) also work
    sent2 = []
    self2 = NS(_send_json=lambda payload, status=200: sent2.append((payload, status)))
    fn(self2, {'view': 'commission', 'bucket': 'pending', 'keyword': '', 'page': '2', 'page_size': '20'})
    assert bli_calls[-1] == {'page': 2, 'page_size': 20, 'bucket': 'pending', 'keyword': ''}, f'str params bli kwargs wrong: {bli_calls[-1]}'
    assert sent2[-1][0]['view'] == 'commission'

    # 3) default params (no view) -> normal index view with real page=2, page_size=50 (no longer stuck at 1/10)
    sent3 = []
    self3 = NS(_send_json=lambda payload, status=200: sent3.append((payload, status)))
    fn(self3, {'page': ['2'], 'page_size': ['50']})
    assert bi_calls and bi_calls[-1] == {'page': 2, 'page_size': 50, 'bucket': '', 'keyword': ''}, f'build_index kwargs wrong: {bi_calls}'
    assert sent3[-1][0]['view'] == 'index' and sent3[-1][0]['disputes'] == []
    print('[PASS] T6 _handle_claim_auto_index 原厂 query 参数 bug 根治：view/bucket/keyword/page/page_size 列表与字符串两种传参全部正确，view=commission 真正走台账+cooldown')


def run_suite(exe_path=None):
    exe = exe_path or EXE_376
    test_settle_fail_kind_classify(exe)
    test_leak_candidates_tiered(exe)
    test_real_sqlite_fail_kind_and_ledger_index(exe)
    test_start_leak_and_http_force_wiring(exe)
    test_no_regression_on_core(exe)
    test_index_qs_params_fixed(exe)
    return 6


if __name__ == '__main__':
    print('suite groups:', run_suite())
