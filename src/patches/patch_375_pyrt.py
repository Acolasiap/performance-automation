# -*- coding: utf-8 -*-
"""1.1.375 pyrt：否定陈述（没有/没/无/不需要+交易动作）纳入非引导判定 + 去掉 _finish_submit 多余 ledger_shots 上传。

铁律遵守：
1) 基线证明：改动前用 1.1.374 原版规则源备份 guide_rules_370.bak-20cases.py 与 base375/_finish_submit.py
   编译结果与 374 真实打包字节码逐一比对 co_code/co_names/co_varnames 完全一致，才允许应用增量。
2) 原位替换自包含嵌套纯函数 _is_confirmed_guide / _is_explanatory（freevars=()）：
   外层 _record_verdict 的 co_code / co_names / co_varnames / co_cellvars / 非 code 常量必须与 374 逐字节一致，
   _is_pay_guide 嵌套 code 逐字节不变（首充/自定义收款/366 规则零改动）。
3) 规则源只从权威路径 D:/2026-12-04-23-31-49/tests/guide_rules_370.py 读取；GOLDEN_CASES 只增不改（20->21）。
4) 每次 p339.rebuild 前重新 load_mod 取最新 ctx，构建后逐目标函数回读 co_code 断言；
   跑 370/371/373/374/375 全套真实打包字节码门禁全过才落盘。
5) 保留 custom_bridge.upload_screenshot_async 函数定义（verify_final 第 2 项仍检查函数存在），
   仅从 _finish_submit 移除调用，售后提交体 files 保持原生 build_evidence_files 单附件不变。
"""
import sys
import os
import types
import hashlib
import importlib.util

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

SRC = os.environ.get('PYRT_375_SRC', r'D:/upgrade_343/out/zhima-pyrt-374.exe')
OUT = os.environ.get('PYRT_375_OUT', r'D:/upgrade_343/out/zhima-pyrt-375.exe')
SRC_MD5 = 'b403cc75a08d53961b9b43833b855ed9'
BAK_RULES = r'D:/upgrade_343/manual_audit/guide_rules_370.bak-20cases.py'
BASE_FS375 = r'D:/upgrade_343/manual_audit/base375/_finish_submit.py'


def load_bak_rules():
    spec = importlib.util.spec_from_file_location('guide_rules_370_bak20_for_375', BAK_RULES)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert len(mod.GOLDEN_CASES) == 20
    return mod


def compile_src_fn(src, name):
    ns = {}
    exec(compile(src, '<p375_fn>', 'exec'), ns)
    return ns[name].__code__


def find_in(co, name, cls=None):
    cur = co
    if cls:
        cur = next(k for k in co.co_consts if isinstance(k, types.CodeType) and k.co_name == cls)
    for k in cur.co_consts:
        if isinstance(k, types.CodeType) and k.co_name == name:
            return k
    return next((k for k in co.co_consts if isinstance(k, types.CodeType) for k in [find_in(k, name, None)] if k is not None), None)


def find_nested_direct(co, name):
    hits = [k for k in co.co_consts if isinstance(k, types.CodeType) and k.co_name == name]
    assert len(hits) == 1, f'{name} direct child count={len(hits)}'
    return hits[0]


def assert_same_outer(a, b, label):
    assert a.co_code == b.co_code, f'{label} co_code changed'
    assert a.co_names == b.co_names, f'{label} co_names changed'
    assert a.co_varnames == b.co_varnames, f'{label} co_varnames changed'
    assert a.co_cellvars == b.co_cellvars, f'{label} co_cellvars changed'
    assert a.co_freevars == b.co_freevars, f'{label} co_freevars changed'
    assert a.co_flags == b.co_flags, f'{label} co_flags changed'
    ca = tuple(x for x in a.co_consts if not isinstance(x, types.CodeType))
    cb = tuple(x for x in b.co_consts if not isinstance(x, types.CodeType))
    assert ca == cb, f'{label} non-code consts changed'


def main():
    assert os.path.dirname(os.path.abspath(rules.__file__)) == r'D:\2026-12-04-23-31-49\tests', (
        f'rules loaded from wrong path: {rules.__file__}'
    )
    data = open(SRC, 'rb').read()
    md5 = hashlib.md5(data).hexdigest()
    assert md5 == SRC_MD5, f'SRC md5 mismatch: {md5} != {SRC_MD5}'

    bak = load_bak_rules()
    base_fs_src = open(BASE_FS375, encoding='utf-8').read()

    # ---------- 1. 基线等价证明（与 374 线上真实字节码逐字节比对） ----------
    co_v0, _ = load_mod(data, 'api_server.claim.runner.verdict')
    rv0 = find_in(co_v0, '_record_verdict')
    nest0 = {k.co_name: k for k in rv0.co_consts if isinstance(k, types.CodeType)}

    icg_old_co = compile_src_fn(bak.SRC_IS_CONFIRMED_GUIDE, '_is_confirmed_guide')
    iex_old_co = compile_src_fn(bak.SRC_IS_EXPLANATORY, '_is_explanatory')
    for label, compiled, live in (
        ('baseline _is_confirmed_guide', icg_old_co, nest0['_is_confirmed_guide']),
        ('baseline _is_explanatory', iex_old_co, nest0['_is_explanatory']),
    ):
        assert compiled.co_code == live.co_code and compiled.co_names == live.co_names and compiled.co_varnames == live.co_varnames, (
            f'{label} mismatch with 374 live bytecode'
        )

    jg_old_co = compile_src_fn(bak.SRC_JUDGE_GUIDANCE, 'judge_guidance')
    co_j0, _ = load_mod(data, 'api_server.jev')
    jg_live = find_in(co_j0, 'judge_guidance')
    assert jg_old_co.co_code == jg_live.co_code and jg_old_co.co_names == jg_live.co_names, 'baseline judge_guidance mismatch'

    co_s0, _ = load_mod(data, 'api_server.claim.runner.submit')
    fs_live = find_in(co_s0, '_finish_submit')
    fs_base_co = be.compile_for(fs_live, base_fs_src, '_finish_submit')
    assert fs_base_co.co_code == fs_live.co_code and fs_base_co.co_names == fs_live.co_names, 'baseline _finish_submit mismatch'
    print('[GATE] 基线等价证明通过：_is_confirmed_guide / _is_explanatory / judge_guidance / _finish_submit 与 374 线上 co_code 逐字节一致')

    # ---------- 2. 增量编译新目标 ----------
    icg_new = compile_src_fn(rules.SRC_IS_CONFIRMED_GUIDE, '_is_confirmed_guide')
    iex_new = compile_src_fn(rules.SRC_IS_EXPLANATORY, '_is_explanatory')
    assert icg_new.co_freevars == () and iex_new.co_freevars == (), 'nested guide functions must have freevars==()'
    # 注意：嵌套函数内部 any(... for ...) 生成器引用本函数局部变量会产生其自身的内部 cellvars（与 370 原版一致），
    # 关键约束是其 co_freevars 为空且不向 _record_verdict 索取闭包单元（由 assert_same_outer 断言外层 co_cellvars 不变）。

    jg_new = compile_src_fn(rules.SRC_JUDGE_GUIDANCE, 'judge_guidance')
    assert jg_new.co_freevars == () and jg_new.co_argcount == 2

    # _finish_submit 去掉成功态触发 upload_screenshot_async 块，其余逐字不动
    old_block = (
        "    if review_state in (constants.REVIEW_REGISTERED, constants.REVIEW_DOUBLE_REGISTERED):\n"
        "        try:\n"
        "            from .. import custom_bridge\n"
        "            _dev = str(row.get('device_no') or '')\n"
        "            custom_bridge.upload_screenshot_async(self._store, order_no, _dev, self._log)\n"
        "        except Exception:\n"
        "            pass\n"
    )
    assert base_fs_src.count(old_block) == 1, f'upload block count={base_fs_src.count(old_block)} != 1'
    fs_new_src = base_fs_src.replace(old_block, '', 1)
    fs_new = be.compile_for(fs_live, fs_new_src, '_finish_submit')
    assert 'upload_screenshot_async' not in fs_new.co_names and 'custom_bridge' not in fs_new.co_names
    for keep in ('record_submit_result', 'set_commission_outcome', 'set_customer_status', '_bump', '_merge_item_detail', 'log_event'):
        assert keep in fs_new.co_names, f'_finish_submit missing bookkeeping call {keep}'

    expected = {
        ('api_server.claim.runner.verdict', '_is_confirmed_guide'): icg_new,
        ('api_server.claim.runner.verdict', '_is_explanatory'): iex_new,
        ('api_server.jev', 'judge_guidance'): jg_new,
        ('api_server.claim.runner.submit', '_finish_submit'): fs_new,
    }

    # ---------- 3. 逐模块替换 + rebuild（每次重新 load_mod 取 ctx） ----------
    # 3a. verdict: 只原位替换两个嵌套函数，外层 _record_verdict co_code 必须不变
    mod_v = 'api_server.claim.runner.verdict'
    co_mod, ctx = load_mod(data, mod_v)
    assert count_code(co_mod, '_is_confirmed_guide') == 1 and count_code(co_mod, '_is_explanatory') == 1
    co_mod2 = replace_code_checked(co_mod, '_is_confirmed_guide', icg_new)
    co_mod2 = replace_code_checked(co_mod2, '_is_explanatory', iex_new)
    assert_only_targets_changed(co_mod, co_mod2, {'_is_confirmed_guide', '_is_explanatory'})
    rv_new_before_rebuild = find_in(co_mod2, '_record_verdict')
    assert_same_outer(rv_new_before_rebuild, rv0, '_record_verdict (pre-rebuild)')
    assert find_nested_direct(rv_new_before_rebuild, '_is_pay_guide').co_code == nest0['_is_pay_guide'].co_code
    data = p339.rebuild(data, mod_v, co_mod2, ctx[0], ctx[1], ctx[2], ctx[3], ctx[4], ctx[5], ctx[6])
    print(f'[BUILD] {mod_v} 原位替换 2 个嵌套纯函数完成，外层 _record_verdict co_code/cellvars 未变')

    # 3b. jev: judge_guidance
    mod_j = 'api_server.jev'
    co_jm, ctx_j = load_mod(data, mod_j)
    assert count_code(co_jm, 'judge_guidance') == 1
    co_jm2 = replace_code_checked(co_jm, 'judge_guidance', jg_new)
    assert_only_targets_changed(co_jm, co_jm2, {'judge_guidance'})
    data = p339.rebuild(data, mod_j, co_jm2, ctx_j[0], ctx_j[1], ctx_j[2], ctx_j[3], ctx_j[4], ctx_j[5], ctx_j[6])
    print(f'[BUILD] {mod_j} judge_guidance 替换完成')

    # 3c. submit: _finish_submit
    mod_s = 'api_server.claim.runner.submit'
    co_sm, ctx_s = load_mod(data, mod_s)
    assert count_code(co_sm, '_finish_submit') == 1
    co_sm2 = replace_code_checked(co_sm, '_finish_submit', fs_new)
    assert_only_targets_changed(co_sm, co_sm2, {'_finish_submit'})
    data = p339.rebuild(data, mod_s, co_sm2, ctx_s[0], ctx_s[1], ctx_s[2], ctx_s[3], ctx_s[4], ctx_s[5], ctx_s[6])
    print(f'[BUILD] {mod_s} _finish_submit 去除 ledger_shots 上传调用完成')

    # ---------- 4. 跨模块总回读 + 非目标断言 ----------
    for (mod, fn_name), new_co in expected.items():
        co_m, _ = load_mod(data, mod)
        rb = find_in(co_m, fn_name)
        assert rb is not None and rb.co_code == new_co.co_code, f'final co_code mismatch {mod}::{fn_name}'
        assert rb.co_names == new_co.co_names and rb.co_varnames == new_co.co_varnames

    co_v_final, _ = load_mod(data, mod_v)
    rv_final = find_in(co_v_final, '_record_verdict')
    assert_same_outer(rv_final, rv0, '_record_verdict (final exe)')
    assert find_nested_direct(rv_final, '_is_pay_guide').co_code == nest0['_is_pay_guide'].co_code
    nest_final = {k.co_name: k for k in rv_final.co_consts if isinstance(k, types.CodeType)}
    assert nest_final['_is_confirmed_guide'].co_code == icg_new.co_code
    assert nest_final['_is_explanatory'].co_code == iex_new.co_code
    assert nest_final['_is_confirmed_guide'].co_freevars == () and nest_final['_is_explanatory'].co_freevars == ()

    # custom_bridge.upload_screenshot_async 函数定义保留不动
    co_cb_final, _ = load_mod(data, 'api_server.claim.custom_bridge')
    co_cb_old, _ = load_mod(open(SRC, 'rb').read(), 'api_server.claim.custom_bridge')
    assert find_in(co_cb_final, 'upload_screenshot_async').co_code == find_in(co_cb_old, 'upload_screenshot_async').co_code
    print('[GATE] 最终 pyrt 4 个目标函数回读 co_code 一致；_record_verdict 外层/_is_pay_guide/custom_bridge 零改动')

    # ---------- 5. 从产出文件跑全套真实字节码门禁 ----------
    sys.path.insert(0, r'D:/2026-12-04-23-31-49/tests')
    import test_pyrt_370_guide as g370
    import test_pyrt_371_goto as g371
    import test_pyrt_373_leak as l373
    import test_pyrt_374_no_manual as t374
    import test_pyrt_375_negation as t375

    tmp_out = OUT + '.tmp'
    open(tmp_out, 'wb').write(data)
    n_g = g370.run_suite(tmp_out)
    assert n_g == 21, f'expected 21 golden cases, got {n_g}'
    n_371 = g371.run_suite(tmp_out)
    l373.run_all(tmp_out)
    n_374 = t374.run_suite(tmp_out)
    n_375 = t375.run_suite(tmp_out)
    print(f'[GATE] 全部门禁通过：370 golden={n_g}, 371 groups={n_371}, 373=OK, 374 groups={n_374}, 375 groups={n_375}')
    os.replace(tmp_out, OUT)
    print(f'[DONE] pyrt 375 written: {OUT} size={len(data)} md5={hashlib.md5(data).hexdigest()}')


if __name__ == '__main__':
    main()
