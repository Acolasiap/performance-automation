# -*- coding: utf-8 -*-
"""1.1.360 pyrt search 取人优化离线单测（不读生产库/进程，直接测 zhima-pyrt-360.exe 内的 code object）。"""
import os
import struct
import types
import unittest
import zipfile
import marshal
import zlib

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load_search_module(path):
    data = open(path, 'rb').read()
    # 复用共享解析核心
    import sys
    sys.path[:0] = [os.path.join(BASE, 'tests'), BASE]
    import pyrt_patch_core as core
    cp, ps, pl, to, tl, pyver, pylib, entries = core.parse_exe(data)
    pe = next(e for e in entries if e['name'] == 'PYZ.pyz')
    pyz = data[ps + pe['off']:ps + pe['off'] + pe['clen']]
    m4, toc, toc_dict = core.parse_pyz_toc(pyz)
    return core.load_module_code(pyz, toc_dict, 'api_server.claim.runner.search', m4)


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


class Search360Test(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        exe = os.environ.get('KFP_PYRT_360', r'D:/upgrade_343/out/zhima-pyrt-360.exe')
        if not os.path.exists(exe):
            raise unittest.SkipTest('zhima-pyrt-360.exe not built')
        co = load_search_module(exe)
        constants = Obj(MAX_SEARCH_ROWS=3, SEARCH_PURPOSE_LEAK='leak')
        claim_store = Obj(CUSTOMER_INVALID='invalid')
        cls.g_ns = {
            'constants': constants,
            'claim_store': claim_store,
            'claim_leak': Obj(nearest_staff_distance_ms=lambda rows, sid, oms: 10),
            'claim_verify': Obj(nearest_anchor_distance_ms=lambda rows, oms, sid, guidance_only=False: 5),
        }
        cls.rows_fn = staticmethod(types.FunctionType(find_code(co, '_on_search_rows'), cls.g_ns))
        cls.msgs_fn = staticmethod(types.FunctionType(find_code(co, '_on_search_messages'), cls.g_ns))

    def make_self(self, tasks):
        events = []

        class Self:
            def __init__(self):
                self._search_tasks = list(tasks)
                self.staff_id = '810081292'
                self.run_id = 'test'
                self._store = Obj(log_event=lambda *a, **k: events.append(a))
                self._search_order_ms = lambda c: 100000
                self._search_needs_guidance = lambda c: True

            def _settle_search_failure(self, task, reason, msg):
                events.append(('fail', reason))
                if task in self._search_tasks:
                    self._search_tasks.remove(task)

            def _finish_search_handoff(self, task):
                task.handoff = True
                events.append(('handoff', task.best_index, len(task.best_rows or [])))
                self._search_tasks.remove(task)

        s = Self()
        s.events = events
        return s

    def test_exact_openid_narrows_from_over_limit_rows(self):
        rows = [
            {'index': 0, 'openid': 'other1'},
            {'index': 1, 'openid': 'target'},
            {'index': 2, 'openid': 'other2'},
            {'index': 3, 'openid': 'other3'},
        ]
        task = Obj(keyword='123456', customer=Obj(openid='target', device_nos=['123456'], nickname=''), stage='search')
        s = self.make_self([task])
        self.rows_fn(s, True, {'rows': rows}, '')
        self.assertEqual([r['openid'] for r in task.candidates], ['target'])
        self.assertEqual(task.stage, 'open')
        self.assertEqual(s.events, [])

    def test_over_limit_without_exact_still_ambiguous(self):
        rows = [{'index': i, 'openid': 'x%d' % i} for i in range(4)]
        task = Obj(keyword='123456', customer=Obj(openid='target', device_nos=['123456'], nickname=''), stage='search')
        s = self.make_self([task])
        self.rows_fn(s, True, {'rows': rows}, '')
        self.assertIn(('fail', 'search_ambiguous'), s.events)

    def test_zero_rows_fallback_keyword_then_not_found(self):
        task = Obj(keyword='123 456', customer=Obj(openid='t', device_nos=['123 456'], nickname='昵称 987654 客人'), stage='search')
        s = self.make_self([task])
        self.rows_fn(s, True, {'rows': []}, '')
        self.assertEqual(task.stage, 'search')
        self.assertEqual(task.keyword, '123456')  # 去空格设备号
        # 第二次 0 行：试昵称 token
        self.rows_fn(s, True, {'rows': []}, '')
        self.assertEqual(task.keyword, '987654')
        # 第三次 0 行：无新词 -> search_not_found
        self.rows_fn(s, True, {'rows': []}, '')
        self.assertIn(('fail', 'search_not_found'), s.events)

    def test_messages_early_stop_on_exact_openid(self):
        task = Obj(opened_openid='t1', cursor=0, best_score=None, best_index=None, best_rows=None,
                   candidates=[{'index': 0}, {'index': 1}], stage='read')
        task.customer = Obj(openid='t1')
        s = self.make_self([task])
        msgs = [{'id': 1, 'content': '你好'}]
        self.msgs_fn(s, True, {'messages': msgs, 'staff_id': '810081292'}, '')
        self.assertTrue(getattr(task, 'handoff', False))
        self.assertEqual(task.best_index, 0)
        self.assertEqual(task.best_rows, msgs)
        self.assertEqual(task.cursor, 0, '早停不应推进 cursor 去开下一行')
        self.assertNotIn('t1' and s, [])

    def test_messages_non_match_keeps_scoring(self):
        task = Obj(opened_openid='other-app-openid', cursor=0, best_score=None, best_index=None, best_rows=None,
                   candidates=[{'index': 0}, {'index': 1}], stage='read', purpose='register')
        task.customer = Obj(openid='t1')
        s = self.make_self([task])
        self.msgs_fn(s, True, {'messages': [{'id': 9}], 'staff_id': '810081292'}, '')
        self.assertFalse(getattr(task, 'handoff', False))
        self.assertEqual(task.cursor, 1)
        self.assertEqual(task.stage, 'open')  # 继续看下一候选行，与原逻辑一致


if __name__ == '__main__':
    unittest.main()
