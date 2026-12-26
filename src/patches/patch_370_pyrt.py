# -*- coding: utf-8 -*-
"""1.1.370 pyrt：根治「非订购教程/引号名词被误判为引导并提交」（基于 369，md5 0b0d58e5…）。

根因：
- 1.1.366 用旧快照 record_verdict_365_baseline.py.txt 整函数覆盖 _record_verdict，冲掉了 1.1.356 已拍板的
  21 个硬负面词（上网手机号验证/网络设置/切卡等）与引号剥离，且 _pos 混入纯名词「套餐订购/套餐订购页面」。
- 另一独立入口 jev.judge_guidance（云端 AI 打分，is_enabled 恒 True）对候选消息不做非引导过滤，
  AI 也可能把「套餐页面/修改密码/验证教程」类消息高分判成引导。

本补丁严格只原位替换 3 个自包含 code 对象（co_consts 槽位不变、外层 co_code/cellvars 字节级零改动）：
1) verdict._record_verdict 内嵌 _is_confirmed_guide：365 原 31 个动作型 _pos + 21 硬负面词 + 引号剥离
   + 教程特征/否定劝阻/无交易动作词否决。
2) verdict._record_verdict 内嵌 _is_explanatory：与非引导口径一致（全为非引导候选时直接判 invalid_no_guidance 去星，
   不占用 AI 也不落 manual 积压；首充分支在其之前，首充无引导仍保留 eligible_first_charge 兜底，完全不变）。
3) jev.judge_guidance：进 AI 前按同一非引导口径过滤 candidates，全部被过滤时直接返回 available=True, guided=False；
   打分、阈值、异常返回 available=False 的原逻辑逐行保持等价。

构建末尾直接从产出字节码跑 19 条金标正反例，不过则不写出文件。
"""
import sys
import types
import hashlib

assert sys.version_info[:2] == (3, 12), f'must run with python 3.12, got {sys.version}'

sys.path[:0] = ['D:/2026-12-04-23-31-49', 'D:/2026-12-04-23-31-49/tests', 'D:/upgrade_343']
from patch_io import env_path, write_output
import patch_339_pickup as p339
import patch_deterministic_guide as v12
from patch_368_pyrt import load_mod, replace_code_checked, count_code, assert_only_targets_changed, compile_fn as _cfn
import guide_rules_370 as rules

SRC = env_path('PYRT_369_SRC', r'D:/upgrade_343/out/zhima-pyrt-369.exe')
OUT = env_path('PYRT_370_OUT', r'D:/upgrade_343/out/zhima-pyrt-370.exe')
SRC_MD5 = '0b0d58e56fc0c77aae4b9c723139b703'

MOD_VERDICT = 'api_server.claim.runner.verdict'
MOD_JEV = 'api_server.jev'


def compile_370(src, name):
    ns = {}
    exec(compile('from __future__ import annotations\n' + src.strip(), '<guide_rules_370>', 'exec'), ns)
    return ns[name].__code__


def check_self_contained(co, argcount):
    assert co.co_argcount == argcount, f'{co.co_name} argcount={co.co_argcount} != {argcount}'
    assert co.co_kwonlyargcount == 0, f'{co.co_name} kwonlyargcount={co.co_kwonlyargcount}'
    assert co.co_freevars == (), f'{co.co_name} freevars={co.co_freevars} must be empty'


def run_predicate_golden(co_verdict):
    fv = v12.find_code(co_verdict, '_record_verdict')
    assert fv is not None
    fg = v12.find_code(fv, '_is_confirmed_guide')
    fe = v12.find_code(fv, '_is_explanatory')
    assert fg is not None and fe is not None
    g = types.FunctionType(fg, {'str': str, 'any': any})
    e = types.FunctionType(fe, {'str': str, 'any': any, 'bool': bool})
    errs = []
    for cid, desc, text in rules.GOLDEN_CASES:
        m = {'content': text}
        got_g = g(m)
        got_e = e(m)
        want = cid.startswith('pos_')
        if got_g is not want:
            errs.append(f'{cid} _is_confirmed_guide={got_g}, want {want} ({desc})')
        if not want and got_e is not True:
            errs.append(f'{cid} _is_explanatory={got_e}, want True ({desc})')
        if want and got_e is not False:
            errs.append(f'{cid} _is_explanatory={got_e}, want False for pos ({desc})')
    assert not errs, 'golden predicate failures:\n' + '\n'.join(errs)


def main():
    data = open(SRC, 'rb').read()
    assert hashlib.md5(data).hexdigest() == SRC_MD5, 'SRC md5 mismatch'

    # 1) verdict._record_verdict 的两个嵌套纯函数原位替换（外层 co_code 零改动）
    co_v, ctx_v = load_mod(data, MOD_VERDICT)
    rv_old = v12.find_code(co_v, '_record_verdict')
    assert rv_old is not None

    new_g = compile_370(rules.SRC_IS_CONFIRMED_GUIDE, '_is_confirmed_guide')
    new_e = compile_370(rules.SRC_IS_EXPLANATORY, '_is_explanatory')
    check_self_contained(new_g, 1)
    check_self_contained(new_e, 1)

    assert count_code(co_v, '_is_confirmed_guide') == 1
    assert count_code(co_v, '_is_explanatory') == 1
    # 先只换这两个嵌套子函数名（它们只出现在 _record_verdict 内）
    co_v2 = replace_code_checked(co_v, '_is_confirmed_guide', new_g)
    co_v2 = replace_code_checked(co_v2, '_is_explanatory', new_e)
    assert_only_targets_changed(co_v, co_v2, {'_is_confirmed_guide', '_is_explanatory'})

    rv_new = v12.find_code(co_v2, '_record_verdict')
    assert rv_new.co_code == rv_old.co_code, '_record_verdict outer co_code changed!'
    assert rv_new.co_cellvars == rv_old.co_cellvars, '_record_verdict cellvars changed!'
    assert rv_new.co_names == rv_old.co_names and rv_new.co_varnames == rv_old.co_varnames

    # 先在内存跑一遍金标再 rebuild
    run_predicate_golden(co_v2)
    data = p339.rebuild(data, MOD_VERDICT, co_v2, ctx_v[0], ctx_v[1], ctx_v[2], ctx_v[3], ctx_v[4], ctx_v[5], ctx_v[6])

    # 2) jev.judge_guidance 原位替换（带 defaults/annotations 由模块 MAKE_FUNCTION 提供，新 code argcount=2 对齐）
    co_j, ctx_j = load_mod(data, MOD_JEV)
    new_jg = compile_370(rules.SRC_JUDGE_GUIDANCE, 'judge_guidance')
    check_self_contained(new_jg, 2)
    assert count_code(co_j, 'judge_guidance') == 1
    # 核验模块顶层为 judge_guidance 传入的 defaults 确为 (None,)
    import dis as _dis
    _ins = list(_dis.get_instructions(co_j))
    for _i, _x in enumerate(_ins):
        if _x.opname == 'STORE_NAME' and _x.argval == 'judge_guidance':
            _prev_consts = [_ins[_j].argval for _j in range(max(0, _i - 40), _i) if _ins[_j].opname == 'LOAD_CONST' and isinstance(_ins[_j].argval, tuple)]
            assert (None,) in _prev_consts, f'defaults tuple (None,) not found before judge_guidance: {_prev_consts}'
    co_j2 = replace_code_checked(co_j, 'judge_guidance', new_jg)
    assert_only_targets_changed(co_j, co_j2, {'judge_guidance'})
    data = p339.rebuild(data, MOD_JEV, co_j2, ctx_j[0], ctx_j[1], ctx_j[2], ctx_j[3], ctx_j[4], ctx_j[5], ctx_j[6])

    # 回读校验：从新 exe 字节中重新解包验证真实落盘字节码
    co_v_chk, _ = load_mod(data, MOD_VERDICT)
    co_j_chk, _ = load_mod(data, MOD_JEV)
    assert v12.find_code(co_v_chk, '_is_confirmed_guide').co_code == new_g.co_code
    assert v12.find_code(co_v_chk, '_is_explanatory').co_code == new_e.co_code
    assert v12.find_code(co_j_chk, 'judge_guidance').co_code == new_jg.co_code
    assert v12.find_code(co_v_chk, '_record_verdict').co_code == rv_old.co_code
    run_predicate_golden(co_v_chk)

    write_output(OUT, data)
    print('pyrt 370 written', OUT, 'size=', len(data), 'md5=', hashlib.md5(data).hexdigest(),
          f'golden predicates {len(rules.GOLDEN_CASES)}/{len(rules.GOLDEN_CASES)} PASS on reloaded PYZ bytecode')


if __name__ == '__main__':
    main()
