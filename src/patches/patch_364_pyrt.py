# -*- coding: utf-8 -*-
"""1.1.364 pyrt：根治 _screen_pending 并发查单挂起死锁（基于 362）。
问题：352 的 _screen_pending 用 `with ThreadPoolExecutor(...) as ex: ex.map(...)` 无超时等待，
任一 screen_device 上游请求挂起或线程内锁等待时，主线程在 tick() 内一直持有 self._lock，所有 /next /step 全堵死。
修复：
- 不用 with 阻塞退出，改 finally: ex.shutdown(wait=False, cancel_futures=True)；
- 每批统一超时预算 SCREEN_BATCH_TIMEOUT_SEC（默认 90s，可用 constants 覆盖）；
- 超时未返回结果的客户统一落 CUSTOMER_FAILED / screen_timeout（下轮自动重试，不丢单、不改判定规则）。
"""
import os, sys, struct, zlib, marshal, hashlib
sys.path.insert(0, r'D:/upgrade_343')
sys.path.insert(0, r'D:/2026-12-04-23-31-49')
import patch_custom_v5 as v5
import patch_deterministic_guide as v12
import patch_339_pickup as p339
from patch_io import env_path, write_output

SRC = env_path('PYRT_364_SRC', r'D:/upgrade_343/out/zhima-pyrt-362.exe')
OUT = env_path('PYRT_364_OUT', r'D:/upgrade_343/out/zhima-pyrt-364.exe')
MOD = 'api_server.claim.runner.collect'

NEW_SCREEN = r'''
def _screen_pending(self):
    """Screen stage A: 4 workers with batch deadline and non-blocking pool shutdown (1.1.364)."""
    import concurrent.futures as _cf
    import time as _time
    budget = constants.ERP_STEPS_PER_TICK
    if not self._pending_screen or budget <= 0:
        return
    left = budget
    timeout_sec = float(getattr(constants, 'SCREEN_BATCH_TIMEOUT_SEC', 90) or 90)
    while self._pending_screen and left > 0:
        take = max(1, int(left))
        batch = []
        while self._pending_screen and len(batch) < take:
            batch.append(self._pending_screen.pop(0))
        todo = []
        for customer in batch:
            if not customer.device_nos:
                self._bump('skipped')
                self._settle(customer, claim_store.CUSTOMER_SKIPPED, claim_verify.REASON_NO_DEVICE_NO, {'nickname': customer.nickname})
            else:
                todo.append(customer)
        if not todo:
            continue

        deferred_logs = []
        def _work(customer):
            results = []
            try:
                for device_no in customer.device_nos:
                    screen = claim_screen.screen_device(device_no, store=self._store, log=lambda m, _l=deferred_logs: _l.append(str(m)), use_cache=not self._force_refresh)
                    results.append(screen)
                    if screen.decision == claim_screen.DECISION_ERROR:
                        deferred_logs.append(f'筛查失败 device_no={device_no}: {screen.error}')
                        break
                    if screen.registration_checked and screen.decision == claim_screen.DECISION_AVAILABLE:
                        break
            except Exception as err:
                return (None, '%s: %s' % (type(err).__name__, err))
            return (results, '')

        workers = 4 if len(todo) > 1 else 1
        deadline = _time.monotonic() + timeout_sec
        ex = _cf.ThreadPoolExecutor(max_workers=workers)
        try:
            futs = [ex.submit(_work, t) for t in todo]
            packed_list = []
            for fut in futs:
                remain = deadline - _time.monotonic()
                if remain <= 0:
                    packed_list.append((None, 'screen_timeout: batch deadline exceeded'))
                    continue
                try:
                    packed_list.append(fut.result(timeout=remain))
                except _cf.TimeoutError:
                    packed_list.append((None, 'screen_timeout: over %.0fs' % timeout_sec))
                except Exception as err:
                    packed_list.append((None, '%s: %s' % (type(err).__name__, err)))
        finally:
            ex.shutdown(wait=False, cancel_futures=True)

        for _m in deferred_logs:
            self._log(_m)

        for customer, packed in zip(todo, packed_list):
            results, err_text = packed
            if results is None:
                self._bump('failed')
                reason = 'screen_timeout' if str(err_text).startswith('screen_timeout') else 'screen_error'
                self._settle(customer, claim_store.CUSTOMER_FAILED, reason, {'device_nos': list(customer.device_nos), 'error': '筛查异常: ' + (err_text or 'unknown')})
                continue
            consumed = 0
            for item in results:
                if not getattr(item, 'from_cache', False):
                    consumed += 1
            if consumed > 0:
                left -= consumed
            customer.screens = results
            if any((item.decision == claim_screen.DECISION_AVAILABLE and (not item.registration_checked) for item in results)):
                self._pending_annotate.append(customer)
                if len(self._pending_annotate) >= constants.ANNOTATE_FLUSH_CUSTOMERS:
                    self._annotate_pending()
                continue
            self._resolve_customer(customer, results)
'''


def main():
    data = open(SRC, 'rb').read()
    cp, ps, pl, to, tl, pyver, pylib, entries = v5.parse_exe(data)
    pe = next(e for e in entries if e['name'] == 'PYZ.pyz')
    pyz = data[ps + pe['off']:ps + pe['off'] + pe['clen']]
    magic4 = pyz[4:8]
    assert magic4 == bytes.fromhex('cb0d0d0a')
    tp = struct.unpack('!i', pyz[8:12])[0]
    toc = list(marshal.loads(pyz[tp:]))
    toc_dict = dict(toc)
    t, mp, ml = toc_dict[MOD]
    raw = zlib.decompress(pyz[mp:mp + ml])
    hdr = raw[:16] if raw[:4] == bytes.fromhex('cb0d0d0a') else b''
    co = marshal.loads(raw[len(hdr):])

    ns = {}
    exec(compile('from __future__ import annotations\n' + NEW_SCREEN.strip(), '<p364>', 'exec'), ns)
    nc = ns['_screen_pending'].__code__
    co2 = v12.replace_code(co, '_screen_pending', nc)
    f = v12.find_code(co2, '_screen_pending')
    assert f and any('SCREEN_BATCH_TIMEOUT_SEC' in str(x) for x in f.co_consts) and any('cancel_futures' in str(x) for x in f.co_consts)

    out = p339.rebuild(data, MOD, co2, entries, ps, pyz, toc, pyver, pylib, magic4)
    write_output(OUT, out)
    print('pyrt 364 md5', hashlib.md5(out).hexdigest())


if __name__ == '__main__':
    main()
