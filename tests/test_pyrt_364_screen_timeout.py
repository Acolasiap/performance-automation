# -*- coding: utf-8 -*-
"""1.1.364 _screen_pending 超时与非锁死单测（模拟上游挂起与日志抢锁）。"""
import os
import sys
import threading
import time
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


class Screen364Test(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        sys.path[:0] = [os.path.join(BASE, 'tests'), BASE]
        import pyrt_patch_core as core
        exe = os.environ.get('KFP_PYRT_364', r'D:/upgrade_343/out/zhima-pyrt-364.exe')
        if not os.path.exists(exe):
            raise unittest.SkipTest('zhima-pyrt-364.exe not built')
        data = open(exe, 'rb').read()
        cp, ps, pl, to, tl, pyver, pylib, entries = core.parse_exe(data)
        pe = next(e for e in entries if e['name'] == 'PYZ.pyz')
        pyz = data[ps + pe['off']:ps + pe['off'] + pe['clen']]
        m4, toc, td = core.parse_pyz_toc(pyz)
        co = core.load_module_code(pyz, td, 'api_server.claim.runner.collect', m4)
        cls.fn_code = find_code(co, '_screen_pending')

    def make_env(self, screen_impl, timeout_sec=1.0):
        lock = threading.Lock()
        settled = []
        logged = []

        class FakeLogLock:
            def acquire(self):
                return lock.acquire()

        log_threads = []

        def log_fn(msg):
            log_threads.append(threading.get_ident())
            logged.append(msg)

        claim_screen = Obj(DECISION_ERROR='error', DECISION_AVAILABLE='available', screen_device=screen_impl)
        constants = Obj(ERP_STEPS_PER_TICK=30, SCREEN_BATCH_TIMEOUT_SEC=timeout_sec, ANNOTATE_FLUSH_CUSTOMERS=10)
        claim_store = Obj(CUSTOMER_SKIPPED='skipped', CUSTOMER_FAILED='failed')
        claim_verify = Obj(REASON_NO_DEVICE_NO='no_device_no')
        g = dict(claim_screen=claim_screen, constants=constants, claim_store=claim_store, claim_verify=claim_verify)
        fn = types.FunctionType(self.fn_code, g)

        class Self:
            def __init__(self):
                self._pending_screen = []
                self._pending_annotate = []
                self._store = Obj()
                self._force_refresh = True
                self._log = log_fn

            def _bump(self, k):
                pass

            def _settle(self, c, st, reason, detail):
                settled.append((c.device_nos[0], st, reason))

            def _resolve_customer(self, c, results):
                settled.append((c.device_nos[0], 'resolved', results[0].decision))

            def _annotate_pending(self):
                pass

        return Self(), fn, settled, lock

    def test_worker_logging_never_deadlocks_on_engine_log_lock(self):
        # screen_device 内部会回调 log(msg) —— 若传的是抢锁的 log 就会在主线程持锁时死锁
        def screen_impl(device_no, store=None, log=None, use_cache=True):
            log('worker log ' + device_no)
            return Obj(decision='no_order', from_cache=False, registration_checked=True)

        s, fn, settled, lock = self.make_env(screen_impl)
        # 让 log_fn 记录调用线程
        orig_log = s._log
        calls = []
        def spy_log(msg):
            calls.append((msg, threading.get_ident()))
            orig_log(msg)
        s._log = spy_log

        s._pending_screen = [Obj(device_nos=[str(i)]) for i in range(6)]
        main_tid = threading.get_ident()
        fn(s)  # 同步执行（若 worker 内直接调用引擎 _log，则调用线程会是子线程）
        self.assertTrue(calls, '应有日志回放')
        self.assertTrue(all(tid == main_tid for _, tid in calls), '所有引擎 _log 都必须在主线程执行，子线程不得调用')
        self.assertEqual(len(settled), 6)

    def test_hung_upstream_bounded_by_timeout_and_marked_failed(self):
        def screen_impl(device_no, store=None, log=None, use_cache=True):
            if device_no == '1':
                time.sleep(15)  # 模拟挂起的上游
            return Obj(decision='no_order', from_cache=False, registration_checked=True)

        s, fn, settled, lock = self.make_env(screen_impl, timeout_sec=0.4)
        s._pending_screen = [Obj(device_nos=[str(i)]) for i in range(5)]
        t0 = time.monotonic()
        fn(s)
        cost = time.monotonic() - t0
        self.assertLess(cost, 3.0, '必须在批次超时预算内返回，不能无限期卡住')
        fail_devs = [d for d, st, r in settled if st == 'failed']
        self.assertTrue(len(fail_devs) >= 1, '超时客户必须落 failed 供下轮重试，不能静默丢失')
        reasons = set(r for _, st, r in settled if st == 'failed')
        self.assertIn('screen_timeout', reasons)


if __name__ == '__main__':
    unittest.main()
