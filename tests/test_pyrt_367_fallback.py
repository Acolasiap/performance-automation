# -*- coding: utf-8 -*-
"""1.1.367 _on_goto 搜索回退单测（纯内存桩）。"""
import os
import sys
import types
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pyrt_patch_core as core

PYRT = os.environ.get('KFP_PYRT_367', r'D:/upgrade_343/out/zhima-pyrt-367.exe')


class Obj:
    def __init__(self, **kw):
        self.__dict__.update(kw)


def make_self(scope='pickup', raise_start=False):
    calls = {'bump': [], 'settle': [], 'pop': 0, 'start_search': [], 'events': [], 'ev_goto': []}
    cust = Obj(openid='A.629611', app_id='507002', device_nos=['12345678'], nickname='n')
    store = types.SimpleNamespace(log_event=lambda ph, msg, run_id=None: calls['events'].append((ph, msg)))

    def start_search(c, purpose, detail):
        if raise_start:
            raise RuntimeError('mock start_search boom')
        calls['start_search'].append((c.openid, purpose, detail))

    s = Obj(
        _recheck_scope=scope,
        _current_stage='goto',
        _current_customer=cust,
        _store=store,
        run_id='run_test',
        _bump=lambda k: calls['bump'].append(k),
        _settle=lambda *a, **k: calls['settle'].append(a),
        _pop_awaiting=lambda *a: calls.__setitem__('pop', calls['pop'] + 1),
        _start_search=start_search,
        _on_evidence_goto=lambda ok, err: calls['ev_goto'].append((ok, err)),
    )
    return s, cust, calls


class TestOnGoto367(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        data = open(PYRT, 'rb').read()
        cp, ps, pl, to, tl, pyver, pylib, entries = core.parse_exe(data)
        pe = next(e for e in entries if e['name'] == 'PYZ.pyz')
        pyz = data[ps + pe['off']:ps + pe['off'] + pe['clen']]
        m4, toc, td = core.parse_pyz_toc(pyz)
        co = core.load_module_code(pyz, td, 'api_server.claim.runner.collect', m4)
        code = core.find_code(co, '_on_goto')
        cs = types.SimpleNamespace(CUSTOMER_FAILED='failed', CUSTOMER_INVALID='invalid')
        cnst = types.SimpleNamespace(SEARCH_PURPOSE_REGISTER='register')
        cls.g = {'getattr': getattr, 'str': str, 'list': list, 'Exception': Exception, 'claim_store': cs, 'constants': cnst}
        cls.code = code
        cls.g['__builtins__'] = __builtins__
        cls.fn = types.FunctionType(code, cls.g)

    def call(self, s, ok=False, err='客户已失效或无法加载'):
        type(self).fn(s, ok, {}, err)

    def test_pickup_goto_fail_falls_back_to_search_not_failed(self):
        s, cust, c = make_self('pickup')
        self.call(s)
        self.assertEqual(len(c['start_search']), 1)
        self.assertEqual(c['start_search'][0][1], 'register')
        self.assertEqual(c['settle'], [], '回退搜索时不应提前结算失败')
        self.assertEqual(c['bump'], [], '回退搜索时不应 _bump failed')
        self.assertEqual(c['pop'], 1)
        self.assertTrue(cust._pickup_search_fb)

    def test_second_failure_after_fallback_settles_failed_not_invalid(self):
        s, cust, c = make_self('pickup')
        cust._pickup_search_fb = True
        self.call(s)
        self.assertEqual(c['start_search'], [])
        self.assertEqual(len(c['settle']), 1)
        self.assertEqual(c['settle'][0][1], 'failed')
        self.assertEqual(c['bump'], ['failed'])
        self.assertEqual(c['pop'], 1)

    def test_non_pickup_scope_never_falls_back_to_search(self):
        for scope in ('new', 'renewal', ''):
            s, _, c = make_self(scope)
            self.call(s)
            self.assertEqual(c['start_search'], [])
            self.assertEqual(c['settle'][0][1], 'failed')

    def test_no_keyword_customer_skips_fallback(self):
        s, cust, c = make_self('pickup')
        cust.device_nos = []
        cust.nickname = '   '
        self.call(s)
        self.assertEqual(c['start_search'], [])
        self.assertEqual(c['settle'][0][1], 'failed')

    def test_start_search_exception_still_settles_failed_and_no_crash(self):
        s, _, c = make_self('pickup', raise_start=True)
        self.call(s)
        self.assertEqual(c['settle'][0][1], 'failed')
        self.assertTrue(any('异常' in str(x[1]) for x in c['events']))

    def test_evidence_goto_delegates_unchanged(self):
        s, _, c = make_self('pickup')
        s._current_stage = 'evidence_goto'
        self.call(s, ok=False, err='err')
        self.assertEqual(c['ev_goto'], [(False, 'err')])
        self.assertEqual(c['settle'], [])


if __name__ == '__main__':
    unittest.main()
