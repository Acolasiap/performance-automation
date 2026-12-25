# -*- coding: utf-8 -*-
"""1.1.366 pyrt 规则单测：全部离线 mock，不连生产数据库/上游/热更。"""
import contextlib
import datetime
import os
import sys
import threading
import types
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pyrt_patch_core as core

PYRT = os.environ.get('KFP_PYRT_366', r'D:/upgrade_343/out/zhima-pyrt-366.exe')


def load_code(pyrt_path, mod_name, fn_name):
    with open(pyrt_path, 'rb') as f:
        data = f.read()
    cp, ps, pl, to, tl, pyver, pylib, entries = core.parse_exe(data)
    pe = next(e for e in entries if e['name'] == 'PYZ.pyz')
    pyz = data[ps + pe['off']:ps + pe['off'] + pe['clen']]
    m4, toc, td = core.parse_pyz_toc(pyz)
    co = core.load_module_code(pyz, td, mod_name, m4)
    return core.find_code(co, fn_name)


class Obj:
    def __init__(self, **kw):
        self.__dict__.update(kw)


def parse_ms(v):
    if not v:
        return None
    s = str(v)[:19]
    return int(datetime.datetime.strptime(s, '%Y-%m-%d %H:%M:%S').timestamp() * 1000)


def make_verify_ns():
    ns = types.SimpleNamespace(
        REASON_ELIGIBLE_GUIDED='eligible_guided',
        REASON_INVALID_NO_GUIDANCE='invalid_no_guidance',
        REASON_GUIDANCE_UNAVAILABLE='guidance_unavailable',
        REASON_NO_STAFF_MESSAGE='no_staff_message',
        REASON_NO_ORDER_WAITING='no_order_waiting',
        REASON_INVALID_NO_ORDER_TIMEOUT='invalid_no_order_timeout',
        REASON_INVALID_AFTER_ORDER='invalid_after_order',
        REASON_ALREADY_REGISTERED='already_registered',
        REASON_DOUBLE_REGISTERED='double_registered',
        REASON_REGISTERED_BY_SELF='registered_by_self',
        PERFORMANCE_MODE_DOUBLE='double',
        parse_order_time_ms=parse_ms,
        build_evidence=lambda v=None, order=None, *a, **k: {'reason': v.get('reason'), 'anchor_msg_id': v.get('anchor_msg_id'), 'performance_mode': 'double' if v.get('double_claim') else 'single'},
        is_double_claim_target=lambda r: False,
        registration_status=lambda m, o: None,
        existing_double_staff=lambda r: '',
    )
    return ns


class DummyStore:
    def __init__(self):
        self.registered = []

    def __getattr__(self, name):
        if name == 'register_claim':
            def rc(*a, **k):
                self.registered.append(a[0] if a else k.get('order_no'))
                return True
            return rc
        return lambda *a, **k: None


class FakeEngineSelf:
    def __init__(self, source='star'):
        self._source = source
        self._store = DummyStore()
        self._queue_star_calls = []
        self.bumped = []
        self.enqueued_ev = []
        self.enqueued_sub = []
        self.settled = []

    def _bump(self, k, n=1):
        self.bumped.append(k)

    def _enqueue_evidence(self, order_no):
        self.enqueued_ev.append(order_no)

    def _enqueue_submit(self, *a, **k):
        self.enqueued_sub.append(a)

    def _settle(self, *a, **k):
        self.settled.append(a)

    def _note_leak_outcome(self, *a, **k):
        pass

    def _queue_star(self, *a, **k):
        self._queue_star_calls.append(a)


class TestFirstChargeGuidance366(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        co = load_code(PYRT, 'api_server.claim.runner.verdict', '_record_verdict')
        cls.jev_calls = []

        def judge_guidance(cands):
            cls.jev_calls.append(cands)
            return {'available': True, 'guided': False, 'probability': 0.1, 'msg_id': '', 'error': 'mock_noul'}

        cls.g = {
            'str': str, 'getattr': getattr, 'list': list, 'next': next, 'all': all, 'int': int, 'dict': dict, 'Exception': Exception,
            'claim_verify': make_verify_ns(),
            'claim_store': types.SimpleNamespace(
                CUSTOMER_HIT='hit', CUSTOMER_MANUAL='manual', CUSTOMER_WAITING='waiting',
                CUSTOMER_INVALID='invalid', CUSTOMER_DONE='done', CUSTOMER_SKIPPED='skipped',
            ),
            'constants': types.SimpleNamespace(REVIEW_DOUBLE_REGISTERED='double_registered'),
            'jev': types.SimpleNamespace(judge_guidance=judge_guidance),
            'claim_cloud': types.SimpleNamespace(machine_id=lambda: 'test-mac'),
            'claim_ingest': types.SimpleNamespace(prewarm=lambda *a, **k: None),
            'claim_leak': types.SimpleNamespace(outcome_for_settlement=lambda *a, **k: ''),
            '_registration_fields': lambda *a, **k: {},
            '_registrant_is_self': lambda *a, **k: False,
        }
        cls.fn = types.FunctionType(co, cls.g)

    def setUp(self):
        type(self).jev_calls.clear()

    def run_verdict(self, verdict):
        s = FakeEngineSelf()
        scr = Obj(orders=[{'orderNo': verdict.get('order_no'), 'paidAt': verdict.get('order_time'), 'rechargeType': verdict.get('first_charge')}], perf_map={})
        scr.get = lambda k, d=None: getattr(scr, k, d)
        cust = Obj(openid='OID_TEST.629611', app_id='507002', nickname='测试', screen=scr)
        type(self).fn(s, cust, verdict)
        return verdict, s

    def test_first_charge_with_confirmed_guide_prefers_guide_anchor(self):
        v = {
            'eligible': True, 'guidance_required': False, 'reason': 'eligible_first_charge',
            'order_no': 'O_FC_G', 'order_time': '2026-12-07 00:15:25', 'first_charge': '1',
            'anchor_msg_id': 'TXT_DEV_ANCHOR', 'anchor_delta_ms': 89160,
            'guide_candidates': [
                {'msg_id': 'G_OLD', 'time': parse_ms('2026-12-06 23:00:00'), 'content': '套餐到期了重新订购套餐就可以使用'},
                {'msg_id': 'TXT_DEV', 'time': parse_ms('2026-12-07 00:13:55'), 'content': '您好亲亲，麻烦您打字发一下设备号（冲值号）给我哦'},
            ],
            'performance_mode': 'single',
        }
        out, s = self.run_verdict(v)
        self.assertTrue(out['eligible'])
        self.assertEqual(out['reason'], 'eligible_guided')
        self.assertEqual(out['anchor_msg_id'], 'G_OLD', '锚点应替换为确认引导消息而非发设备号')
        self.assertFalse(out['guidance_required'])
        # anchor_delta_ms 与引导消息时间一致（order 00:15:25 - guide 23:00:00）
        self.assertEqual(out['anchor_delta_ms'], parse_ms('2026-12-07 00:15:25') - parse_ms('2026-12-06 23:00:00'))
        self.assertEqual(out['performance_mode'], 'single', '归属模式 performance_mode 不得被改变')
        self.assertEqual(self.jev_calls, [], '确定性引导已命中时不应再走 Noul')

    def test_first_charge_without_guide_keeps_fallback_and_not_invalid(self):
        real_msgs = [
            {'msg_id': 'AUTO', 'time': parse_ms('2026-12-07 00:13:55'), 'content': '亲～晚上好❤️~ 夜深了～早点休息哦😴 现在是售后客服工作时间，请您直接留言'},
            {'msg_id': 'DEV', 'time': parse_ms('2026-12-07 00:13:55'), 'content': '您好亲亲，麻烦您打字发一下设备号（冲值号）给我哦~在设备背面二维码下方'},
        ]
        v = {
            'eligible': True, 'guidance_required': False, 'reason': 'eligible_first_charge',
            'order_no': 'O_FC_NOG', 'order_time': '2026-12-07 00:15:25', 'first_charge': '1',
            'anchor_msg_id': 'DEV', 'anchor_delta_ms': 89160,
            'guide_candidates': real_msgs,
            'performance_mode': 'single',
        }
        out, s = self.run_verdict(v)
        self.assertTrue(out['eligible'], '无引导首充兜底必须仍然可登记，不能判 invalid')
        self.assertEqual(out['reason'], 'eligible_first_charge')
        self.assertEqual(out['anchor_msg_id'], 'DEV', '无引导时保留原首充文本锚点')
        self.assertEqual(out['performance_mode'], 'single')
        self.assertEqual(self.jev_calls, [], '首充无确认引导时不应走 Noul 导致误杀')
        self.assertEqual(s.enqueued_ev, ['O_FC_NOG'], '仍正常进入出图队列')

    def test_non_first_charge_renewal_without_guide_still_invalid(self):
        v = {
            'eligible': True, 'guidance_required': True, 'reason': 'eligible',
            'order_no': 'O_REN', 'order_time': '2026-12-07 00:15:25', 'first_charge': '2',
            'anchor_msg_id': 'TXT_DEV', 'anchor_delta_ms': 89160,
            'guide_candidates': [{'msg_id': 'DEV', 'time': 1, 'content': '麻烦您打字发一下设备号'}],
        }
        # DEV 不匹配 GUIDE 关键词兜底 candidate 时原样传入，走 Noul mock 返回 guided=False -> invalid_no_guidance
        out, s = self.run_verdict(v)
        self.assertFalse(out['eligible'], '非首充续费无引导仍必须判 invalid（未改坏原规则）')
        self.assertEqual(out['reason'], 'invalid_no_guidance')
        self.assertEqual(len(self.jev_calls), 1)

    def test_double_claim_mode_preserved_when_guide_matched(self):
        v = {
            'eligible': True, 'guidance_required': False, 'reason': 'eligible_first_charge',
            'order_no': 'O_DBL', 'order_time': '2026-12-07 00:15:25', 'first_charge': '1',
            'anchor_msg_id': 'TXT_DEV', 'double_claim': True,
            'guide_candidates': [{'msg_id': 'G1', 'time': parse_ms('2026-12-07 00:10:00'), 'content': '亲，扫码充值即可订购新套餐'}],
        }
        out, s = self.run_verdict(v)
        self.assertEqual(out['reason'], 'eligible_guided')
        self.assertTrue(out.get('double_claim'), 'double_claim 归属标志不得被改动')


class TestOnGotoSwitchFailed366(unittest.TestCase):
    def test_switch_failed_sets_failed_not_invalid(self):
        co = load_code(PYRT, 'api_server.claim.runner.collect', '_on_goto')
        settled = []
        s = types.SimpleNamespace(
            _current_stage='read',
            _bump=lambda k: None,
            _settle=lambda *a, **k: settled.append(a),
            _pop_awaiting=lambda: None,
            _current_customer=Obj(openid='A.629611', app_id='507002'),
        )
        cs = types.SimpleNamespace(CUSTOMER_FAILED='failed', CUSTOMER_INVALID='invalid')
        g = {'str': str, 'claim_store': cs, 'bool': bool}
        fn = types.FunctionType(co, g)
        fn(s, False, {}, '客户已失效或无法加载')
        self.assertEqual(len(settled), 1)
        self.assertEqual(settled[0][1], 'failed', 'switch_failed 必须落 failed 可重扫，不得落 invalid')


class TestStartRecheckStarExclude366(unittest.TestCase):
    def test_start_recheck_excludes_star_exact_prefix_and_star_pending(self):
        co = load_code(PYRT, 'api_server.claim.runner.base', 'start_recheck')
        rows = [
            {'openid': 'STAR_EXACT.629611', 'app_id': '507002', 'star_pending': 0},
            {'openid': 'STAR_PRE.476803', 'app_id': '506998', 'star_pending': 0},
            {'openid': 'STAR_PEND.629611', 'app_id': '507002', 'star_pending': 1},
            {'openid': 'KEEP1.629611', 'app_id': '507002', 'star_pending': 0},
            {'openid': 'KEEP2.629611', 'app_id': '507002', 'star_pending': 0},
        ]
        store = types.SimpleNamespace(
            rearm_outbox=lambda: None,
            customers_by_status=lambda p: list(rows),
            create_run=lambda m, d: 'run_test_366',
            log_event=lambda *a, **k: None,
        )
        cs = types.SimpleNamespace(CUSTOMER_WAITING='waiting', CUSTOMER_RENEWING='renewing')
        cnst = types.SimpleNamespace(RECHECK_SCOPE_NEW='new', RECHECK_SCOPE_RENEWAL='renewal', MODE_RECHECK='recheck')
        s = types.SimpleNamespace(
            _lock=threading.RLock(), run_id=None, _finished=True, _store=store,
            _acquire_cloud_lock=lambda m: None, _sync_pull=lambda: None, _reset_plan=lambda: None, _seed_pending_stars=lambda: None,
        )
        g = {
            'constants': cnst, 'claim_store': cs,
            'ClaimRunError': type('ClaimRunError', (Exception,), {}),
            'upstream_metrics': types.SimpleNamespace(mark_run_start=lambda: None),
            'CustomerRef': lambda **kw: Obj(**kw), 'int': int, 'str': str, 'len': len, 'set': set,
        }
        fn = types.FunctionType(co, g)
        rid = fn(s, limit=0, scope='pickup', exclude_openids=['STAR_EXACT.629611', 'STAR_PRE.629611'])
        self.assertEqual(rid, 'run_test_366')
        oids = [c.openid for c in s._pending_screen]
        self.assertEqual(oids, ['KEEP1.629611', 'KEEP2.629611'], '精确星标、前缀同星标与 star_pending 都必须被排除')


class Row(dict):
    def __getitem__(self, k):
        if isinstance(k, int):
            return list(self.values())[k]
        return super().__getitem__(k)


class FakeConn:
    def __init__(self, customers):
        self.customers = customers

    def execute(self, sql, params=None):
        if 'auto_run_items' in sql:
            return [Row(openid='OID_REG_HANDLED.629611')]
        if 'FROM auto_claims WHERE device_no' in sql:
            return [Row(device_no='DEV_CLAIMED')]
        if 'SELECT DISTINCT openid FROM auto_claims' in sql:
            return []
        if 'FROM auto_customers' in sql:
            return [Row(r) for r in self.customers]
        return []

    def close(self):
        pass

    def commit(self):
        pass


class FakeStoreRecheck:
    def __init__(self, customers):
        self.customers = customers  # list of dict with openid, app_id, status, star_pending
        self._lock = threading.RLock()
        self.upserts = []
        self.executed_updates = []

    def _connect(self):
        return FakeConn(self.customers)

    def upsert_customer(self, oid, aid, nick, keep, status, last_chat_ms=0, source='star'):
        self.upserts.append({'openid': oid, 'app_id': aid, 'status': status, 'source': source})
        found = False
        for r in self.customers:
            if r['openid'] == oid and r['app_id'] == aid:
                r['status'] = status
                r['source'] = source
                found = True
        if not found:
            self.customers.append({'openid': oid, 'app_id': aid, 'status': status, 'star_pending': 0, 'source': source})

    def customers_by_status(self, status):
        return [dict(r) for r in self.customers if r['status'] == status]


class FakeRespHandler:
    def __init__(self, body, store):
        self._body = body
        self.store = store
        self.responses = []
        self._require_claim_automation_called = False

    def _read_body_json(self):
        return self._body

    def _require_claim_automation(self, label):
        self._require_claim_automation_called = True
        return True

    def _send_json(self, obj, code=200):
        self.responses.append((obj, code))


class TestHandlerStarGate366(unittest.TestCase):
    def setUp(self):
        co = load_code(PYRT, 'api_server.claim.claim_automation', '_handle_claim_auto_recheck')
        self.co = co
        self.sr_calls = []

        class Eng:
            def start_recheck(inner, limit=0, scope=None, exclude_openids=None):
                self.sr_calls.append({'limit': limit, 'scope': scope, 'exclude_openids': exclude_openids or []})
                return 'run_366_test'

            def summary(inner):
                return {}

        @contextlib.contextmanager
        def scope_cm():
            yield

        self.g = {
            'str': str, 'int': int, 'isinstance': isinstance, 'dict': dict, 'list': list, 'len': len, 'set': set,
            'sorted': sorted, 'sum': sum, 'Exception': Exception, 'TypeError': TypeError, 'ValueError': ValueError,
            'runner': types.SimpleNamespace(RECHECK_SCOPE_NEW='new', ClaimRunError=type('ClaimRunError', (Exception,), {})),
            'upstream_metrics': types.SimpleNamespace(automation_scope=scope_cm),
        }
        self.store_cls = FakeStoreRecheck

        def make_claim_engine(store_ref):
            eng = Eng()
            return lambda: eng

        self.make_claim_engine = make_claim_engine

    def run_handler(self, payload, customers=None):
        store = self.store_cls(customers if customers is not None else [])
        h = FakeRespHandler(payload, store)
        g = dict(self.g)
        g['claim_store_instance'] = lambda: store
        g['claim_engine'] = self.make_claim_engine(store)
        fn = types.FunctionType(self.co, g)
        fn(h)
        return h.responses[-1], store

    def test_missing_star_openids_rejected_400(self):
        (obj, code), store = self.run_handler({'scope': 'pickup', 'candidates': []})
        self.assertEqual(code, 400)
        self.assertFalse(obj['ok'])
        self.assertIn('star_openids', obj['error'])
        self.assertEqual(self.sr_calls, [])

    def test_non_list_star_openids_rejected(self):
        (obj, code), _ = self.run_handler({'scope': 'pickup', 'candidates': [], 'star_openids': None})
        self.assertEqual(code, 400)

    def test_starred_exact_prefix_and_pending_all_excluded_source_pickup(self):
        candidates = [
            {'openid': 'ST1.629611', 'app_id': '507002', 'device_nos': ['11111111'], 'nickname': '星标1', 'last_chat_time_ms': 100},
            {'openid': 'ST2.476803', 'app_id': '506998', 'device_nos': ['22222222'], 'nickname': '跨前缀星标', 'last_chat_time_ms': 100},
            {'openid': 'SPEND.629611', 'app_id': '507002', 'device_nos': ['33333333'], 'nickname': '待清星标', 'last_chat_time_ms': 100},
            {'openid': 'NEW_NONSTAR.629611', 'app_id': '507002', 'device_nos': ['44444444'], 'nickname': '非星标新客户', 'last_chat_time_ms': 100},
            {'openid': 'NORMAL.629611', 'app_id': '507002', 'device_nos': ['55555555'], 'nickname': '普通尾量', 'last_chat_time_ms': 50},
        ]
        customers = [
            {'openid': 'SPEND.629611', 'app_id': '507002', 'status': 'done', 'star_pending': 1, 'source': 'star'},
        ]
        # 预置 DB pickup 池里混入的历史星标 ST3，candidates 为空或另加，验证 exclude_openids 传给 start_recheck
        customers.append({'openid': 'ST3.629611', 'app_id': '507002', 'status': 'pickup', 'star_pending': 0, 'source': 'star'})
        (obj, code), store = self.run_handler(
            {'scope': 'pickup', 'candidates': candidates, 'star_openids': ['ST1.629611', 'ST2.629611', 'ST3.629611']},
            customers=customers,
        )
        self.assertTrue(obj.get('ok'), str(obj))
        upsert_oids = sorted(u['openid'] for u in store.upserts)
        self.assertEqual(upsert_oids, ['NEW_NONSTAR.629611', 'NORMAL.629611'], '只允许非星标新客户/非星标尾量入池，ST3 为池内历史星标不进 candidates')
        for u in store.upserts:
            self.assertEqual(u['source'], 'pickup', '入池来源 source 必须写成 pickup，不得默认 star')
        self.assertEqual(len(self.sr_calls), 1)
        ex_set = set(self.sr_calls[0]['exclude_openids'])
        self.assertTrue({'ST1.629611', 'ST2.629611', 'ST3.629611', 'SPEND.629611'}.issubset(ex_set), 'exclude_openids 须包含所有实时星标与待清星标')


if __name__ == '__main__':
    unittest.main()
