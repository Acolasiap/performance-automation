# -*- coding: utf-8 -*-
"""1.1.365 pyrt：pickup 尾量补漏 ERP available 客户直接走 goto 本人会话（基于 364）。
原因：补漏池客户本就存有精确 openid/app_id，原 recheck 分支却一律转「搜访客按设备号搜人」，
导致大量客户搜不到被 skipped，或搜出同设备号其他 openid 记录产生跨会话锚点错配。
改为与主流程 register 一致的 _awaiting_messages -> goto_customer(customer.openid) 路径
（openChat + DOM 同步 + 读消息 + 判定 + 同会话出图）。
"""
import os, sys, struct, zlib, marshal, hashlib
sys.path.insert(0, r'D:/upgrade_343')
sys.path.insert(0, r'D:/2026-12-04-23-31-49')
import patch_custom_v5 as v5
import patch_deterministic_guide as v12
import patch_339_pickup as p339
from patch_io import env_path, write_output

SRC = env_path('PYRT_365_SRC', r'D:/upgrade_343/out/zhima-pyrt-364.exe')
OUT = env_path('PYRT_365_OUT', r'D:/upgrade_343/out/zhima-pyrt-365.exe')
MOD = 'api_server.claim.runner.collect'

NEW_RESOLVE = r'''
def _resolve_customer(self, customer, results):
    """阶段 A/B 后定稿：pickup 池 available 直接走本人 openid 会话路径（1.1.365）。"""
    picked = next((item for item in results if item.decision == claim_screen.DECISION_AVAILABLE), None)
    if picked is not None:
        customer.screen = picked
        customer.device_nos = [picked.device_no]
        if self._recheck_scope and self._recheck_scope != 'pickup':
            self._start_search(customer, constants.SEARCH_PURPOSE_REGISTER, {'device_nos': [picked.device_no]})
            return
        self._awaiting_messages.append(customer)
        self._store.set_customer_status(customer.openid, customer.app_id, claim_store.CUSTOMER_PROCESSING)
        return
    fallback = None
    for item in results:
        if item.decision == claim_screen.DECISION_ERROR:
            fallback = item
            break
        if fallback is None or (fallback.decision == claim_screen.DECISION_NO_ORDER and item.decision in (claim_screen.DECISION_CLOSED, claim_screen.DECISION_REGISTERED)):
            fallback = item
    decision = fallback.decision if fallback is not None else claim_screen.DECISION_NO_ORDER
    detail = {'device_nos': list(customer.device_nos)}
    if decision == claim_screen.DECISION_CLOSED:
        if self._recheck_scope == constants.RECHECK_SCOPE_RENEWAL:
            self._settle_renewal_expiry(customer, {**detail, 'closed_waiting': True})
            return
        self._bump('renewing')
        self._settle(customer, claim_store.CUSTOMER_RENEWING, claim_verify.REASON_RENEWAL_WAITING, {**detail, 'last_chat_ms': customer.last_chat_ms})
        return
    if decision == claim_screen.DECISION_REGISTERED:
        detail.update(_registration_detail(fallback))
        if _registration_is_self(fallback.perf_map if fallback is not None else None):
            self._bump('registered')
            self._queue_star(customer)
            detail['registered_by_self'] = True
            detail['star_removal'] = 'queued'
            self._settle(customer, claim_store.CUSTOMER_DONE, claim_verify.REASON_REGISTERED_BY_SELF, detail)
        else:
            self._bump('skipped')
            self._bump('disputable')
            self._settle(customer, claim_store.CUSTOMER_SKIPPED, claim_verify.REASON_ALREADY_REGISTERED, detail)
        return
    if decision == claim_screen.DECISION_ERROR:
        self._bump('failed')
        detail['error'] = fallback.error if fallback is not None else ''
        self._settle(customer, claim_store.CUSTOMER_FAILED, 'screen_error', detail)
        return
    if self._recheck_scope == constants.RECHECK_SCOPE_RENEWAL:
        self._settle_renewal_expiry(customer, {**detail, 'note': 'no_order'})
        return
    if claim_verify.is_orderless_stale(customer.last_chat_ms):
        if self._recheck_scope == constants.RECHECK_SCOPE_NEW:
            self._bump('invalid')
            self._queue_star(customer)
            self._settle(customer, claim_store.CUSTOMER_INVALID, claim_verify.REASON_INVALID_NO_ORDER_TIMEOUT,
                         {**detail, 'last_chat_ms': customer.last_chat_ms, 'orderless_days': claim_verify.ORDERLESS_INVALID_DAYS, 'star_removal': 'queued', 'note': f'无订单且最后互动超 {claim_verify.ORDERLESS_INVALID_DAYS} 天（按存量时间判）'})
            return
        customer.orderless = True
        self._awaiting_messages.append(customer)
        self._store.set_customer_status(customer.openid, customer.app_id, claim_store.CUSTOMER_PROCESSING)
        return
    self._bump('waiting')
    self._settle(customer, claim_store.CUSTOMER_WAITING, claim_verify.REASON_NO_ORDER_WAITING, {**detail, 'last_chat_ms': customer.last_chat_ms, 'orderless_days': claim_verify.ORDERLESS_INVALID_DAYS})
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

    ns = {'claim_screen': object(), 'claim_store': object(), 'claim_verify': object(), 'constants': object(),
          '_registration_detail': lambda x: {}, '_registration_is_self': lambda x: False}
    exec(compile('from __future__ import annotations\n' + NEW_RESOLVE.strip(), '<p365>', 'exec'), ns)
    nc = ns['_resolve_customer'].__code__
    co2 = v12.replace_code(co, '_resolve_customer', nc)
    f = v12.find_code(co2, '_resolve_customer')
    assert f and 'pickup' in f.co_consts and '_start_search' in f.co_names

    out = p339.rebuild(data, MOD, co2, entries, ps, pyz, toc, pyver, pylib, magic4)
    write_output(OUT, out)
    print('pyrt 365 md5', hashlib.md5(out).hexdigest())


if __name__ == '__main__':
    main()
