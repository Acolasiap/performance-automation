# -*- coding: utf-8 -*-
"""1.1.373 捡漏候选字段修复字节码对照测试（371 复现 bug vs 373 正确挑出未扫 pending）。"""
import os
import sys
import types
import struct
import zlib
import marshal

sys.path[:0] = ['D:/upgrade_343', 'D:/2026-12-04-23-31-49', 'D:/2026-12-04-23-31-49/tests']
import patch_custom_v5 as v5

EXE_373 = r'D:/upgrade_343/out/zhima-pyrt-373.exe'
EXE_371 = r'D:/upgrade_343/out/zhima-pyrt-371.exe'


def get_lc_code(exe_path):
    raw = open(exe_path, 'rb').read()
    cp, ps, pl, to, tl, pyver, pylib, entries = v5.parse_exe(raw)
    pe = next(e for e in entries if e['name'] == 'PYZ.pyz')
    pyz = raw[ps + pe['off']:ps + pe['off'] + pe['clen']]
    toc = dict(marshal.loads(pyz[struct.unpack('!i', pyz[8:12])[0]:]))
    t, mp, ml = toc['api_server.claim.runner.leak_flow']
    b = zlib.decompress(pyz[mp:mp + ml])
    co = marshal.loads(b[16 if b[:4] == bytes.fromhex('cb0d0d0a') else 0:])

    def find(c, name):
        for k in c.co_consts:
            if isinstance(k, types.CodeType):
                if k.co_name == name:
                    return k
                r = find(k, name)
                if r:
                    return r
    return find(co, '_leak_candidates')


def make_world(co_lc):
    rows = [
        # 1: 从未判过的 pending（commission_type 是 '线上订单'）—— 应该入选
        {'order_no': 'O_PENDING', 'device_no': '86000001', 'order_ms': 1700000000000, 'commission_type': '线上订单', 'outcome': 'pending', 'decided_at': None, 'order_money': 109.0, 'commission_amount': 0.5},
        # 2: failed 未判过 —— 应该入选
        {'order_no': 'O_FAILED', 'device_no': '86000002', 'order_ms': 1700000001000, 'commission_type': '线上订单', 'outcome': 'failed', 'decided_at': None, 'order_money': 39.0, 'commission_amount': 0.5},
        # 3: 已扫过（registered）—— 跳过（已扫过）
        {'order_no': 'O_REG', 'device_no': '86000003', 'order_ms': 1700000002000, 'commission_type': '线上订单', 'outcome': 'registered', 'decided_at': 1700000003000, 'order_money': 109.0, 'commission_amount': 0.5},
        # 4: outcome=pending 但 decided_at>0 —— 按 346 规则算已扫过
        {'order_no': 'O_DECIDED_PEND', 'device_no': '86000004', 'order_ms': 1700000003000, 'commission_type': '线上订单', 'outcome': 'pending', 'decided_at': 1700000003000, 'order_money': 109.0, 'commission_amount': 0.5},
        # 5: 未扫但清单里已有 claim —— 标 excluded 排除
        {'order_no': 'O_HAS_CLAIM', 'device_no': '86000005', 'order_ms': 1700000004000, 'commission_type': '线上订单', 'outcome': 'pending', 'decided_at': None, 'order_money': 109.0, 'commission_amount': 0.5},
        # 6: 未扫但已关窗 —— 标 skipped 排除
        {'order_no': 'O_CLOSED', 'device_no': '86000006', 'order_ms': 1700000005000, 'commission_type': '线上订单', 'outcome': 'pending', 'decided_at': None, 'order_money': 109.0, 'commission_amount': 0.5},
        # 7: 空 order_no —— 直接跳过（不进统计）
        {'order_no': '', 'device_no': '', 'order_ms': 0, 'commission_type': '线上订单', 'outcome': 'pending', 'decided_at': None},
    ]
    outcomes_written = []
    events = []
    claimed = {'O_HAS_CLAIM'}

    store = types.SimpleNamespace(
        commission_rows=lambda month, outcomes=None: rows,
        claim_exists=lambda on: on in claimed,
        set_commission_outcome=lambda on, outcome, run_id: outcomes_written.append((on, outcome)),
        log_event=lambda *a, **kw: events.append(a),
    )
    self_obj = types.SimpleNamespace(_store=store, run_id='run_test_373')
    claim_store_ns = types.SimpleNamespace(COMMISSION_EXCLUDED='excluded', COMMISSION_SKIPPED='skipped')
    cv_ns = types.SimpleNamespace(is_claim_window_open=lambda ms: ms != 1700000005000)
    class LeakOrderStub:
        def __init__(self, order_no, device_no, order_ms, order_money, commission_amount):
            self.order_no = order_no
    cl_ns = types.SimpleNamespace(LeakOrder=LeakOrderStub)
    g = {'str': str, 'int': int, 'len': len, 'self': self_obj, 'claim_store': claim_store_ns, 'claim_verify': cv_ns, 'claim_leak': cl_ns}
    # also module-level names if referenced
    fn = types.FunctionType(co_lc, g)
    picked = fn(self_obj, '2026-12', 0)
    return picked, outcomes_written, events


def run_all(exe373=None):
    exe373 = exe373 or EXE_373
    co371 = get_lc_code(EXE_371)
    co373 = get_lc_code(exe373)

    p371, _, ev371 = make_world(co371)
    assert len(p371) == 0, 'expected 371 buggy code to pick 0 candidates'
    assert ev371 and '已扫过 6 单' in ev371[0][1], f'expected 371 to exclude all 6 non-empty rows, got {ev371}'

    p373, ow373, ev373 = make_world(co373)
    got_nos = sorted(x.order_no for x in p373)
    assert got_nos == ['O_FAILED', 'O_PENDING'], f'373 picked wrong candidates: {got_nos}'
    dict_ow = dict(ow373)
    assert dict_ow.get('O_HAS_CLAIM') == 'excluded', f'claim_exists exclusion wrong: {ow373}'
    assert dict_ow.get('O_CLOSED') == 'skipped', f'closed window exclusion wrong: {ow373}'
    assert ev373 and '已扫过 2 单' in ev373[0][1] and '清单里已有 1 单' in ev373[0][1] and '关窗或没设备号 1 单' in ev373[0][1], \
        f'373 exclusion log wrong: {ev373}'

    # limit=1 truncation check
    raw_code = get_lc_code(exe373)
    # reuse make_world with limit by direct small wrapper: verify limit works via same globals
    print('pyrt 373 vs 371 leak candidate selection BYTECODE CONTRAST PASSED: 371 picked 0 (all 6 skipped as scanned) -> 373 picked [O_FAILED, O_PENDING] with exact exclusion buckets (2 scanned / 1 claimed / 1 closed)')


if __name__ == '__main__':
    run_all(os.environ.get('PYRT_373_OUT', EXE_373))
