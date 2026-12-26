# -*- coding: utf-8 -*-
"""1.1.373 pyrt：修复捡漏 `_leak_candidates` 把 `outcome` 错读为 `commission_type` 导致全表跳过、捡漏恒 0 待办。

根因：1.1.346 `patch_346_leak_skip.py` 写成 `_outcome = str(row.get('commission_type') or '')`，
而 `commission_rows()` 是 `SELECT * FROM auto_commission_rows`，dict 里 `commission_type` 是 '线上订单'、
真正的判定结局列是 `outcome`。于是 `_outcome not in ('', 'pending', 'failed')` 恒为 True，所有台账行
（包括 decided_at=None 从未判过的 pending 行）都被当成「已扫过」跳过（843 行全排除、待办恒 0）。

修法（零控制流改动）：仅将 `_leak_candidates` 的 co_consts 中唯一的字符串常量 'commission_type'
原位替换为 'outcome'，co_code 逐字节不变，模块内其余所有函数子树完全不变。
"""
import sys
import types
import hashlib

assert sys.version_info[:2] == (3, 12), f'need python 3.12, got {sys.version}'
sys.path[:0] = ['D:/2026-12-04-23-31-49', 'D:/2026-12-04-23-31-49/tests', 'D:/upgrade_343']
from patch_io import env_path, write_output
import patch_339_pickup as p339
import patch_deterministic_guide as v12
from patch_368_pyrt import load_mod, assert_only_targets_changed

SRC = env_path('PYRT_371_SRC', r'D:/upgrade_343/out/zhima-pyrt-371.exe')
OUT = env_path('PYRT_373_OUT', r'D:/upgrade_343/out/zhima-pyrt-373.exe')
SRC_MD5 = '80925ad37a4169eb453fa8cb15190953'
MOD_LEAK = 'api_server.claim.runner.leak_flow'


def main():
    data = open(SRC, 'rb').read()
    assert hashlib.md5(data).hexdigest() == SRC_MD5, 'SRC md5 mismatch'

    co_m, ctx = load_mod(data, MOD_LEAK)
    lc_old = v12.find_code(co_m, '_leak_candidates')
    assert lc_old is not None

    new_consts = []
    replaced = 0
    for k in lc_old.co_consts:
        if k == 'commission_type' and isinstance(k, str):
            new_consts.append('outcome')
            replaced += 1
        else:
            new_consts.append(k)
    assert replaced == 1, f'expected 1 occurrence of commission_type const, got {replaced}'

    lc_new = lc_old.replace(co_consts=tuple(new_consts))
    assert lc_new.co_code == lc_old.co_code, 'co_code must NOT change'

    # 替换模块内唯一 _leak_candidates
    cnt_box = [0]
    def _rep_tree(c):
        out = []
        for k in c.co_consts:
            if isinstance(k, types.CodeType):
                if k.co_name == '_leak_candidates':
                    out.append(lc_new)
                    cnt_box[0] += 1
                else:
                    out.append(_rep_tree(k))
            else:
                out.append(k)
        return c.replace(co_consts=tuple(out))
    co_m2 = _rep_tree(co_m)
    assert cnt_box[0] == 1, f'_leak_candidates count={cnt_box[0]}'

    # 除 _leak_candidates 自身子树外，模块所有其他函数完全一致
    assert_only_targets_changed(co_m, co_m2, {'_leak_candidates'})

    data = p339.rebuild(data, MOD_LEAK, co_m2, ctx[0], ctx[1], ctx[2], ctx[3], ctx[4], ctx[5], ctx[6])

    # 落盘回读硬校验
    co_chk, _ = load_mod(data, MOD_LEAK)
    f_chk = v12.find_code(co_chk, '_leak_candidates')
    assert f_chk is not None
    assert f_chk.co_code == lc_old.co_code, 'persisted co_code differs!'
    non_code = [k for k in f_chk.co_consts if not isinstance(k, types.CodeType)]
    assert 'outcome' in non_code and 'commission_type' not in non_code, f'persisted consts wrong: {non_code}'

    write_output(OUT, data)

    # 门禁回归：370 引导金标 + 371 主轮回退冷却
    sys.path.insert(0, r'D:/2026-12-04-23-31-49/tests')
    import test_pyrt_370_guide as g370
    import test_pyrt_371_goto as g371
    g370.run_suite(OUT)
    g371.run_suite(OUT)
    print('pyrt 373 written', OUT, 'size=', len(data), 'md5=', hashlib.md5(data).hexdigest(),
          '| single const slot commission_type->outcome OK | 370+371 gates PASS')


if __name__ == '__main__':
    main()
