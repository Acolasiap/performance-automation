"""1.1.374 转人工全自动化处理 · 真实打包字节码离线测试。

只从产出的 zhima-pyrt-374.exe PYZ 解包加载函数 code 对象执行（铁律：不能只测脚本内编译的源码对象）。
覆盖：
1) eligible_orders 余额支付前置排除（submit.payMethod 与顶层 payMethod）；
2) _record_verdict：no_staff_message 历史读全->invalid+去星+台账 invalid；未读全->failed+30min 冷却+不去星；guidance_unavailable->failed+冷却；
   outcome_for_settlement 全状态 x 全 reason 笛卡尔积永不返回 'manual'；
3) _settle_search_failure：leak 未确认本人（含 opened_openid 非空陷阱）不绑错 openid 不写 manual；普通兜底搜索失败落 failed+2h 冷却；pickup 原规则不回归；
4) _leak_candidates：failed 1h 内冷却跳过、过冷却（含 decided_at>0）真重扫、其他原规则不变；
5) _judge_leak：同客户（同卡 userId == customer.openid）切设备精确原单号定位；跨客户 card userId 不符硬闸绝不启用换单兜底；
   同卡同分钟同金额唯一未登记兜底成功/多笔不猜/余额支付或已登不选；仍找不到自动 skipped+台账 skipped 不转人工；
6) _submit_claim/_submit_pending：余额支付被拒自动排除清星；临时失败延迟重试不写 manual 不清截图、冷却中不重复提交、到期强制复查 ERP 已登自动闭环；
   断链无截图 listed 自愈（done->registered 核销，invalid->invalid 核销，hit 孤儿自动补图）。
"""
import os
import sys
import time
import types
import struct
import zlib
import marshal
import dis
sys.path[:0] = ['D:/upgrade_343', 'D:/2026-12-04-23-31-49', 'D:/2026-12-04-23-31-49/tests']
import patch_custom_v5 as v5
EXE_374 = 'D:/upgrade_343/out/zhima-pyrt-374.exe'

def load_mod_code(exe_path, modname):
    raw = open(exe_path, 'rb').read()
    cp, ps, pl, to, tl, pyver, pylib, entries = v5.parse_exe(raw)
    pe = next((e for e in entries if e['name'] == 'PYZ.pyz'))
    pyz = raw[ps + pe['off']:ps + pe['off'] + pe['clen']]
    toc = dict(marshal.loads(pyz[struct.unpack('!i', pyz[8:12])[0]:]))
    t, mp, ml = toc[modname]
    b = zlib.decompress(pyz[mp:mp + ml])
    return marshal.loads(b[16 if b[:4] == bytes.fromhex('cb0d0d0a') else 0:])

def find_direct_or_nested(c, name):
    for k in c.co_consts:
        if isinstance(k, types.CodeType):
            if k.co_name == name:
                return k
            r = find_direct_or_nested(k, name)
            if r is not None:
                return r
    return None

def get_method(exe_path, modname, clsname, fnname):
    mco = load_mod_code(exe_path, modname)
    if clsname is None:
        c = find_direct_or_nested(mco, fnname)
        assert c is not None and c.co_name == fnname, f'fn {fnname} not found in {modname}'
        return c
    cc = next((k for k in mco.co_consts if isinstance(k, types.CodeType) and k.co_name == clsname))
    c = next((k for k in cc.co_consts if isinstance(k, types.CodeType) and k.co_name == fnname))
    return c

class NS(types.SimpleNamespace):

    def __init__(self, _d=None, **kw):
        super().__init__(**_d or {}, **kw)

def make_fake_import(qicheng_client_stub):
    real_import = __import__

    def _imp(name, globals=None, locals=None, fromlist=(), level=0):
        if level == 2 and name == 'qicheng':
            return types.SimpleNamespace(qicheng_client=qicheng_client_stub)
        return real_import(name, globals, locals, fromlist, level)
    return _imp
CS = NS(CUSTOMER_PENDING='pending', CUSTOMER_SKIPPED='skipped', CUSTOMER_HIT='hit', CUSTOMER_PROCESSING='processing', CUSTOMER_DONE='done', CUSTOMER_FAILED='failed', CUSTOMER_MANUAL='manual', CUSTOMER_INVALID='invalid', CUSTOMER_WAITING='waiting', CUSTOMER_RENEWING='renewing', COMMISSION_PENDING='pending', COMMISSION_FAILED='failed', COMMISSION_CLAIMABLE='claimable', COMMISSION_REGISTERED='registered', COMMISSION_DOUBLE='double', COMMISSION_DISPUTED='disputed', COMMISSION_MANUAL='manual', COMMISSION_INVALID='invalid', COMMISSION_SKIPPED='skipped', COMMISSION_EXCLUDED='excluded')
CV_REASONS = NS(REASON_NO_DEVICE_NO='no_device_no', REASON_NO_ORDER='no_order', REASON_ALREADY_REGISTERED='already_registered', REASON_REGISTERED_BY_SELF='registered_by_self', REASON_NO_STAFF_MESSAGE='no_staff_message', REASON_ORDER_EXPIRED='order_before_cutoff', REASON_MONTH_CLOSED='month_closed', REASON_NO_ORDER_WAITING='no_order_waiting', REASON_RENEWAL_WAITING='renewal_waiting', REASON_INVALID_NO_RENEWAL='invalid_no_renewal', REASON_INVALID_NO_ORDER_TIMEOUT='invalid_no_order_timeout', REASON_ELIGIBLE='eligible', REASON_ELIGIBLE_GUIDED='eligible_guided', REASON_ELIGIBLE_FIRST_CHARGE='eligible_first_charge', REASON_ELIGIBLE_SAME_DAY='eligible_same_day', REASON_INVALID_AFTER_ORDER='invalid_after_order', REASON_INVALID_NO_GUIDANCE='invalid_no_guidance', REASON_GUIDANCE_UNAVAILABLE='guidance_unavailable', REASON_DOUBLE_REGISTERED='double_registered', REASON_MONTH_CLOSED_SKIPPED='month_closed')
CONST_NS = NS(REVIEW_LISTED='listed', REVIEW_REGISTERED='registered', REVIEW_SUBMIT_FAILED='submit_failed', REVIEW_SUBMIT_UNVERIFIED='submit_unverified', REVIEW_REGISTERED_ELSEWHERE='registered_elsewhere', REVIEW_MONTH_CLOSED='month_closed', REVIEW_NO_EVIDENCE='no_evidence', REVIEW_SUBMITTING='submitting', REVIEW_DOUBLE_REGISTERED='double_registered', REVIEW_NO_EVIDENCE_KEY='no_evidence', REASON_SUBMIT_NO_EVIDENCE='submit_no_evidence', REASON_SUBMIT_FAILED='submit_failed', REASON_SUBMIT_UNVERIFIED='submit_unverified', REASON_SUBMIT_RECHECK_FAILED='submit_recheck_failed', REASON_SUBMIT_BUILD_FAILED='submit_build_failed', REASON_REGISTERED='registered', REASON_DOUBLE_REGISTERED='double_registered', REASON_REGISTERED_ELSEWHERE='registered_elsewhere', MODE_REGISTER='register', MODE_LEAK='leak', MODE_RECHECK='recheck', SUBMITS_PER_TICK=5, SEARCH_PURPOSE_REGISTER='register', RECHECK_SCOPE_NEW='new', RECHECK_SCOPE_RENEWAL='renewal')

def test_eligible_orders(exe):
    co = get_method(exe, 'api_server.claim.claim_verify', None, 'eligible_orders')
    g = {'parse_order_time_ms': lambda s: 1798000000000 if s and '2026-12-20' in str(s) else 1767225600000 if s and '2026-01-01' in str(s) else None, 'CLAIM_CUTOFF_DATE': '2026-06-01', 'is_claim_window_open': lambda ms, now_ms=None: True}
    fn = types.FunctionType(co, g)
    good1 = {'orderNo': 'O1', 'paidAt': '2026-12-20 10:00:00', 'submit': {'payMethod': '微信支付'}}
    bal1 = {'orderNo': 'WM1', 'paidAt': '2026-12-20 11:00:00', 'submit': {'payMethod': '余额支付'}}
    bal2 = {'orderNo': 'O_BAL2', 'paidAt': '2026-12-20 12:00:00', 'payMethod': '余额支付'}
    good2 = {'orderNo': 'MH2', 'paidAt': '2026-12-20 13:00:00', 'submit': {'payMethod': '通莞金服公众号支付'}}
    got = fn([good1, bal1, bal2, good2], None)
    assert [x['orderNo'] for x in got] == ['O1', 'MH2'], f'balance orders not excluded: {got}'
    print('[PASS] 1 eligible_orders 余额支付前置排除')

def test_outcome_never_manual(exe):
    co = get_method(exe, 'api_server.claim.claim_leak', None, 'outcome_for_settlement')
    g = {'claim_store': CS, 'claim_verify': CV_REASONS, 'COMMISSION_CLAIMABLE': CS.COMMISSION_CLAIMABLE, 'COMMISSION_REGISTERED': CS.COMMISSION_REGISTERED, 'COMMISSION_DISPUTED': CS.COMMISSION_DISPUTED, 'COMMISSION_INVALID': CS.COMMISSION_INVALID, 'COMMISSION_MANUAL': CS.COMMISSION_MANUAL, 'COMMISSION_FAILED': CS.COMMISSION_FAILED, 'COMMISSION_SKIPPED': CS.COMMISSION_SKIPPED}
    fn = types.FunctionType(co, g)
    statuses = [CS.CUSTOMER_HIT, CS.CUSTOMER_DONE, CS.CUSTOMER_FAILED, CS.CUSTOMER_MANUAL, CS.CUSTOMER_INVALID, CS.CUSTOMER_SKIPPED, CS.CUSTOMER_WAITING, CS.CUSTOMER_PROCESSING, '']
    reasons = [''] + [v for k, v in vars(CV_REASONS).items()]
    for st in statuses:
        for rs in reasons:
            out = fn(st, rs)
            assert out != 'manual', f'outcome_for_settlement returned manual for ({st}, {rs})!'
    assert fn('invalid', 'no_staff_message') == CS.COMMISSION_INVALID
    assert fn('failed', 'no_staff_message') == CS.COMMISSION_FAILED
    assert fn('failed', 'guidance_unavailable') == CS.COMMISSION_FAILED
    assert fn('manual', 'no_staff_message') == CS.COMMISSION_FAILED
    print(f'[PASS] 2a outcome_for_settlement 全笛卡尔积（{len(statuses)}x{len(reasons)}）零 manual')

class VerdictEngineStub:

    def __init__(self):
        self.settled = []
        self.bumps = []
        self.star_q = []
        self.leak_outcomes = []
        self.evidence_q = []
        self.submit_q = []
        self.run_id = 'run_t374'

    def _bump(self, k):
        self.bumps.append(k)

    def _settle(self, customer, status, reason, detail):
        self.settled.append((status, reason, detail))

    def _queue_star(self, customer):
        self.star_q.append(customer.openid)

    def _note_leak_outcome(self, customer, outcome):
        self.leak_outcomes.append(outcome)

    def _enqueue_evidence(self, order_no):
        self.evidence_q.append(order_no)

    def _enqueue_submit(self, order_no):
        self.submit_q.append(order_no)

def build_verdict_fn(exe):
    co_v = load_mod_code(exe, 'api_server.claim.runner.verdict')
    rv = find_direct_or_nested(co_v, '_record_verdict')
    needed = set((i.argval for i in dis.get_instructions(rv) if i.opname == 'LOAD_GLOBAL'))
    g = {'str': str, 'dict': dict, 'list': list, 'getattr': getattr, 'int': int, 'all': all, 'next': next, 'Exception': Exception, 'max': max, 'float': float, 'isinstance': isinstance, 'bool': bool, 'any': any, 'set': set, 'claim_verify': NS({**vars(CV_REASONS), 'build_evidence': lambda v: {'reason': v.get('reason')}}), 'claim_store': CS, 'constants': CONST_NS, 'jev': NS({'judge_guidance': lambda *a, **k: {'available': True, 'guided': False}}), 'claim_cloud': NS({'machine_id': lambda: 'm1'}), 'claim_ingest': NS({'prewarm': lambda *a, **k: None}), 'claim_leak': NS({'outcome_for_settlement': lambda s, r: 'fallback_outcome'}), '_registration_fields': lambda *a, **k: {}, '_double_registrant_is_self': lambda *a: False, '_registrant_is_self': lambda *a: False}
    missing = needed - set(g.keys())
    assert not missing, f'unexpected globals in _record_verdict: {missing}'
    return types.FunctionType(rv, g)

def test_record_verdict(exe):
    fn = build_verdict_fn(exe)
    e = VerdictEngineStub()
    c = NS(openid='oid1', app_id='app1')
    fn(e, c, {'eligible': False, 'reason': 'no_staff_message', 'history_incomplete': False})
    assert len(e.settled) == 1 and e.settled[0][0] == 'invalid', e.settled
    assert e.star_q == ['oid1'], 'must queue star removal for exhausted no_staff_message'
    assert e.leak_outcomes == ['invalid'], e.leak_outcomes
    assert 'manual' not in e.bumps and e.bumps == ['invalid'], e.bumps
    assert not getattr(e, '_switch_fail_cd', None)
    e2 = VerdictEngineStub()
    c2 = NS(openid='oid2', app_id='app1')
    fn(e2, c2, {'eligible': False, 'reason': 'no_staff_message', 'history_incomplete': True})
    assert e2.settled[0][0] == 'failed' and (not e2.star_q) and (e2.leak_outcomes == ['failed']), (e2.settled, e2.leak_outcomes)
    assert 'manual' not in e2.bumps
    assert e2._switch_fail_cd.get(('oid2', 'app1'), 0) > time.time() + 1700
    e3 = VerdictEngineStub()
    fn(e3, NS(openid='oid3', app_id='app1'), {'eligible': False, 'reason': 'guidance_unavailable', 'history_incomplete': False})
    assert e3.settled[0][0] == 'failed' and e3.leak_outcomes == ['failed'] and ('manual' not in e3.bumps)
    e4 = VerdictEngineStub()
    scr = NS(perf_map={}, orders=[{'orderNo': 'ON1'}])
    c4 = NS(openid='oid4', app_id='app1', screen=scr)
    e4._store = NS(register_claim=lambda d: True)
    fn(e4, c4, {'eligible': True, 'reason': 'eligible_first_charge', 'order_no': 'ON1', 'device_no': 'D1', 'history_incomplete': False})
    assert e4.settled[0][0] == 'hit' and e4.evidence_q == ['ON1'] and (e4.submit_q == ['ON1'])
    print('[PASS] 2b _record_verdict manual 分支改造（读全去星/未读全冷却重试/AI异常冷却/eligible不变）')

def test_settle_search_failure(exe):
    co = get_method(exe, 'api_server.claim.runner.search', 'SearchMixin', '_settle_search_failure')
    g = {'claim_store': CS, 'str': str, 'int': int, 'dict': dict, 'isinstance': isinstance, 'getattr': getattr}
    fn = types.FunctionType(co, g)

    class E:

        def __init__(self, scope=''):
            self._recheck_scope = scope
            self.bumps = []
            self.settled = []
            self.leak_out = []
            self.dropped = 0
            self.bound = 0
            self.logs = []
            self.run_id = 'r'
            self._store = NS(log_event=lambda *a, **k: self.logs.append(a))

        def _bump(self, k):
            self.bumps.append(k)

        def _settle(self, c, st, rsn, det):
            self.settled.append((st, rsn))

        def _drop_search_task(self):
            self.dropped += 1

        def _note_leak_outcome(self, c, out):
            self.leak_out.append(out)

        def _bind_leak_identity(self, c, t):
            self.bound += 1
    e = E()
    t = NS(customer=NS(leak=object(), openid='', nickname='', app_id=''), opened_openid='someOtherOpenid', detail={}, keyword='kw')
    fn(e, t, 'search_no_anchor', 'none anchor')
    assert e.bound == 0 and len(e.settled) == 0 and (e.leak_out == ['failed']) and (e.bumps == ['failed']), (e.bound, e.settled, e.leak_out)
    e2 = E()
    t2 = NS(customer=NS(leak=None, openid='oidR', app_id='appR', nickname='n'), opened_openid='', detail={})
    fn(e2, t2, 'search_not_found', 'nf')
    assert e2.settled == [('failed', 'search_not_found')] and e2.leak_out == ['failed'] and (('oidR', 'appR') in e2._switch_fail_cd)
    ep = E('pickup')
    tp = NS(customer=NS(leak=None, openid='oidP', app_id='appP', nickname='n'), opened_openid='', detail={})
    fn(ep, tp, 'search_no_anchor', 'na')
    assert ep.settled == [('invalid', 'invalid_no_guidance')]
    print('[PASS] 3 _settle_search_failure 废除 manual、不绑错 openid、pickup 规则不回归')

def test_leak_candidates_cooldown(exe):
    co = get_method(exe, 'api_server.claim.runner.leak_flow', 'LeakFlowMixin', '_leak_candidates')
    now = int(time.time())
    rows = [{'order_no': 'F_COOL', 'device_no': '86000001', 'order_ms': now * 1000 - 10000, 'outcome': 'failed', 'decided_at': now - 300}, {'order_no': 'F_EXPIRED', 'device_no': '86000002', 'order_ms': now * 1000 - 20000, 'outcome': 'failed', 'decided_at': now - 7200}, {'order_no': 'F_ZERO', 'device_no': '86000003', 'order_ms': now * 1000 - 30000, 'outcome': 'failed', 'decided_at': 0}, {'order_no': 'P_DECIDED', 'device_no': '86000004', 'order_ms': now * 1000 - 40000, 'outcome': 'pending', 'decided_at': now - 100}, {'order_no': 'M_TERM', 'device_no': '86000005', 'order_ms': now * 1000 - 50000, 'outcome': 'manual', 'decided_at': now - 100}, {'order_no': 'P_NEW', 'device_no': '86000006', 'order_ms': now * 1000 - 60000, 'outcome': 'pending', 'decided_at': None}]
    outcomes = []
    store = NS(commission_rows=lambda m, outcomes=None: rows, claim_exists=lambda on: False, set_commission_outcome=lambda on, out, r: outcomes.append((on, out)), log_event=lambda *a, **k: None)
    self_obj = NS(_store=store, run_id='r374')
    cl_stub = NS(LeakOrder=lambda **kw: types.SimpleNamespace(**kw))
    g = {'claim_store': CS, 'claim_verify': NS(is_claim_window_open=lambda ms: True), 'claim_leak': cl_stub, 'str': str, 'int': int}
    fn = types.FunctionType(co, g)
    picked = fn(self_obj, '2026-12', 0)
    got = sorted((p.order_no for p in picked))
    assert got == ['F_EXPIRED', 'F_ZERO', 'P_NEW'], f'leak candidates cooldown wrong: {got}'
    print('[PASS] 4 _leak_candidates failed 冷却 1h 后真重扫（decided_at>0 也重扫）且不狂刷')

def test_judge_leak_same_customer(exe):
    co = get_method(exe, 'api_server.claim.runner.leak_flow', 'LeakFlowMixin', '_judge_leak')
    now_ms = 1798175243000

    def run_case(cust_oid='wmCust1', iccid='89860001', card_user_id='wmCust1', cur_vcode='86000022', orig_orders=None, dev_orders_map=None, minute_orders=None, perf_map=None, history_incomplete=False, leak_iccid_map=None, check_precheck=False):
        if orig_orders is None:
            orig_orders = [{'orderNo': 'OTHER_OLD', 'paidAt': '2026-12-01 00:00:00.0', 'deviceNo': '86000011', 'orderAmount': '19'}]
        dev_orders_map = dev_orders_map or {}
        captured = {}

        class FakeQcClient:

            def query_device_basic(self, q):
                return {'raw': {'device_management': {'cardRet1': {'openidCard': {'userId': card_user_id}, 'entity': {'vcode': cur_vcode, 'iccidMark': q}}}}}

        def fake_import(name, globals=None, locals=None, fromlist=(), level=0):
            if level > 0 or name == 'api_server.qicheng':
                if name in ('qicheng', 'api_server.qicheng'):
                    return types.SimpleNamespace(qicheng_client=FakeQcClient())
                ns = types.SimpleNamespace()
                for f in fromlist or ():
                    setattr(ns, f, NS(fetch_custom_orders=lambda *a, **k: [], match_order=lambda *a, **k: None))
                return ns
            return __import__(name, globals, locals, fromlist, level)

        class FakeBuiltins(dict):

            def __getitem__(self, k):
                if k == '__import__':
                    return fake_import
                return super().__getitem__(k)
        import builtins as _bi
        fb = FakeBuiltins({k: getattr(_bi, k) for k in dir(_bi)})

        class Store:

            def __init__(self):
                self.queries = []
                self.settles = []
                self.outcomes = []
                self.events = []

            def _connect(self):

                class Ctx:

                    def __enter__(s):
                        return s

                    def __exit__(s, *a):
                        return False

                    def execute(s, sql, params):
                        return NS(fetchall=lambda: [])
                return Ctx()

            def put_device_query(self, dev, payload):
                self.queries.append(dev)

            def log_event(self, *a, **k):
                self.events.append(a)
        store = Store()
        cs_leak = NS(BUCKET_REGISTERED='registered', PRECHECK_AFTER_ORDER='after_order', PRECHECK_NO_STAFF_MESSAGE='no_staff_message', conversation_precheck=lambda rows, sid, oms: {'result': 'proceed'}, COMMISSION_MANUAL='manual', COMMISSION_FAILED='failed', COMMISSION_SKIPPED='skipped')

        def fake_fetch_orders(dev, log=None):
            if dev == '86000011':
                return orig_orders
            return dev_orders_map.get(dev, minute_orders if dev == cur_vcode and minute_orders is not None else [])

        def fake_perf_map(order_nos, log=None):
            pm = perf_map or {}
            return {on: pm[on] for on in order_nos if on in pm}
        cv_stub = NS(staff_messages=lambda rows, sid: [], format_order_time_ms=lambda ms: '2026-12-25 13:07:23', parse_order_time_ms=lambda s: now_ms, is_claim_window_open=lambda ms, now_ms=None: True, registration_status=lambda pm, on: (pm.get(on) or {}).get('applicationStatus'), judge_customer=lambda orders, pm, rows, sid: {'eligible': True, 'reason': 'eligible_first_charge', 'order_no': orders[0]['orderNo'], 'device_no': orders[0].get('deviceNo')} if orders else {'eligible': False, 'reason': 'no_order'}, REASON_ALREADY_REGISTERED='already_registered', REASON_INVALID_AFTER_ORDER='invalid_after_order', REASON_NO_STAFF_MESSAGE='no_staff_message')
        g = {'__builtins__': fb, 'claim_leak': cs_leak, 'claim_verify': cv_stub, 'claim_store': CS, 'claim_screen': NS(fetch_orders=fake_fetch_orders, fetch_performance_map=fake_perf_map, DeviceScreenResult=lambda **kw: NS(**kw, to_payload=lambda: {'device_no': kw.get('device_no')}), DECISION_AVAILABLE='available'), 'str': str, 'len': len, 'int': int, 'float': float, 'bool': bool, 'isinstance': isinstance, 'getattr': getattr, 'next': next, 'dict': dict, 'list': list, 'set': set}
        fn = types.FunctionType(co, g)
        self_obj = NS(_store=store, run_id='r_leak', staff_id='810081292', _log=lambda *a: None, _source='commission', _leak_iccid_map=leak_iccid_map if leak_iccid_map is not None else {'LEAK_ONO': iccid} if iccid else {})
        verdicts = []
        self_obj._bump = lambda k: captured.setdefault('bumps', []).append(k)
        self_obj._settle = lambda c, st, rsn, det: store.settles.append((st, rsn, det))
        self_obj._note_leak_outcome = lambda c, out: store.outcomes.append(out)
        self_obj._record_verdict = lambda c, v: verdicts.append(v)
        cust = NS(openid=cust_oid, app_id='app1', device_nos=['86000011'], nickname='cust', screen=None, history_incomplete=history_incomplete, leak=NS(order_no='LEAK_ONO', device_no='86000011', order_ms=now_ms, bucket='available', record=None, order_money=12.8, commission_amount=0.5))
        fn(self_obj, cust, [{'content': 'hi', 'mine': True}])
        return (store, verdicts, captured, cust)
    new_o = {'orderNo': 'LEAK_ONO', 'paidAt': '2026-12-25 13:07:23.0', 'deviceNo': '86000022', 'orderAmount': '12.8', 'submit': {'payMethod': '微信支付'}}
    st, vs, cap, cust = run_case(dev_orders_map={'86000022': [new_o]})
    assert len(vs) == 1 and vs[0]['order_no'] == 'LEAK_ONO' and (vs[0]['device_no'] == '86000022'), (vs, st.settles)
    assert cust.screen.device_no == '86000022', 'must switch screen device_no to new device'
    assert '86000022' in st.queries, 'cache must be written under real device_no'
    assert not st.outcomes, 'normal verdict path writes outcome via _record_verdict (mocked)'
    wrong_o = {'orderNo': 'DIFFERENT_ONO', 'paidAt': '2026-12-25 13:07:23.0', 'deviceNo': '86000022', 'orderAmount': '12.8', 'submit': {'payMethod': '微信支付'}}
    st2, vs2, cap2, _ = run_case(card_user_id='wmSOMEONE_ELSE', cur_vcode='86000033', dev_orders_map={'86000033': [wrong_o]}, minute_orders=[wrong_o])
    assert len(vs2) == 0, f'must NOT cross customer to claim different order: {vs2}'
    assert st2.settles and st2.settles[0][0] == 'skipped' and (st2.settles[0][1] == 'leak_order_missing'), st2.settles
    assert st2.outcomes == ['skipped'] and 'manual' not in cap2.get('bumps', []), (st2.outcomes, cap2)
    st3, vs3, _, cust3 = run_case(minute_orders=[wrong_o], perf_map={})
    assert len(vs3) == 1 and vs3[0]['order_no'] == 'DIFFERENT_ONO' and (vs3[0]['device_no'] == '86000022'), (vs3, st3.settles)
    assert st3.settles == [], f'should proceed to judge not settle skipped: {st3.settles}'
    wrong_o2 = dict(wrong_o, orderNo='DIFFERENT_TWO')
    st4, vs4, _, _ = run_case(minute_orders=[wrong_o, wrong_o2])
    assert len(vs4) == 0 and st4.settles[0][0] == 'skipped' and (st4.outcomes == ['skipped']), (vs4, st4.settles)
    bal_o = dict(wrong_o, orderNo='BAL_ONE', submit={'payMethod': '余额支付'})
    st5, vs5, _, _ = run_case(minute_orders=[bal_o])
    assert len(vs5) == 0 and st5.settles[0][0] == 'skipped', st5.settles
    print('[PASS] 5a _judge_leak 同客户切设备精确定位、跨客户硬闸、唯一同分钟同额兜底、多笔不猜、余额支付拦截')
    return (co, run_case)

def test_submit_loop(exe):
    co_sc = get_method(exe, 'api_server.claim.runner.submit', 'SubmitMixin', '_submit_claim')
    co_sp = get_method(exe, 'api_server.claim.runner.submit', 'SubmitMixin', '_submit_pending')
    state = {'perf_map': {}, 'submit_results': [], 'perf_calls': [], 'shot_calls': []}

    def fetch_pm(order_nos, log=None):
        state['perf_calls'].append(list(order_nos))
        return state['perf_map']

    def submit_perf(payload, log=None):
        state['submit_results'].append(payload)
        return state.get('next_submit_ret', {'ok': True})
    g_common = {'str': str, 'int': int, 'float': float, 'bool': bool, 'isinstance': isinstance, 'Exception': Exception, 'LookupError': LookupError, 'getattr': getattr, 'next': next, 'len': len, 'set': set, 'dict': dict, 'constants': CONST_NS, 'claim_store': CS, 'claim_verify': NS(PERFORMANCE_MODE_DOUBLE='double', registration_status=lambda pm, on: (pm.get(on) or {}).get('applicationStatus'), parse_order_time_ms=lambda s: 1798000000000, is_claim_window_open=lambda ms: True, REASON_MONTH_CLOSED='month_closed'), 'claim_screen': NS(registration_fact_age_seconds=lambda d, s: 0, SUBMIT_RECHECK_MAX_AGE_SECONDS=300, fetch_performance_map=fetch_pm, screen_device=lambda d, store=None, log=None, use_cache=True: NS(orders=[{'orderNo': 'O1', 'deviceNo': d, 'paidAt': '2026-12-20 10:00:00', 'submit': {'payMethod': '微信支付'}}])), 'claim_manual': NS(submit_performance=submit_perf, is_duplicate_rejection=lambda r: False, build_automation_payload=lambda s, on, du, log=None, performance_mode='single': {'orderNo': on, 'mode': performance_mode}, DUPLICATE_REJECT_MARKER='dup'), '_row_performance_mode': lambda r: (r.get('basis') or {}).get('performance_mode', 'single'), '_registrant_is_self': lambda r: (r or {}).get('staff') == 'me', '_double_registrant_is_self': lambda r: (r or {}).get('double') == 'me', '_registration_fields': lambda r, on: {}}
    for co in (co_sc, co_sp):
        need = set((i.argval for i in dis.get_instructions(co) if i.opname == 'LOAD_GLOBAL'))
        miss = need - set(g_common.keys())
        assert not miss, f'missing globals in submit funcs: {miss}'
    fn_sc = types.FunctionType(co_sc, g_common)

    class Store:

        def __init__(self):
            self.rows = {}
            self.submit_results = {}
            self.review_states = {}
            self.cust_status = {}
            self.events = []
            self.star_marks = []
            self.conn_rows = []

        def claim_row(self, on):
            r = self.rows.get(on)
            if r is None:
                return None
            r = dict(r)
            r['submit_result'] = self.submit_results.get(on)
            r['review_state'] = self.review_states.get(on, r.get('review_state'))
            return r

        def set_claim_review_state(self, on, st):
            self.review_states[on] = st

        def record_submit_result(self, on, res, st):
            self.submit_results[on] = res
            self.review_states[on] = st

        def set_customer_status(self, oid, aid, st):
            self.cust_status[oid, aid] = st

        def customer_status(self, oid, aid):
            return self.cust_status.get((oid, aid))

        def mark_star_pending(self, oid, aid):
            self.star_marks.append((oid, aid))

        def evidence_data_url(self, on):
            return 'data:image/png;base64,AAAA'

        def log_event(self, *a, **k):
            self.events.append(a)

        def _connect(self):
            outer = self

            class Ctx:

                def __enter__(s):
                    return s

                def __exit__(s, *a):
                    return False

                def execute(s, sql, params=()):
                    rows = []
                    for on, r in outer.rows.items():
                        if r.get('review_state') == 'listed' and r.get('screenshot_path') in (None, '') and (on not in outer.submit_results):
                            rows.append({'order_no': on, 'openid': r.get('openid'), 'app_id': r.get('app_id')})
                    return NS(fetchall=lambda: rows)
            return Ctx()

    class Eng:

        def __init__(self):
            self._store = Store()
            self._submit_queue = []
            self._evidence_queue = []
            self._current_evidence = None
            self.mode = 'register'
            self.run_id = 'r_sub'
            self.finished_claims = []
            self.logs = []
            self._log = lambda *a: None
            self.bumps = []
            self.star_queued = []

        def _bump(self, k):
            self.bumps.append(k)

        def _evidence_pending(self, on):
            return on in self._evidence_queue or (self._current_evidence is not None and self._current_evidence.order_no == on)

        def _enqueue_evidence(self, on):
            if on and on not in self._evidence_queue:
                self._evidence_queue.append(on)

        def _finish_submit(self, row, review_state, reason, customer_status, error='', extra=None, detail_log=''):
            on = row['order_no']
            self._store.record_submit_result(on, {'review_state': review_state, 'error': error, **(extra or {})}, review_state)
            if customer_status:
                self._store.set_customer_status(row.get('openid', ''), row.get('app_id', ''), customer_status)
            self.finished_claims.append((on, review_state, customer_status, reason))

        def _submit_claim(self, row):
            return fn_sc(self, row)

        def _recheck_double(self, row, order_no, record):
            return False

        def _registration_owner(self, order_no):
            return {}

        def _enqueue_registered_star(self, row):
            self.star_queued.append(row['order_no'])
    e = Eng()
    e._store.rows['BAL1'] = {'order_no': 'BAL1', 'device_no': 'D_BAL', 'openid': 'ob1', 'app_id': 'a1', 'screenshot_path': 'p.png', 'basis': {}}
    g_common['claim_screen'] = NS(registration_fact_age_seconds=lambda d, s: 0, SUBMIT_RECHECK_MAX_AGE_SECONDS=300, fetch_performance_map=fetch_pm, screen_device=lambda d, store=None, log=None, use_cache=True: NS(orders=[{'orderNo': 'BAL1', 'deviceNo': 'D_BAL', 'paidAt': '2026-12-20 10:00:00', 'submit': {'payMethod': '余额支付'}}]))
    fn_sc(e, e._store.claim_row('BAL1'))
    assert e.finished_claims and e.finished_claims[-1][2] == 'skipped' and (e.finished_claims[-1][3] == 'balance_pay_forbidden'), e.finished_claims
    assert e._store.star_marks == [('ob1', 'a1')] and (not getattr(e, '_submit_cd374', None))
    g_common['claim_screen'] = NS(registration_fact_age_seconds=lambda d, s: 0, SUBMIT_RECHECK_MAX_AGE_SECONDS=300, fetch_performance_map=fetch_pm, screen_device=lambda d, store=None, log=None, use_cache=True: NS(orders=[{'orderNo': 'O1', 'deviceNo': d, 'paidAt': '2026-12-20 10:00:00', 'submit': {'payMethod': '微信支付'}}]))
    e2 = Eng()
    e2._store.rows['O1'] = {'order_no': 'O1', 'device_no': 'D1', 'openid': 'o1', 'app_id': 'a1', 'screenshot_path': 'p1.png', 'review_state': 'listed', 'basis': {}}
    e2._submit_queue = ['O1']
    state['next_submit_ret'] = {'ok': False, 'error': 'Internal Server Error', 'http_status': 500}
    fn_sp = types.FunctionType(co_sp, g_common)
    fn_sp(e2)
    assert e2._submit_queue == ['O1'], f'retry order must stay in queue: {e2._submit_queue}'
    assert 'O1' in e2._submit_cd374 and 'O1' in e2._force_recheck374
    assert e2.finished_claims == [] and e2._store.submit_results.get('O1') is None, 'must not write terminal submit_result for transient retry'
    assert len(state['submit_results']) == 1
    fn_sp(e2)
    assert len(state['submit_results']) == 1, 'cooling order must not submit again'
    e2._submit_cd374['O1'] = time.time() - 1
    state['perf_map'] = {'O1': {'applicationStatus': 'approved', 'staff': 'me'}}
    state['perf_calls'].clear()
    fn_sp(e2)
    assert state['perf_calls'], 'must recheck ERP before retry submit'
    assert len(state['submit_results']) == 1, 'ERP already registered by self -> must NOT submit again!'
    assert e2._store.review_states.get('O1') == 'registered' and e2._submit_queue == [], (e2._store.review_states, e2._submit_queue)
    e3 = Eng()
    e3._store.rows['L_DONE'] = {'order_no': 'L_DONE', 'device_no': 'D', 'openid': 'od', 'app_id': 'a', 'screenshot_path': None, 'review_state': 'listed', 'basis': {}}
    e3._store.cust_status['od', 'a'] = 'done'
    e3._store.rows['L_INV'] = {'order_no': 'L_INV', 'device_no': 'D', 'openid': 'oi', 'app_id': 'a', 'screenshot_path': None, 'review_state': 'listed', 'basis': {}}
    e3._store.cust_status['oi', 'a'] = 'invalid'
    e3._store.rows['L_HIT'] = {'order_no': 'L_HIT', 'device_no': 'D', 'openid': 'oh', 'app_id': 'a', 'screenshot_path': None, 'review_state': 'listed', 'basis': {}}
    e3._store.cust_status['oh', 'a'] = 'hit'
    fn_sp(e3)
    assert e3._store.review_states.get('L_DONE') == 'registered', e3._store.review_states
    assert e3._store.review_states.get('L_INV') == 'invalid', e3._store.review_states
    assert 'L_HIT' in e3._evidence_queue and 'L_HIT' in e3._submit_queue, (e3._evidence_queue, e3._submit_queue)
    assert 'manual' not in e3.bumps
    print('[PASS] 6 _submit_claim/_submit_pending 余额支付排除、临时失败冷却重试先查ERP、断链无图 listed 自愈')

def test_judge_leak_perf_registered(exe):
    co = get_method(exe, 'api_server.claim.runner.leak_flow', 'LeakFlowMixin', '_judge_leak')
    now_ms = 1798175243000
    o = {'orderNo': 'NEW_ON', 'paidAt': '2026-12-25 13:07:23.0', 'deviceNo': '86000022', 'orderAmount': '12.8', 'submit': {'payMethod': '微信支付'}}

    class QC:

        def query_device_basic(self, q):
            return {'raw': {'device_management': {'cardRet1': {'openidCard': {'userId': 'wmC'}, 'entity': {'vcode': '86000022'}}}}}
    import builtins as _bi

    class FB(dict):

        def __getitem__(self, k):
            if k == '__import__':

                def _imp(n, g=None, l=None, f=(), lv=0):
                    if lv > 0 or n == 'api_server.qicheng':
                        if n in ('qicheng', 'api_server.qicheng'):
                            return types.SimpleNamespace(qicheng_client=QC())
                        ns = types.SimpleNamespace()
                        for k in f or ():
                            setattr(ns, k, NS())
                        return ns
                    return __import__(n, g, l, f, lv)
                return _imp
            return super().__getitem__(k)
    settles, outcomes = ([], [])
    store = NS(_connect=lambda: NS(__enter__=lambda s: s, __exit__=lambda s, *a: False, execute=lambda *a: NS(fetchall=lambda: [])), put_device_query=lambda *a: None, log_event=lambda *a, **k: None)

    class ConnCtx:

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def execute(self, sql, params=()):
            return NS(fetchall=lambda: [])
    store._connect = lambda: ConnCtx()
    cv = NS(staff_messages=lambda r, s: [], format_order_time_ms=lambda ms: '2026-12-25 13:07:23', parse_order_time_ms=lambda s: now_ms, is_claim_window_open=lambda ms, now_ms=None: True, registration_status=lambda pm, on: 'approved', judge_customer=lambda *a: (_ for _ in ()).throw(AssertionError('must not judge already-registered fallback')), REASON_ALREADY_REGISTERED='already_registered', REASON_INVALID_AFTER_ORDER='invalid_after_order', REASON_NO_STAFF_MESSAGE='no_staff_message')
    g = {'__builtins__': FB({k: getattr(_bi, k) for k in dir(_bi)}), 'claim_leak': NS(BUCKET_REGISTERED='registered', PRECHECK_AFTER_ORDER='after_order', PRECHECK_NO_STAFF_MESSAGE='no_staff_message', conversation_precheck=lambda *a: {'result': 'proceed'}, COMMISSION_SKIPPED='skipped'), 'claim_verify': cv, 'claim_store': CS, 'claim_screen': NS(fetch_orders=lambda d, log=None: [] if d == '86000011' else [o], fetch_performance_map=lambda ons, log=None: {'NEW_ON': {'applicationStatus': 'approved'}}, DeviceScreenResult=lambda **kw: NS(**kw), DECISION_AVAILABLE='available'), 'str': str, 'int': int, 'float': float, 'bool': bool, 'isinstance': isinstance, 'getattr': getattr, 'next': next, 'len': len, 'dict': dict}
    fn = types.FunctionType(co, g)
    self_obj = NS(_store=store, run_id='r', staff_id='1', _log=lambda *a: None, _source='commission', _leak_iccid_map={'LEAK_ONO': '8986'}, _bump=lambda k: None, _settle=lambda c, st, r, d: settles.append(st), _note_leak_outcome=lambda c, out: outcomes.append(out), _record_verdict=lambda c, v: None)
    cust = NS(openid='wmC', app_id='a', device_nos=['86000011'], screen=None, leak=NS(order_no='LEAK_ONO', device_no='86000011', order_ms=now_ms, bucket='available', record=None, order_money=12.8, commission_amount=0.5))
    fn(self_obj, cust, [])
    assert settles == ['skipped'] and outcomes == ['skipped'], (settles, outcomes)
    print('[PASS] 5b 同卡兜底候选已登记（ERP 已 approved）拒绝选用并自动 skipped')

def test_judge_leak_precheck_incomplete(exe):
    co = get_method(exe, 'api_server.claim.runner.leak_flow', 'LeakFlowMixin', '_judge_leak')
    got = []
    g = {'claim_leak': NS(BUCKET_REGISTERED='registered', PRECHECK_AFTER_ORDER='after_order', PRECHECK_NO_STAFF_MESSAGE='no_staff_message', conversation_precheck=lambda *a: {'result': 'no_staff_message'}), 'claim_verify': NS(staff_messages=lambda r, s: [], format_order_time_ms=lambda ms: '2026-12-25 13:07:23', REASON_NO_STAFF_MESSAGE='no_staff_message'), 'claim_store': CS, 'str': str, 'len': len, 'bool': bool, 'getattr': getattr}
    fn = types.FunctionType(co, g)
    self_obj = NS(_record_verdict=lambda c, v: got.append(v), staff_id='1')
    cust = NS(openid='wmC', history_incomplete=True, leak=NS(order_no='O', device_no='D', order_ms=1, bucket='available'))
    fn(self_obj, cust, [])
    assert len(got) == 1 and got[0].get('history_incomplete') is True, got
    print('[PASS] 5c 捡漏 precheck no_staff_message 透传 history_incomplete=True（交给 _record_verdict 落 failed 冷却重试）')

def test_resolve_customer_double_probe(exe):
    co = get_method(exe, 'api_server.claim.runner.collect', 'CollectMixin', '_resolve_customer')
    scr_cls = NS(DECISION_AVAILABLE='available', DECISION_ERROR='error', DECISION_NO_ORDER='no_order', DECISION_CLOSED='closed', DECISION_REGISTERED='registered', DeviceScreenResult=lambda **kw: NS(**kw, to_payload=lambda: dict(kw)))
    cv_ns = NS(is_double_claim_target=lambda r: (r or {}).get('approvedPrimaryDepartmentName') == '抖店', existing_double_staff=lambda r: (r or {}).get('doubleStaffName'), parse_order_time_ms=lambda s: 1798000000000, is_claim_window_open=lambda ms: True, REASON_ALREADY_REGISTERED='already_registered', REASON_MONTH_CLOSED='month_closed', REASON_ORDER_EXPIRED='order_before_cutoff', REASON_REGISTERED_BY_SELF='registered_by_self', REASON_RENEWAL_WAITING='renewal_waiting', is_orderless_stale=lambda ms: False, REASON_INVALID_NO_ORDER_TIMEOUT='invalid_no_order_timeout', REASON_NO_ORDER_WAITING='no_order_waiting', ORDERLESS_INVALID_DAYS=3)
    g = {'next': next, 'list': list, 'str': str, 'int': int, 'getattr': getattr, 'claim_screen': scr_cls, 'claim_store': CS, 'claim_verify': cv_ns, 'constants': CONST_NS, '_registration_detail': lambda f: {'registered_status': 'approved'}, '_registration_is_self': lambda pm: False}
    fn = types.FunctionType(co, g)

    def run(items):
        cust = NS(openid='oidD', app_id='app1', device_nos=['86001'], nickname='c', last_chat_ms=1)
        eng = NS(_recheck_scope='', _awaiting_messages=[], run_id='r', _start_search=lambda c, p, d: None, _bump=lambda k: eng_bumps.append(k), _settle=lambda c, st, rsn, det: settles.append((st, rsn)), _queue_star=lambda c: None, _settle_renewal_expiry=lambda *a: None, _store=NS(set_customer_status=lambda *a: None, log_event=lambda *a, **k: None))
        eng_bumps = []
        settles = []
        fn(eng, cust, items)
        return (eng, cust, eng_bumps, settles)
    dbl_rec = {'applicationStatus': 'approved', 'approvedPrimaryDepartmentName': '抖店', 'doubleStaffName': None}
    o1 = {'orderNo': 'DBL_O1', 'deviceNo': '86001', 'paidAt': '2026-12-20 10:00:00', 'submit': {'payMethod': '微信支付'}}
    it = NS(decision='registered', device_no='86001', perf_map={'DBL_O1': dbl_rec}, orders=[o1], error='')
    eng, cust, bumps, settles = run([it])
    assert settles == [] and eng._awaiting_messages == [cust], (settles, eng._awaiting_messages)
    assert cust.screen.orders == [o1] and cust.screen.device_no == '86001' and (cust.device_nos == ['86001'])
    pm = cust.screen.perf_map
    rec = pm['DBL_O1']
    assert cv_ns.is_double_claim_target(rec) and (not cv_ns.existing_double_staff(rec)) and rec['applicationStatus']
    import importlib.util
    pyz_c, toc_c = (None, None)
    raw = open(exe, 'rb').read()
    cp, ps, pl, to, tl, pyver, pylib, entries = v5.parse_exe(raw)
    pe = next((e for e in entries if e['name'] == 'PYZ.pyz'))
    pyz_b = raw[ps + pe['off']:ps + pe['off'] + pe['clen']]
    toc_c = dict(marshal.loads(pyz_b[struct.unpack('!i', pyz_b[8:12])[0]:]))
    t_, mp_, ml_ = toc_c['api_server.claim.claim_verify']
    b_ = zlib.decompress(pyz_b[mp_:mp_ + ml_])
    co_cv_mod = marshal.loads(b_[16 if b_[:4] == bytes.fromhex('cb0d0d0a') else 0:])
    ns_cv = {'__name__': 'api_server.claim.claim_verify', '__package__': 'api_server.claim', '__builtins__': __builtins__}
    exec(co_cv_mod, ns_cv)
    oms = ns_cv['parse_order_time_ms']('2026-12-20 10:00:00')
    now_ms_real = oms + 1000
    staff_msg = {'FromUserName': '810081292', 'MsgId': 'm_dbl1', 'create_time_msec': oms - 60000, 'MsgType': 'text', 'content': '套餐到期重新订购即可'}
    pm_real = {'DBL_O1': dict(dbl_rec, orderNo='DBL_O1')}
    v_jc = ns_cv['judge_customer'](cust.screen.orders, cust.screen.perf_map, [staff_msg], '810081292', now_ms_real)
    assert v_jc.get('eligible') is True and v_jc.get('double_claim') is True, f'real judge_customer double_claim expected: {v_jc}'
    dbl_used = dict(dbl_rec, doubleStaffName='张三')
    it2 = NS(decision='registered', device_no='86001', perf_map={'DBL_O2': dbl_used}, orders=[dict(o1, orderNo='DBL_O2')], error='')
    eng2, cust2, bumps2, settles2 = run([it2])
    assert settles2 and settles2[0] == ('skipped', 'already_registered') and ('disputable' in bumps2), (settles2, bumps2)
    it3 = NS(decision='registered', device_no='86001', perf_map={'O3': {'applicationStatus': 'approved', 'approvedPrimaryDepartmentName': '芝麻'}}, orders=[dict(o1, orderNo='O3')], error='')
    eng3, cust3, bumps3, settles3 = run([it3])
    assert settles3 and settles3[0] == ('skipped', 'already_registered') and ('disputable' in bumps3)
    print('[PASS] 7 _resolve_customer 抖店双记空位放行进入归属/引导判定，双记已占/非抖店维持原跳过')

def test_history_incomplete_chain(exe):
    mco_col = load_mod_code(exe, 'api_server.claim.runner.collect')
    cls = next((k for k in mco_col.co_consts if isinstance(k, types.CodeType) and k.co_name == 'CollectMixin'))
    co_on = next((k for k in cls.co_consts if isinstance(k, types.CodeType) and k.co_name == '_on_messages'))
    co_jm = next((k for k in cls.co_consts if isinstance(k, types.CodeType) and k.co_name == '_judge_messages'))
    co_rv = find_direct_or_nested(load_mod_code(exe, 'api_server.claim.runner.verdict'), '_record_verdict')
    for hist_complete, expected_status, expect_unstar in [(False, 'failed', True), (True, 'invalid', False)]:
        e = VerdictEngineStub()
        e._current_customer = None
        e.staff_id = '810081292'
        e._current_stage = ''
        e.pop_calls = 0
        e._pop_awaiting = lambda: setattr(e, 'pop_calls', e.pop_calls + 1)
        cust = NS(openid='oidE2E', app_id='app1', orderless=False, screen=NS(orders=[{'orderNo': 'ON_E2E', 'paidAt': '2026-12-20 10:00:00'}], perf_map={}))
        e._current_customer = cust
        cv_real = NS(staff_messages=lambda rows, sid: [], judge_customer=lambda orders, pm, rows, sid: {'eligible': False, 'reason': 'no_staff_message', 'order_no': 'ON_E2E'}, judge_orderless=lambda rows, sid: {'eligible': False, 'reason': 'no_order_waiting'}, build_evidence=lambda v: {'reason': v.get('reason')}, **{k: getattr(CV_REASONS, k) for k in vars(CV_REASONS)})
        g_col = {'str': str, 'isinstance': isinstance, 'getattr': getattr, 'bool': bool, 'claim_store': CS, 'claim_verify': cv_real}
        fn_on = types.FunctionType(co_on, g_col)
        needed = set((i.argval for i in dis.get_instructions(co_rv) if i.opname == 'LOAD_GLOBAL'))
        g_rv = {'str': str, 'dict': dict, 'list': list, 'getattr': getattr, 'int': int, 'all': all, 'next': next, 'Exception': Exception, 'max': max, 'float': float, 'isinstance': isinstance, 'bool': bool, 'any': any, 'set': set, 'claim_verify': cv_real, 'claim_store': CS, 'constants': CONST_NS, 'jev': NS({'judge_guidance': lambda *a, **k: {'available': True, 'guided': False}}), 'claim_cloud': NS({'machine_id': lambda: 'm1'}), 'claim_ingest': NS({'prewarm': lambda *a, **k: None}), 'claim_leak': NS({'outcome_for_settlement': lambda s, r: ''}), '_registration_fields': lambda *a, **k: {}, '_double_registrant_is_self': lambda *a: False, '_registrant_is_self': lambda *a: False}
        assert not needed - set(g_rv.keys())
        fn_rv = types.FunctionType(co_rv, g_rv)
        e._record_verdict = lambda c, v: fn_rv(e, c, v)
        fn_jm = types.FunctionType(co_jm, {**g_col, 'claim_verify': cv_real})
        e._judge_messages = lambda c, rows: fn_jm(e, c, rows)
        fn_on(e, True, {'staff_id': '810081292', 'messages': [{'content': '客户自己说的', 'FromUserName': 'customer', 'create_time_msec': 1798000000000}], 'history_complete': hist_complete}, '')
        assert len(e.settled) == 1 and e.settled[0][0] == expected_status, (hist_complete, e.settled)
        assert (len(e.star_q) == 0) == expect_unstar, (hist_complete, e.star_q)
        assert 'manual' not in e.bumps
    print('[PASS] 8 history_complete 端到端真实字节码传递：未读全落 failed 冷却不去星；读全确认无本人消息落 invalid 自动去星')

def run_suite(exe_path=None):
    exe = exe_path or EXE_374
    test_eligible_orders(exe)
    test_outcome_never_manual(exe)
    test_record_verdict(exe)
    test_settle_search_failure(exe)
    test_leak_candidates_cooldown(exe)
    test_judge_leak_same_customer(exe)
    test_judge_leak_perf_registered(exe)
    test_judge_leak_precheck_incomplete(exe)
    test_submit_loop(exe)
    test_resolve_customer_double_probe(exe)
    test_history_incomplete_chain(exe)
    return 11
if __name__ == '__main__':
    n = run_suite()
    print(f'=== 1.1.374 no-manual BYTECODE SUITE PASSED: {n} groups ===')
