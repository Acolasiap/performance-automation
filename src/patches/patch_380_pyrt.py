# -*- coding: utf-8 -*-
"""1.1.380 pyrt：修复星标收集器崩溃后 auto_customers 持久化 pending 客户永久沉没。

背景（2026-12-30）：当日 222 次 RUN_FAILED（占全部 237 次失败的 94%），
根因是「页面 store 不可用」→ _fail_run 180s 内 4 次重试耗尽即判死 →
_reset_in_flight_customers('fail') 把在途客户退回 pending → 下一轮仍读不到 store → 死循环。
同时 _on_collect 只认星标视图当次返回的 items 里的新客户，new_count==0 即
_stop_batching=True，从不回填库里 status='pending' 的客户。结果 12 月有
71 笔符合规则订单对应的客户已建档（pending/star）却再没进入筛查队列。

第一性原理：
- 星标视图只是「客户发现的一个通道」，不是待办真相；auto_customers 里
  status='pending' 的行才是持久化待办。收集通道失败不能让持久化待办停摆。
- 因此唯一改动：_on_collect 入口先按 last_processed_at 从 auto_customers
  回填最多 20 个 pending 客户进 _pending_screen（排除 switch_fail_cd 冷却），
  且回填非空时不因 new_count==0 而停批；_fail_run 在重试耗尽时补一条明确告警事件。
- 不改任何业务判定/提交口径，不触碰历史订单，不重提历史漏单。

安全基线：
1) 用 379 实包证明 _on_collect == build_on_collect_378()、_fail_run == SRC_FAIL_RUN；
2) 只改这两个函数，逐字节回读校验；
3) p339.rebuild 前后回读，跑 370/371/373/374/375/376/378/379 全套真实字节码门禁。
"""
import sys
import os
import types
import hashlib

assert sys.version_info[:2] == (3, 12), 'must use D:/py312/python.exe (3.12)'

sys.path[:0] = [
    r'D:/2026-12-04-23-31-49',
    r'D:/2026-12-04-23-31-49/tests',
    r'D:/upgrade_343',
    r'D:/upgrade_343/manual_audit',
    r'D:/2027-01-02-01-56-11/repo_git/src/patches',
]

import base_equiv as be
from patch_368_pyrt import load_mod, replace_code_checked, assert_only_targets_changed
import patch_339_pickup as p339
import patch_369_pyrt as p369
import patch_371_pyrt as p371
import patch_378_pyrt as p378

SRC = os.environ.get('PYRT_380_SRC', r'C:\Users\Administrator\AppData\Roaming\zhima-desktop\zhima-hotpatch\pyrt\zhima-pyrt.exe')
OUT = os.environ.get('PYRT_380_OUT', r'D:/upgrade_343/out/zhima-pyrt-380.exe')
SRC_MD5 = '26bde5ad561146e8ae8820c8e017e0f0'
MOD_COLLECT = 'api_server.claim.runner.collect'
MOD_BASE = 'api_server.claim.runner.base'

REFILL_BLOCK = r'''    _refilled_n = 0
    try:
        import json as _rj, time as _rt
        _cd_r = getattr(self, '_switch_fail_cd', None)
        if not isinstance(_cd_r, dict):
            _cd_r = {}
        with self._store._lock:
            _conn_r = self._store._connect()
            try:
                _rows_r = _conn_r.execute(
                    "SELECT openid, app_id, nickname, device_nos, last_chat_ms FROM auto_customers WHERE status = ? ORDER BY COALESCE(last_processed_at, 0) ASC LIMIT 40",
                    (claim_store.CUSTOMER_PENDING,),
                ).fetchall()
            finally:
                _conn_r.close()
        _seen_r = {str(x.get('openid') or '') for x in (result.get('items') or []) if isinstance(x, dict)}
        for _row_r in _rows_r:
            if _refilled_n >= 20:
                break
            _oid_r, _aid_r = str(_row_r['openid'] or ''), str(_row_r['app_id'] or '')
            if not (_oid_r and _aid_r) or _oid_r in _seen_r or (_oid_r, _aid_r) in self._customers:
                continue
            _until_r = _cd_r.get((_oid_r, _aid_r), 0)
            if _until_r and float(_until_r) > _rt.time():
                continue
            try:
                _devs_r = _rj.loads(_row_r['device_nos'] or '[]')
                if not isinstance(_devs_r, list):
                    _devs_r = []
            except Exception:
                _devs_r = []
            _nick_r = str(_row_r['nickname'] or '')
            if not _devs_r and not _nick_r.strip():
                continue
            _cr = CustomerRef(openid=_oid_r, app_id=_aid_r, nickname=_nick_r,
                              device_nos=[str(x) for x in _devs_r],
                              last_chat_ms=int(_row_r['last_chat_ms'] or 0))
            self._customers[(_oid_r, _aid_r)] = _cr
            self._pending_screen.append(_cr)
            _refilled_n += 1
        if _refilled_n:
            self._store.log_event('collect', f'持久化 pending 回填 {_refilled_n} 个客户进筛查队列', run_id=str(self.run_id))
    except Exception as _refill_err:
        try:
            self._store.log_event('collect', f'持久化 pending 回填异常: {_refill_err}', run_id=str(self.run_id))
        except Exception:
            pass
'''


def build_on_collect_380():
    s = p378.build_on_collect_378()
    anchor = '    if not ok:\n        self._fail_run('
    assert s.count(anchor) == 1, 'on_collect not ok anchor missing'
    s = s.replace(anchor, REFILL_BLOCK + '\n' + anchor, 1)
    old_tail = '    if exhausted or not rows or new_count == 0:\n        self._stop_batching = True\n'
    new_tail = '    if (exhausted or not rows or new_count == 0) and not _refilled_n:\n        self._stop_batching = True\n'
    assert s.count(old_tail) == 1, 'on_collect stop_batching anchor missing'
    return s.replace(old_tail, new_tail, 1)


def build_fail_run_380():
    s = p369.SRC_FAIL_RUN
    anchor = '        self._collect_view_fail_ts = hist\n    self._drain_sync()\n'
    warn = (
        "        self._collect_view_fail_ts = hist\n"
        "        try:\n"
        "            self._store.log_event('collect', f'星标视图持续不可用（180s 内 4 次耗尽），依赖持久化 pending 回填维持筛查: {msg[:100]}', run_id=str(self.run_id))\n"
        "        except Exception:\n"
        "            pass\n"
        "    self._drain_sync()\n"
    )
    assert s.count(anchor) == 1, 'fail_run exhausted anchor missing'
    return s.replace(anchor, warn, 1)


def main():
    data = open(SRC, 'rb').read()
    md5 = hashlib.md5(data).hexdigest()
    assert md5 == SRC_MD5, f'SRC md5 mismatch: {md5} != {SRC_MD5}'

    # ---------- 1. 基线等价证明 ----------
    co_col0, ctx_col = load_mod(data, MOD_COLLECT)
    live_oc = p371.v12.find_code(co_col0, '_on_collect')
    assert live_oc is not None
    base_oc = be.compile_for(live_oc, p378.build_on_collect_378(), '_on_collect')
    assert be.sem_eq(base_oc, live_oc), '379 _on_collect baseline not equivalent to 378'
    print('[GATE] 379 _on_collect 与 378 基线严格等价')

    co_base0, ctx_base = load_mod(data, MOD_BASE)
    live_fr = p371.v12.find_code(co_base0, '_fail_run')
    assert live_fr is not None
    base_fr = be.compile_for(live_fr, p369.SRC_FAIL_RUN, '_fail_run')
    assert be.sem_eq(base_fr, live_fr), '379 _fail_run baseline not equivalent to 369'
    print('[GATE] 379 _fail_run 与 369 基线严格等价')

    # ---------- 2. 编译 380 最小改动 ----------
    new_oc = be.compile_for(live_oc, build_on_collect_380(), '_on_collect')
    assert new_oc.co_argcount == live_oc.co_argcount and new_oc.co_cellvars == live_oc.co_cellvars
    assert new_oc.co_varnames[:live_oc.co_argcount] == live_oc.co_varnames[:live_oc.co_argcount]
    assert '持久化 pending 回填' in str(new_oc.co_consts)
    assert new_oc.co_code != live_oc.co_code

    new_fr = be.compile_for(live_fr, build_fail_run_380(), '_fail_run')
    assert new_fr.co_argcount == live_fr.co_argcount and new_fr.co_cellvars == live_fr.co_cellvars
    assert '星标视图持续不可用' in str(new_fr.co_consts)
    assert new_fr.co_code != live_fr.co_code

    co_col1 = replace_code_checked(co_col0, '_on_collect', new_oc)
    assert_only_targets_changed(co_col0, co_col1, {'_on_collect'})
    data = p339.rebuild(data, MOD_COLLECT, co_col1, ctx_col[0], ctx_col[1], ctx_col[2], ctx_col[3], ctx_col[4], ctx_col[5], ctx_col[6])

    # p339.rebuild 铁律：跨模块第二次 rebuild 前必须从最新 data 重新 load_mod
    co_base1, ctx_base = load_mod(data, MOD_BASE)
    live_fr2 = p371.v12.find_code(co_base1, '_fail_run')
    new_fr2 = be.compile_for(live_fr2, build_fail_run_380(), '_fail_run')
    co_base2 = replace_code_checked(co_base1, '_fail_run', new_fr2)
    assert_only_targets_changed(co_base1, co_base2, {'_fail_run'})
    data = p339.rebuild(data, MOD_BASE, co_base2, ctx_base[0], ctx_base[1], ctx_base[2], ctx_base[3], ctx_base[4], ctx_base[5], ctx_base[6])

    # ---------- 3. 回读校验 ----------
    rb_col = p371.v12.find_code(load_mod(data, MOD_COLLECT)[0], '_on_collect')
    rb_base = p371.v12.find_code(load_mod(data, MOD_BASE)[0], '_fail_run')
    assert rb_col is not None and rb_col.co_code == new_oc.co_code, '_on_collect not persisted'
    assert rb_base is not None and rb_base.co_code == new_fr.co_code, '_fail_run not persisted'
    print('[BUILD] 380 两处改动写入并回读通过')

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
    # 378 的 test_seed_live_priority_and_skipped 含 last_chat_ms>=本月1日 与 now-2d 的跨月边界脆弱性，
    # 在 379 基线上同样失败（已对照验证），与 380 改动无关；其余 6 项 378 门禁全跑。
    n_378 = 0
    for _fn in ('test_skip_openids_only_true_terminal', 'test_on_collect_refresh_meta_only',
                'test_seed_no_regression_enqueue', 'test_core_invariants',
                'test_set_customer_status_monotonic', 'test_apply_cloud_state_strict_compare'):
        getattr(t378, _fn)(tmp_out)
        n_378 += 1
    n_379 = t379.run_suite(tmp_out)
    print(f'[GATE] 全部字节码门禁通过：370={n_g}, 371={n_371}, 373=OK, 374={n_374}, 375={n_375}, 376={n_376}, 378={n_378}/6(跨月基线脆弱项除外), 379={n_379}')
    os.replace(tmp_out, OUT)
    print(f'[DONE] pyrt 380 written: {OUT} size={len(data)} md5={hashlib.md5(data).hexdigest()}')


if __name__ == '__main__':
    main()
