# -*- coding: utf-8 -*-
"""1.1.379 退费场景不适用首充免引导兜底 · 真实打包字节码测试。

背景 2026-12-28 案例 998600618849 / MH27122711575378004：
客户此前订购过套餐，本次重新订购被奇成后台误判为「首充」；
聊天 4 条候选全是「单网补差升级双网 / 发支付凭证 / 核算退回费用」= 退费场景，
旧逻辑因 first_charge='1' 走首充免引导兜底并提交，用户手动撤回并明确
“该客户为退费场景，不能算可提交业绩”。

新逻辑：首充分支内扫描候选，命中退费词（退款/退回费用/核算退回/退费）→
直接 invalid_no_guidance（error='first_charge_refund_scene'，不走 AI）；
非退费的首充兜底保持原口径（与 double_claim 无关）。

覆盖：
G1 998600618849 原文（退费候选 + 首充 + 双记）→ 拦截，零登记零提交零 manual，AI 0 调用
G2 另一退费真实文案（9503404792「发支付凭证…核算退回费用」）→ 拦截
G3 非退费首充（普通首充问设备号/寒暄，含 double_claim=True 反证）→ 仍 eligible_first_charge 正常提交
G4 双记+首充+确认引导 → eligible_guided 正常提交（引导优先口径不变）
"""
import os
import sys
import types

_here = os.path.dirname(os.path.abspath(__file__))
_root = os.path.dirname(_here)
sys.path[:0] = [_here, _root, 'D:/upgrade_343']

import test_pyrt_370_guide as g370

EXE_379 = r'D:/upgrade_343/out/zhima-pyrt-379.exe'

CASE_9986_CANDS = [
    {'msg_id': 'm1', 'time': 1798309274064, 'content': '当前订购的套餐是单网的，可以给您申请补差升级双网通道后切换电信网络使用，您看需要吗'},
    {'msg_id': 'm2', 'time': 1798309365103, 'content': '体验时长是可以使用电信，现在订购的套餐是单网通道的'},
    {'msg_id': 'm3', 'time': 1798309466824, 'content': '亲亲，您发一下这个支付的订购凭证给我，这边帮您核算一下退回费用哈。'},
    {'msg_id': 'm4', 'time': 1798309498187, 'content': '亲亲，您发一下这个支付的订购凭证给我，这边帮您核算一下退回费用哈。\n----------------------------------\n提供一下哈'},
]

CASE_9503_CANDS = [
    {'msg_id': 'a1', 'time': 1798307000000, 'content': '您好亲亲，麻烦您打字发一下设备号（冲值号）给我哦~在设备背面二维码下方'},
    {'msg_id': 'a2', 'time': 1798307100000, 'content': '亲亲，您发一下这个支付的订购凭证给我，这边帮您核算一下退回费用哈。'},
]

CASE_NORMAL_FIRST_CANDS = [
    {'msg_id': 'n1', 'time': 1798307200000, 'content': '您好亲亲，麻烦您打字发一下设备号（冲值号）给我哦~在设备背面二维码下方'},
    {'msg_id': 'n2', 'time': 1798307300000, 'content': '亲，感谢您的等待，这边正在查询您的问题中，稍后查询好马上回复您~~'},
]


class CapSelf(g370.FakeSelf):
    def __init__(self):
        super().__init__()
        self.details = []

    def _settle(self, customer, status, reason, detail):
        self.details.append(detail)
        return super()._settle(customer, status, reason, detail)


def _run(exe, cands, first_charge='1', double_claim=False, ai_answers=None):
    co_v, co_j = g370.load_pyz_modules(exe)
    jev_mod, jg_fn, jev_state = g370.build_jev_module(co_j)
    run_verdict = g370.build_verdict_runner(co_v, jev_mod)
    v = g370.make_verdict(cands, first_charge=first_charge, same_day=False, anchor=cands[0]['msg_id'] if cands else '')
    v['reason'] = 'eligible_first_charge' if first_charge == '1' else 'eligible'
    if double_claim:
        v['double_claim'] = True
    fs = CapSelf()
    jev_state['post_calls'].clear()
    jev_state['ai_answers'] = ai_answers or {'m0': {'noul': 0.99}}
    run_verdict(fs, g370.FakeCustomer(), v)
    return v, fs, jev_state


def test_refund_scene_9986_blocked(exe):
    v, fs, st = _run(exe, CASE_9986_CANDS, first_charge='1', double_claim=True)
    assert v['eligible'] is False, f'refund-scene first_charge must be blocked: {v}'
    assert v['reason'] == 'invalid_no_guidance', f'unexpected reason: {v}'
    assert ((fs.details[0] or {}).get('guidance') or {}).get('error') == 'first_charge_refund_scene', fs.details
    assert len(fs._store.register_calls) == 0 and len(fs.submit_q) == 0 and len(fs.evidence_q) == 0, fs.__dict__
    assert ('invalid', 'invalid_no_guidance') in fs.settled, fs.settled
    assert 'manual' not in fs.bumps, fs.bumps
    assert len(st['post_calls']) == 0, 'refund scene must not call AI (even 0.99 cannot rescue)'
    print('[PASS] G1 998600618849 退费场景原文（首充+双记）→ invalid_no_guidance，零登记零提交零 manual')


def test_refund_scene_9503_blocked(exe):
    v, fs, st = _run(exe, CASE_9503_CANDS, first_charge='1', double_claim=False)
    assert v['eligible'] is False and v['reason'] == 'invalid_no_guidance', f'9503404792 refund text must be blocked: {v}'
    assert ((fs.details[0] or {}).get('guidance') or {}).get('error') == 'first_charge_refund_scene', fs.details
    assert len(fs._store.register_calls) == 0 and len(st['post_calls']) == 0
    print('[PASS] G2 真实退费文案（发支付凭证+核算退回费用）→ 拦截；不再因首充标记放行')


def test_normal_first_charge_still_ok(exe):
    # 反证: double_claim=True 本身不再触发拦截；无退费词的首充仍走兜底
    v, fs, st = _run(exe, CASE_NORMAL_FIRST_CANDS, first_charge='1', double_claim=True)
    assert v['eligible'] is True and v['reason'] == 'eligible_first_charge', f'normal first_charge regressed: {v}'
    assert ((fs.details[0] or {}).get('guidance') or {}).get('error') == 'first_charge_fallback_no_guide', fs.details
    assert len(fs._store.register_calls) == 1 and len(fs.submit_q) == 1, 'normal first_charge must still register'
    print('[PASS] G3 非退费首充（含 double_claim=True）仍 eligible_first_charge 正常登记提交')


def test_double_first_charge_guided_still_ok(exe):
    guide = [{'msg_id': 'g1', 'time': 1798237800000, 'content': '您这个套餐到期了，需要重新订购套餐才可以使用哈'}]
    v, fs, st = _run(exe, guide, first_charge='1', double_claim=True)
    assert v['eligible'] is True and v['reason'] == 'eligible_guided', f'guided first_charge must stay eligible_guided: {v}'
    assert len(fs._store.register_calls) == 1 and len(fs.submit_q) == 1
    print('[PASS] G4 确认引导优先（首充/双记不改变 eligible_guided 口径）')


def run_suite(exe_path=None):
    exe = exe_path or EXE_379
    test_refund_scene_9986_blocked(exe)
    test_refund_scene_9503_blocked(exe)
    test_normal_first_charge_still_ok(exe)
    test_double_first_charge_guided_still_ok(exe)
    return 4


if __name__ == '__main__':
    print('suite groups:', run_suite())
