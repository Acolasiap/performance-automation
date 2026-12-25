# -*- coding: utf-8 -*-
"""1.1.365 pickup available 走 goto 本人会话单测。"""
import os
import sys
import types
import unittest

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def find_code(co, name):
    for c in co.co_consts:
        if isinstance(c, types.CodeType):
            if c.co_name == name:
                return c
            r = find_code(c, name)
            if r:
                return r
    return None


class Obj:
    def __init__(self, **kw):
        self.__dict__.update(kw)


class Resolve365Test(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        sys.path[:0] = [os.path.join(BASE, 'tests'), BASE]
        import pyrt_patch_core as core
        exe = os.environ.get('KFP_PYRT_365', r'D:/upgrade_343/out/zhima-pyrt-365.exe')
        if not os.path.exists(exe):
            raise unittest.SkipTest('not built')
        data = open(exe, 'rb').read()
        cp, ps, pl, to, tl, pyver, pylib, entries = core.parse_exe(data)
        pe = next(e for e in entries if e['name'] == 'PYZ.pyz')
        pyz = data[ps + pe['off']:ps + pe['off'] + pe['clen']]
        m4, toc, td = core.parse_pyz_toc(pyz)
        co = core.load_module_code(pyz, td, 'api_server.claim.runner.collect', m4)
        cls.g = {
            'claim_screen': Obj(DECISION_AVAILABLE='available', DECISION_ERROR='error', DECISION_NO_ORDER='no_order',
                                DECISION_CLOSED='closed', DECISION_REGISTERED='registered'),
            'claim_store': Obj(CUSTOMER_PROCESSING='processing', CUSTOMER_RENEWING='renewing', CUSTOMER_DONE='done',
                               CUSTOMER_SKIPPED='skipped', CUSTOMER_FAILED='failed', CUSTOMER_INVALID='invalid', CUSTOMER_WAITING='waiting'),
            'claim_verify': Obj(REASON_RENEWAL_WAITING='rw', REASON_REGISTERED_BY_SELF='rbs', REASON_ALREADY_REGISTERED='ar',
                                REASON_NO_ORDER_WAITING='now', REASON_INVALID_NO_ORDER_TIMEOUT='int',
                                is_orderless_stale=lambda ms: False, ORDERLESS_INVALID_DAYS=15),
            'constants': Obj(SEARCH_PURPOSE_REGISTER='register', RECHECK_SCOPE_RENEWAL='renewal', RECHECK_SCOPE_NEW='new'),
            '_registration_detail': lambda fb: {'application_status': 'approved'},
            '_registration_is_self': lambda pm: True,
        }
        cls.fn = staticmethod(types.FunctionType(find_code(co, '_resolve_customer'), cls.g))

    def make_self(self, scope):
        events = []
        st = []

        class Self:
            def __init__(self):
                self._recheck_scope = scope
                self._awaiting_messages = []
                self._store = Obj(set_customer_status=lambda oid, aid, s: st.append((oid, s)))

            def _start_search(self, c, purpose, detail):
                events.append(('search', c.openid))

            def _settle(self, c, status, reason, detail):
                st.append((c.openid, status, reason))

            def _bump(self, k):
                pass

            def _queue_star(self, c):
                pass

            def _settle_renewal_expiry(self, c, d):
                st.append((c.openid, 'renew_expiry'))

        s = Self()
        return s, events, st

    def test_pickup_available_goes_goto_awaiting_not_search(self):
        s, events, st = self.make_self('pickup')
        cust = Obj(openid='OID_SELF.507', app_id='507002', device_nos=['111'], last_chat_ms=123)
        self.fn(s, cust, [Obj(decision='available', device_no='111', registration_checked=True, perf_map={})])
        self.assertEqual(s._awaiting_messages, [cust], 'pickup available 必须直接进 goto 本人会话队列')
        self.assertEqual(events, [], '不应再走搜访客')
        self.assertEqual(st, [('OID_SELF.507', 'processing')])
        self.assertEqual(cust.device_nos, ['111'])

    def test_new_recheck_keeps_legacy_search(self):
        s, events, st = self.make_self('new')
        cust = Obj(openid='OID_SELF.507', app_id='507002', device_nos=['111'], last_chat_ms=123)
        self.fn(s, cust, [Obj(decision='available', device_no='111', registration_checked=True, perf_map={})])
        self.assertEqual(s._awaiting_messages, [])
        self.assertEqual(events, [('search', 'OID_SELF.507')])

    def test_pickup_closed_still_settles_renewing(self):
        s, events, st = self.make_self('pickup')
        cust = Obj(openid='O1', app_id='506998', device_nos=['111'], last_chat_ms=123)
        self.fn(s, cust, [Obj(decision='closed', device_no='111')])
        self.assertIn(('O1', 'renewing', 'rw'), st)
        self.assertEqual(s._awaiting_messages, [])


if __name__ == '__main__':
    unittest.main()
