# -*- coding: utf-8 -*-
"""1.1.362 证据会话必须等于清单 openid 的离线单测。"""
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


class Search362IdentityTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        sys.path[:0] = [os.path.join(BASE, 'tests'), BASE]
        import pyrt_patch_core as core
        exe = os.environ.get('KFP_PYRT_362', r'D:/upgrade_343/out/zhima-pyrt-362.exe')
        if not os.path.exists(exe):
            raise unittest.SkipTest('zhima-pyrt-362.exe not built')
        data = open(exe, 'rb').read()
        cp, ps, pl, to, tl, pyver, pylib, entries = core.parse_exe(data)
        pe = next(e for e in entries if e['name'] == 'PYZ.pyz')
        pyz = data[ps + pe['off']:ps + pe['off'] + pe['clen']]
        m4, toc, td = core.parse_pyz_toc(pyz)
        co = core.load_module_code(pyz, td, 'api_server.claim.runner.search', m4)
        cls.g_ns = {
            'constants': Obj(MAX_SEARCH_ROWS=3, SEARCH_PURPOSE_LEAK='leak'),
            'claim_store': Obj(CUSTOMER_INVALID='invalid'),
            'claim_leak': Obj(nearest_staff_distance_ms=lambda *a: 10),
            'claim_verify': Obj(nearest_anchor_distance_ms=lambda *a, **k: 5),
        }
        cls.opened_fn = staticmethod(types.FunctionType(find_code(co, '_on_search_row_opened'), cls.g_ns))
        cls.msgs_fn = staticmethod(types.FunctionType(find_code(co, '_on_search_messages'), cls.g_ns))

    def make_self(self, tasks):
        events = []
        outer = self

        class Self:
            def __init__(self):
                self._search_tasks = list(tasks)
                self._awaiting_messages = []
                self.staff_id = '810081292'
                self.run_id = 't'
                self._store = Obj(log_event=lambda *a, **k: events.append(a))
                self._search_order_ms = lambda c: 100000
                self._search_needs_guidance = lambda c: True

            def _drop_search_task(self):
                if self._search_tasks:
                    self._search_tasks.pop(0)
                self._current_customer = None

            def _settle_search_failure(self, task, reason, msg):
                events.append(('fail', reason))
                self._drop_search_task()

            def _finish_search_handoff(self, task):
                task.customer.prefetched = list(task.best_rows) or None
                task.customer.search_opened = True
                events.append(('handoff', task.best_index, task.customer.openid))
                self._drop_search_task()
                self._awaiting_messages.append(task.customer)

        s = Self()
        s.events = events
        return s

    def test_non_self_first_row_advances_without_read(self):
        task = Obj(stage='open', cursor=0, best_index=None, best_rows=None, best_score=None,
                   candidates=[{'index': 0}, {'index': 1}], customer=Obj(openid='SELF.629611'))
        s = self.make_self([task])
        self.opened_fn(s, True, {'friend_openid': 'OTHER.476803'}, '')
        self.assertEqual(task.cursor, 1)
        self.assertEqual(task.stage, 'open')
        self.assertEqual(s._awaiting_messages, [], '还有候选时不应提前转 goto')
        self.assertEqual(s._search_tasks, [task], '任务仍在搜索队列继续下一候选')

    def test_all_non_self_rows_fallback_to_goto_not_invalid(self):
        cust = Obj(openid='SELF.629611', prefetched=['stale'], search_opened=True)
        task = Obj(stage='open', cursor=0, best_index=None, best_rows=None, best_score=None,
                   candidates=[{'index': 0}], customer=cust)
        s = self.make_self([task])
        self.opened_fn(s, True, {'friend_openid': 'OTHER.476803'}, '')
        self.assertEqual(s._search_tasks, [], '搜索任务已出队')
        self.assertEqual(s._awaiting_messages, [cust], '应回退到常规 goto 本人会话队列')
        self.assertIsNone(cust.prefetched)
        self.assertFalse(cust.search_opened)
        self.assertNotIn(('fail', 'search_no_anchor'), s.events)
        self.assertFalse(any(e[0] == 'fail' for e in s.events if isinstance(e, tuple)), '不能误判 invalid/failed')

    def test_self_row_handoff_uses_self_messages_and_openid(self):
        cust = Obj(openid='SELF.629611', prefetched=None, search_opened=False)
        task = Obj(stage='open', cursor=0, best_index=None, best_rows=None, best_score=None,
                   candidates=[{'index': 0}], customer=cust)
        s = self.make_self([task])
        self.opened_fn(s, True, {'friend_openid': 'SELF.629611', 'friend_app_id': '507002'}, '')
        self.assertEqual(task.stage, 'read')
        task.stage = 'read'
        self.msgs_fn(s, True, {'messages': [{'MsgId': 'm-self'}], 'staff_id': '810081292'}, '')
        self.assertEqual(cust.prefetched, [{'MsgId': 'm-self'}])
        self.assertTrue(cust.search_opened)
        self.assertIn(('handoff', 0, 'SELF.629611'), s.events)


if __name__ == '__main__':
    unittest.main()
