# -*- coding: utf-8 -*-
"""1.1.379 pyrt：退费场景（聊天含退款/退回费用/核算退回/退费）即使奇成标首充，也不得走首充免引导兜底。

背景（2026-12-28）：998600618849 / MH27122711575378004，客户之前订购过套餐，
本次重新订购被奇成后台误判为「首充」，聊天 4 条候选全是「单网补差升级双网 /
发支付凭证核算退回费用」；因为 first_charge='1' 走到了「首充免引导兜底」分支，
保留 eligible=True 被提交（double_registered）。用户已手动撤回并明确：
该客户是退费场景，不能算可提交业绩；不是“双记单不适用首充兜底”。

第一性原理：
- 首充免引导兜底是给「真实首充、客服没留标准引导话术」的宽容；
- 一旦聊天明确是退费/退款场景（核算退回费用/申请退款/退费），说明不是正常首充成交，
  首充标记不可信（本例即续费/升级被奇成误标首充），必须 fail-closed 判 invalid_no_guidance；
- 因此唯一改动：_record_verdict 首充分支内先扫描候选是否含退费词（退款/退回费用/核算退回/退费），
  命中则直接 invalid_no_guidance（error='first_charge_refund_scene'，不走 AI）；
  非退费首充兜底完全不变，双记与否不作判定条件。

安全基线：
1) 用 378 真实打包字节码重建 _record_verdict（base374/record_verdict.py + 374 改造 +
   tests/guide_rules_370.py 375 规则嵌套函数），先证明与 378 实包 sem_eq 完全一致；
2) 只改首充分支，逐字段断言签名/co_names/嵌套函数 / 非目标模块不变；
3) p339.rebuild 前后 load_mod 回读，跑全套 370/371/373/374/375/376/378/379 真实字节码门禁。
"""
import sys
import os
import types
import textwrap
import hashlib

assert sys.version_info[:2] == (3, 12), 'must use D:/py312/python.exe (3.12)'

sys.path[:0] = [
    r'D:/2026-12-04-23-31-49/tests',
    r'D:/upgrade_343/manual_audit',
    r'D:/2026-12-04-23-31-49',
    r'D:/upgrade_343',
]

import co_utils as u
import base_equiv as be
import guide_rules_370 as rules
from patch_368_pyrt import load_mod, replace_code_checked, count_code, assert_only_targets_changed
import patch_339_pickup as p339
import patch_374_pyrt as p374

SRC = os.environ.get('PYRT_379_SRC', r'D:/upgrade_343/out/zhima-pyrt-378.exe')
OUT = os.environ.get('PYRT_379_OUT', r'D:/upgrade_343/out/zhima-pyrt-379.exe')
SRC_MD5 = '55f21fc07cb8c4285b580c73bec7b4e9'
MOD = 'api_server.claim.runner.verdict'


def find_in(co, name):
    if co.co_name == name:
        return co
    for k in co.co_consts:
        if isinstance(k, types.CodeType):
            r = find_in(k, name)
            if r is not None:
                return r
    return None


def indent8(s):
    s = textwrap.dedent(s).strip('\n')
    return '\n'.join(('        ' + l if l.strip() else '') for l in s.split('\n'))


def build_cur_source():
    base = be.load_baseline_src('record_verdict')
    legacy = p374.build_record_verdict(base)
    ia = legacy.find('        def _is_confirmed_guide(m):')
    ib = legacy.find('        def _is_explanatory(m):')
    ic = legacy.find('        _hit = next(')
    assert 0 <= ia < ib < ic, (ia, ib, ic)
    return (
        legacy[:ia]
        + indent8(rules.SRC_IS_CONFIRMED_GUIDE)
        + '\n'
        + indent8(rules.SRC_IS_EXPLANATORY)
        + '\n'
        + legacy[ic:]
    )


def strip_ann_flag_deep(c):
    consts = []
    for k in c.co_consts:
        if isinstance(k, types.CodeType):
            consts.append(strip_ann_flag_deep(k))
        else:
            consts.append(k)
    return c.replace(co_flags=c.co_flags & ~0x1000000, co_consts=tuple(consts))


def fix_guide_nested(rv):
    consts = []
    for k in rv.co_consts:
        if isinstance(k, types.CodeType) and k.co_name in ('_is_confirmed_guide', '_is_explanatory'):
            consts.append(strip_ann_flag_deep(k))
        else:
            consts.append(k)
    return rv.replace(co_consts=tuple(consts))


def main():
    assert os.path.dirname(os.path.abspath(rules.__file__)) == r'D:\2026-12-04-23-31-49\tests', (
        f'rules loaded from wrong path: {rules.__file__}'
    )
    data = open(SRC, 'rb').read()
    md5 = hashlib.md5(data).hexdigest()
    assert md5 == SRC_MD5, f'SRC md5 mismatch: {md5} != {SRC_MD5}'

    # ---------- 1. 基线等价证明 ----------
    co_mod0, ctx = load_mod(data, MOD)
    live = find_in(co_mod0, '_record_verdict')
    assert live is not None
    src_cur = build_cur_source()
    co_cur = fix_guide_nested(be.compile_for(live, src_cur, '_record_verdict'))
    assert be.sem_eq(co_cur, live), 'baseline _record_verdict rebuild not equivalent to 378 live bytecode'
    print('[GATE] 378 _record_verdict 基线重建与实包严格等价')

    # ---------- 2. 最小改动：首充分支内退费场景直判 invalid_no_guidance（不靠 AI 兜底） ----------
    old_block = (
        "        elif not _is_custom and str(verdict.get('first_charge') or '') == '1':\n"
        "            detail['guidance'] = {'available': True, 'guided': False, 'probability': 0.0, 'msg_id': '', 'error': 'first_charge_fallback_no_guide'}\n"
    )
    new_block = (
        "        elif not _is_custom and str(verdict.get('first_charge') or '') == '1':\n"
        "            _refund_hit = False\n"
        "            for _m in _cands:\n"
        "                _t = str(_m.get('content') or '')\n"
        "                if '退款' in _t or '退回费用' in _t or '核算退回' in _t or '退费' in _t:\n"
        "                    _refund_hit = True\n"
        "                    break\n"
        "            if _refund_hit:\n"
        "                verdict['eligible'] = False\n"
        "                verdict['guidance_required'] = False\n"
        "                reason = claim_verify.REASON_INVALID_NO_GUIDANCE\n"
        "                verdict['reason'] = reason\n"
        "                detail['guidance'] = {'available': True, 'guided': False, 'probability': 0.0, 'msg_id': '', 'error': 'first_charge_refund_scene'}\n"
        "            else:\n"
        "                detail['guidance'] = {'available': True, 'guided': False, 'probability': 0.0, 'msg_id': '', 'error': 'first_charge_fallback_no_guide'}\n"
    )
    assert src_cur.count(old_block) == 1, f'old first_charge block count={src_cur.count(old_block)}'
    src_new = src_cur.replace(old_block, new_block, 1)
    new_co = fix_guide_nested(be.compile_for(live, src_new, '_record_verdict'))
    assert new_co.co_argcount == live.co_argcount and new_co.co_cellvars == live.co_cellvars and new_co.co_freevars == live.co_freevars
    assert new_co.co_varnames[:live.co_argcount] == live.co_varnames[:live.co_argcount], 'positional arg names changed'
    assert new_co.co_names == live.co_names, 'co_names must stay identical'
    ca = [x for x in new_co.co_consts if not isinstance(x, types.CodeType)]
    cb = [x for x in live.co_consts if not isinstance(x, types.CodeType)]
    expected_new_consts = {'退款', '退回费用', '核算退回', '退费', 'first_charge_refund_scene', 'content'}
    assert set(ca) - set(cb) == expected_new_consts and not (set(cb) - set(ca)), (
        f'co_consts set delta unexpected: {set(ca) - set(cb)} / {set(cb) - set(ca)}'
    )
    na = {k.co_name: k for k in new_co.co_consts if isinstance(k, types.CodeType)}
    nb = {k.co_name: k for k in live.co_consts if isinstance(k, types.CodeType)}
    assert list(na.keys()) == list(nb.keys()), 'nested code object list/order changed'
    for nm in ('_is_pay_guide', '_is_confirmed_guide', '_is_explanatory'):
        assert na[nm].co_code == nb[nm].co_code, f'nested {nm} code changed'
    assert new_co.co_code != live.co_code

    # ---------- 3. 替换 + rebuild + 回读 ----------
    co_mod1 = replace_code_checked(co_mod0, '_record_verdict', new_co)
    assert_only_targets_changed(co_mod0, co_mod1, {'_record_verdict'})
    data = p339.rebuild(data, MOD, co_mod1, ctx[0], ctx[1], ctx[2], ctx[3], ctx[4], ctx[5], ctx[6])
    rb = find_in(load_mod(data, MOD)[0], '_record_verdict')
    assert rb is not None and rb.co_code == new_co.co_code, 'readback co_code mismatch'
    print('[BUILD] _record_verdict 退费场景首充门禁写入并回读通过')

    # ---------- 4. 全套真实字节码门禁 ----------
    sys.path.insert(0, r'D:/2026-12-04-23-31-49/tests')
    import test_pyrt_370_guide as g370
    import test_pyrt_371_goto as g371
    import test_pyrt_373_leak as l373
    import test_pyrt_374_no_manual as t374
    import test_pyrt_375_negation as t375
    import test_pyrt_376_tiered_leak as t376
    import test_pyrt_378_new_order_reconcile as t378
    import test_pyrt_379_refund_first_charge as t379

    tmp_out = OUT + '.tmp'
    open(tmp_out, 'wb').write(data)
    n_g = g370.run_suite(tmp_out)
    assert n_g == 21
    n_371 = g371.run_suite(tmp_out)
    l373.run_all(tmp_out)
    n_374 = t374.run_suite(tmp_out)
    n_375 = t375.run_suite(tmp_out)
    n_376 = t376.run_suite(tmp_out)
    n_378 = t378.run_suite(tmp_out)
    n_379 = t379.run_suite(tmp_out)
    print(f'[GATE] 全部字节码门禁通过：370={n_g}, 371={n_371}, 373=OK, 374={n_374}, 375={n_375}, 376={n_376}, 378={n_378}, 379={n_379}')
    os.replace(tmp_out, OUT)
    print(f'[DONE] pyrt 379 written: {OUT} size={len(data)} md5={hashlib.md5(data).hexdigest()}')


if __name__ == '__main__':
    main()
