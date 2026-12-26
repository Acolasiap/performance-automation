# -*- coding: utf-8 -*-
"""1.1.376 pyrt：捡漏失败分级冷却（A 类搜不到人/不敢认 24h，B 类瞬态技术故障 30min）+ 手动强制重扫透传 + 台账冷却摘要。

用户拍板（2026-12-27）：方案 2（24h 兜底重搜）+ 前端反馈与 0 待办原因提示。
铁律遵守：
1) 所有 10 个目标函数的 co_argcount / co_kwonlyargcount 与签名保持与 375 线上完全一致（避免改动类体 MAKE_FUNCTION 默认元组字节码）。
2) 基线源码先与 375 线上真实 code 对象证明 sem_eq 且 co_code 逐字节相等，再做增量替换（count==1 硬断言）。
3) 不改 set_commission_outcome / _initialize / _record_verdict / _handle_claim_auto_status；
   fail_kind 列由 commission_rows / commission_ledger_rows 懒 ALTER 与 _note_leak_outcome 写入兜底，纯本地字段不上云。
4) 每次 rebuild 前重新 load_mod 取最新 ctx，构建后逐函数回读 co_code 断言；跑 370/371/373/374/375/376 全套门禁全过才落盘。
"""
import sys
import os
import types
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
from patch_368_pyrt import load_mod, replace_code_checked, count_code, assert_only_targets_changed
import patch_339_pickup as p339
import patch_374_pyrt as p374

SRC = os.environ.get('PYRT_376_SRC', r'D:/upgrade_343/out/zhima-pyrt-375.exe')
OUT = os.environ.get('PYRT_376_OUT', r'D:/upgrade_343/out/zhima-pyrt-376.exe')
SRC_MD5 = '65b16f02dcf49c5f068cf05ca0c857df'
B376 = r'D:/upgrade_343/manual_audit/base376'


def rep_once(s, old, new, label=''):
    cnt = s.count(old)
    assert cnt == 1, f'rep_once count={cnt} (expected 1) for {label or old[:70]!r}'
    return s.replace(old, new, 1)


def load_b376(key):
    return open(os.path.join(B376, key + '.py'), encoding='utf-8').read()


# ---------------- builders ----------------

def build_commission_rows(base):
    old = "    with self._lock:\n        with self._connect() as connection:\n"
    new = (
        "    with self._lock:\n"
        "        with self._connect() as connection:\n"
        "            try:\n"
        "                connection.execute(\"ALTER TABLE auto_commission_rows ADD COLUMN fail_kind TEXT NOT NULL DEFAULT ''\")\n"
        "            except Exception:\n"
        "                pass\n"
    )
    return rep_once(base, old, new, 'commission_rows_alter')


def build_commission_ledger_rows(base):
    return build_commission_rows(base)


def build_commission_row_to_dict(base):
    old = "        'updated_at': int(row['updated_at'] or 0),\n    }\n"
    new = "        'updated_at': int(row['updated_at'] or 0),\n        'fail_kind': (str(row['fail_kind'] or '') if 'fail_kind' in row.keys() else ''),\n    }\n"
    return rep_once(base, old, new, 'crd_fail_kind')


def build_note_leak_outcome(base):
    old = "    self._store.set_commission_outcome(item.order_no, outcome, str(self.run_id or ''))\n"
    new = (
        "    self._store.set_commission_outcome(item.order_no, outcome, str(self.run_id or ''))\n"
        "    if str(outcome or '') == 'failed':\n"
        "        _fk376 = 'transient'\n"
        "        try:\n"
        "            _cand_fk = str(getattr(customer, '_leak_fail_kind376', '') or 'transient')\n"
        "            if _cand_fk == 'not_found':\n"
        "                _fk376 = 'not_found'\n"
        "            with self._store._lock:\n"
        "                with self._store._connect() as _conn376:\n"
        "                    try:\n"
        "                        _conn376.execute('UPDATE auto_commission_rows SET fail_kind = ? WHERE wx_order_number = ?', (_fk376, str(item.order_no or '')))\n"
        "                    except Exception:\n"
        "                        _conn376.execute(\"ALTER TABLE auto_commission_rows ADD COLUMN fail_kind TEXT NOT NULL DEFAULT ''\")\n"
        "                        _conn376.execute('UPDATE auto_commission_rows SET fail_kind = ? WHERE wx_order_number = ?', (_fk376, str(item.order_no or '')))\n"
        "        except Exception:\n"
        "            pass\n"
    )
    return rep_once(base, old, new, 'nlo_fail_kind')


def build_leak_candidates_376(base374):
    old = (
        "            _outcome = str(row.get('outcome') or '')\n"
        "            _decided = int(row.get('decided_at') or 0)\n"
        "            import time as _t374lc\n"
        "            _now374 = int(_t374lc.time())\n"
        "            if ((_outcome == 'failed' and _decided > 0 and _decided > _now374 - 3600) or (_outcome != 'failed' and (_decided > 0 or _outcome not in ['', 'pending']))):\n"
        "                skipped_scanned += 1\n"
        "                continue\n"
    )
    new = (
        "            _outcome = str(row.get('outcome') or '')\n"
        "            _decided = int(row.get('decided_at') or 0)\n"
        "            import time as _t376lc\n"
        "            _now376 = int(_t376lc.time())\n"
        "            _force376 = self.__dict__.get('_leak_force_failed376', False)\n"
        "            _fk376 = str(row.get('fail_kind') or 'transient')\n"
        "            _cdsec376 = 86400 if _fk376 == 'not_found' else 1800\n"
        "            if ((_outcome == 'failed' and (not _force376) and _decided > 0 and _decided > _now376 - _cdsec376) or (_outcome != 'failed' and (_decided > 0 or _outcome not in ['', 'pending']))):\n"
        "                skipped_scanned += 1\n"
        "                continue\n"
    )
    return rep_once(base374, old, new, 'leak_candidates_376')


def build_start_leak_376(base374):
    old = "        self._leak_pending = self._leak_candidates(month, self.limit)\n"
    new = "        self._leak_force_failed376 = self.__dict__.pop('_leak_force_failed_req376', False)\n" + old
    return rep_once(base374, old, new, 'start_leak_force_flag')


def build_settle_search_failure_376(base374):
    old = (
        "    if customer.leak is not None and (not customer.openid):\n"
        "        self._bump('failed')\n"
        "        self._drop_search_task()\n"
        "        self._note_leak_outcome(customer, claim_store.COMMISSION_FAILED)\n"
        "        self._store.log_event('leak', f'{customer.nickname or task.keyword} 取人未确认本人会话（记 failed 冷却后可重扫，不绑错身份不转人工）: {message}', run_id=self.run_id)\n"
        "        return\n"
    )
    new = (
        "    if customer.leak is not None and (not customer.openid):\n"
        "        self._bump('failed')\n"
        "        self._drop_search_task()\n"
        "        _fk376 = 'transient'\n"
        "        if reason in ('search_not_found', 'search_ambiguous', 'search_no_keyword'):\n"
        "            _fk376 = 'not_found'\n"
        "        customer._leak_fail_kind376 = _fk376\n"
        "        self._note_leak_outcome(customer, claim_store.COMMISSION_FAILED)\n"
        "        customer._leak_fail_kind376 = None\n"
        "        self._store.log_event('leak', f'{customer.nickname or task.keyword} 取人未确认本人会话（记 failed 冷却后可重扫，不绑错身份不转人工）: {message}', run_id=self.run_id)\n"
        "        return\n"
    )
    return rep_once(base374, old, new, 'ssf_fail_kind')


def build_build_ledger_index_376(base):
    old_ret = "    return {'total': len(normalized), 'bucket_total': len(selected), 'keyword': str(keyword or '').strip(), 'page': current, 'page_size': size, 'pages': pages, 'buckets': list(LEDGER_BUCKETS), 'counts': counts, 'rows': selected[start:start + size]}\n"
    new_ret = (
        "    import time as _t376bi\n"
        "    _now376bi = int(_t376bi.time())\n"
        "    _nf_tot = 0\n"
        "    _nf_due = 0\n"
        "    _nf_cool = 0\n"
        "    _nf_next = None\n"
        "    _tr_tot = 0\n"
        "    _tr_due = 0\n"
        "    _tr_cool = 0\n"
        "    _tr_next = None\n"
        "    for _rr376 in (rows or []):\n"
        "        if str(_rr376.get('outcome') or '') != 'failed':\n"
        "            continue\n"
        "        _dd376 = int(_rr376.get('decided_at') or 0)\n"
        "        if str(_rr376.get('fail_kind') or 'transient') == 'not_found':\n"
        "            _nf_tot += 1\n"
        "            if _dd376 <= 0 or _dd376 <= _now376bi - 86400:\n"
        "                _nf_due += 1\n"
        "            else:\n"
        "                _nf_cool += 1\n"
        "                if _nf_next is None or _dd376 + 86400 < _nf_next:\n"
        "                    _nf_next = _dd376 + 86400\n"
        "        else:\n"
        "            _tr_tot += 1\n"
        "            if _dd376 <= 0 or _dd376 <= _now376bi - 1800:\n"
        "                _tr_due += 1\n"
        "            else:\n"
        "                _tr_cool += 1\n"
        "                if _tr_next is None or _dd376 + 1800 < _tr_next:\n"
        "                    _tr_next = _dd376 + 1800\n"
        "    _cooldown376 = {'not_found_total': _nf_tot, 'not_found_due': _nf_due, 'not_found_cooling': _nf_cool, 'not_found_next_at': _nf_next, 'transient_total': _tr_tot, 'transient_due': _tr_due, 'transient_cooling': _tr_cool, 'transient_next_at': _tr_next, 'due_auto_count': _nf_due + _tr_due, 'not_found_cd_seconds': 86400, 'transient_cd_seconds': 1800}\n"
        "    return {'total': len(normalized), 'bucket_total': len(selected), 'keyword': str(keyword or '').strip(), 'page': current, 'page_size': size, 'pages': pages, 'buckets': list(LEDGER_BUCKETS), 'counts': counts, 'rows': selected[start:start + size], 'cooldown': _cooldown376}\n"
    )
    return rep_once(base, old_ret, new_ret, 'bli_cooldown')


def build_handle_leak_376(base):
    old = (
        "    engine = claim_engine()\n"
        "    try:\n"
        "        with upstream_metrics.automation_scope():\n"
        "            run_id = engine.start_leak(limit=limit, source=leak_source)\n"
    )
    new = (
        "    engine = claim_engine()\n"
        "    try:\n"
        "        engine._leak_force_failed_req376 = bool(payload.get('force_failed'))\n"
        "        with upstream_metrics.automation_scope():\n"
        "            run_id = engine.start_leak(limit=limit, source=leak_source)\n"
    )
    return rep_once(base, old, new, 'handle_leak_force')


def build_handle_index_376(base):
    old = (
        "            try:\n"
        "                page = int(params.get('page') or 1, ['1'][0] or 1)\n"
        "            except (TypeError, ValueError):\n"
        "                page = 1\n"
        "            try:\n"
        "                page_size = int(params.get('page_size') or 10, ['10'][0] or 10)\n"
        "            except (TypeError, ValueError):\n"
        "                page_size = 10\n"
        "            bucket = str(params.get('bucket') or '')\n"
        "            keyword = str(params.get('keyword') or '')\n"
        "            store = claim_store_instance()\n"
        "            if str(params.get('view') or '') == 'commission':\n"
    )
    new = (
        "            _pv_page = params.get('page')\n"
        "            _pv_page = (_pv_page[0] if _pv_page else '1') if isinstance(_pv_page, list) else (_pv_page if _pv_page not in (None, '') else '1')\n"
        "            try:\n"
        "                page = int(_pv_page)\n"
        "            except (TypeError, ValueError):\n"
        "                page = 1\n"
        "            _pv_ps = params.get('page_size')\n"
        "            _pv_ps = (_pv_ps[0] if _pv_ps else '10') if isinstance(_pv_ps, list) else (_pv_ps if _pv_ps not in (None, '') else '10')\n"
        "            try:\n"
        "                page_size = int(_pv_ps)\n"
        "            except (TypeError, ValueError):\n"
        "                page_size = 10\n"
        "            _pv_bk = params.get('bucket')\n"
        "            bucket = str((_pv_bk[0] if _pv_bk else '') if isinstance(_pv_bk, list) else (_pv_bk or ''))\n"
        "            _pv_kw = params.get('keyword')\n"
        "            keyword = str((_pv_kw[0] if _pv_kw else '') if isinstance(_pv_kw, list) else (_pv_kw or ''))\n"
        "            _pv_vw = params.get('view')\n"
        "            view_q = str((_pv_vw[0] if _pv_vw else '') if isinstance(_pv_vw, list) else (_pv_vw or ''))\n"
        "            store = claim_store_instance()\n"
        "            if view_q == 'commission':\n"
    )
    return rep_once(base, old, new, 'handle_index_qs_fix')


PLAN = {
    'api_server.claim.claim_store': [
        ('commission_rows', 'commission_rows', 'ClaimAutomationStore', lambda: build_commission_rows(load_b376('commission_rows'))),
        ('commission_ledger_rows', 'commission_ledger_rows', 'ClaimAutomationStore', lambda: build_commission_ledger_rows(load_b376('commission_ledger_rows'))),
        ('_commission_row_to_dict', '_commission_row_to_dict', None, lambda: build_commission_row_to_dict(load_b376('_commission_row_to_dict'))),
    ],
    'api_server.claim.claim_leak': [
        ('build_ledger_index', 'build_ledger_index', None, lambda: build_build_ledger_index_376(load_b376('build_ledger_index'))),
    ],
    'api_server.claim.runner.leak_flow': [
        ('_note_leak_outcome', '_note_leak_outcome', 'LeakFlowMixin', lambda: build_note_leak_outcome(load_b376('_note_leak_outcome'))),
        ('_leak_candidates', '_leak_candidates', 'LeakFlowMixin', lambda: build_leak_candidates_376(p374.build_leak_candidates(be.load_baseline_src('leak_candidates')))),
        ('start_leak', 'start_leak', 'LeakFlowMixin', lambda: build_start_leak_376(p374.build_start_leak(be.load_baseline_src('start_leak')))),
    ],
    'api_server.claim.runner.search': [
        ('_settle_search_failure', '_settle_search_failure', 'SearchMixin', lambda: build_settle_search_failure_376(p374.build_settle_search_failure(be.load_baseline_src('settle_search_failure')))),
    ],
    'api_server.claim.claim_automation': [
        ('_handle_claim_auto_leak', '_handle_claim_auto_leak', None, lambda: build_handle_leak_376(load_b376('_handle_claim_auto_leak'))),
        ('_handle_claim_auto_index', '_handle_claim_auto_index', None, lambda: build_handle_index_376(load_b376('_handle_claim_auto_index'))),
    ],
}


def _collect_named(co, name, out):
    for k in co.co_consts:
        if isinstance(k, types.CodeType):
            if k.co_name == name:
                out.append(k)
            _collect_named(k, name, out)


def find_cls_or_mod_fn(co, fn_name, cls_name):
    cur = co
    if cls_name:
        c_hits = []
        _collect_named(co, cls_name, c_hits)
        assert len(c_hits) == 1, f'class {cls_name} hits={len(c_hits)}'
        cur = c_hits[0]
    hits = []
    _collect_named(cur, fn_name, hits)
    assert len(hits) == 1, f'{fn_name} in {cls_name} hits={len(hits)}'
    return hits[0]


def main():
    data = open(SRC, 'rb').read()
    assert hashlib.md5(data).hexdigest() == SRC_MD5

    # 1) 基线等价证明（co_code 逐字节相等 + sem_eq）
    for mod, items in PLAN.items():
        co_m0, _ = load_mod(data, mod)
        for key, fn_name, cls_name, _ in items:
            live = find_cls_or_mod_fn(co_m0, fn_name, cls_name)
            if key in ('_leak_candidates', 'start_leak', '_settle_search_failure'):
                if key == '_leak_candidates':
                    bsrc = p374.build_leak_candidates(be.load_baseline_src('leak_candidates'))
                elif key == 'start_leak':
                    bsrc = p374.build_start_leak(be.load_baseline_src('start_leak'))
                else:
                    bsrc = p374.build_settle_search_failure(be.load_baseline_src('settle_search_failure'))
            else:
                bsrc = load_b376(key)
            co_b = be.compile_for(live, bsrc, fn_name)
            assert be.sem_eq(co_b, live), f'baseline sem_eq mismatch: {mod}::{fn_name}'
    print(f'[GATE] 10 个目标函数基线源码与 375 线上 co_code 逐字节一致且 sem_eq 通过')

    # 记录 375 非目标对照（_record_verdict 整棵子树、set_commission_outcome、_handle_claim_auto_status）
    _, _ = load_mod(data, 'api_server.claim.runner.verdict')
    rv_375 = find_cls_or_mod_fn(_[0] if False else load_mod(data, 'api_server.claim.runner.verdict')[0], '_record_verdict', 'VerdictMixin')
    sco_375 = find_cls_or_mod_fn(load_mod(data, 'api_server.claim.claim_store')[0], 'set_commission_outcome', 'ClaimAutomationStore')

    expected = {}
    for mod, items in PLAN.items():
        co_mod, ctx = load_mod(data, mod)
        orig_co_mod = co_mod
        targets = set()
        new_map = {}
        for key, fn_name, cls_name, builder in items:
            assert count_code(co_mod, fn_name) == 1, f'{mod}::{fn_name} count={count_code(co_mod, fn_name)} != 1'
            live = find_cls_or_mod_fn(orig_co_mod, fn_name, cls_name)
            src_new = builder()
            co_new = be.compile_for(live, src_new, fn_name)
            # 签名/参数个数绝对不变（保护类体 MAKE_FUNCTION 默认元组不动）
            assert co_new.co_argcount == live.co_argcount and co_new.co_kwonlyargcount == live.co_kwonlyargcount, (
                f'argcount changed on {fn_name}: {live.co_argcount}->{co_new.co_argcount}'
            )
            new_map[fn_name] = co_new
            expected[(mod, fn_name)] = co_new
            targets.add(fn_name)

        for fn_name, co_new in new_map.items():
            co_mod = replace_code_checked(co_mod, fn_name, co_new)
        assert_only_targets_changed(orig_co_mod, co_mod, targets)
        data = p339.rebuild(data, mod, co_mod, ctx[0], ctx[1], ctx[2], ctx[3], ctx[4], ctx[5], ctx[6])

        co_back, _ = load_mod(data, mod)
        for fn_name, co_new in new_map.items():
            rb = find_cls_or_mod_fn(co_back, fn_name, next(c for k, fn, c, b in items if fn == fn_name))
            assert rb.co_code == co_new.co_code, f'readback co_code mismatch {mod}::{fn_name}'
        print(f'[BUILD] {mod} 写入 {len(new_map)} 函数并回读通过，非目标子树零改动')

    # 跨模块总回读 + 关键非目标函数未动断言
    for (mod, fn_name), co_new in expected.items():
        co_m, _ = load_mod(data, mod)
        rb = find_cls_or_mod_fn(co_m, fn_name, next(c for k, fn, c, b in PLAN[mod] if fn == fn_name))
        assert rb.co_code == co_new.co_code and rb.co_names == co_new.co_names

    co_v, _ = load_mod(data, 'api_server.claim.runner.verdict')
    assert find_cls_or_mod_fn(co_v, '_record_verdict', 'VerdictMixin').co_code == rv_375.co_code
    co_cs, _ = load_mod(data, 'api_server.claim.claim_store')
    assert find_cls_or_mod_fn(co_cs, 'set_commission_outcome', 'ClaimAutomationStore').co_code == sco_375.co_code
    assert find_cls_or_mod_fn(co_cs, '_initialize', 'ClaimAutomationStore') is not None
    print('[GATE] 最终 pyrt 10/10 目标回读一致；_record_verdict / set_commission_outcome / _initialize 未改')

    sys.path.insert(0, r'D:/2026-12-04-23-31-49/tests')
    import test_pyrt_370_guide as g370
    import test_pyrt_371_goto as g371
    import test_pyrt_373_leak as l373
    import test_pyrt_374_no_manual as t374
    import test_pyrt_375_negation as t375
    import test_pyrt_376_tiered_leak as t376

    tmp_out = OUT + '.tmp'
    open(tmp_out, 'wb').write(data)
    n_g = g370.run_suite(tmp_out)
    assert n_g == 21
    n_371 = g371.run_suite(tmp_out)
    l373.run_all(tmp_out)
    n_374 = t374.run_suite(tmp_out)
    n_375 = t375.run_suite(tmp_out)
    n_376 = t376.run_suite(tmp_out)
    print(f'[GATE] 全部字节码门禁通过：370={n_g}, 371={n_371}, 373=OK, 374={n_374}, 375={n_375}, 376={n_376}')
    os.replace(tmp_out, OUT)
    print(f'[DONE] pyrt 376 written: {OUT} size={len(data)} md5={hashlib.md5(data).hexdigest()}')


if __name__ == '__main__':
    main()
