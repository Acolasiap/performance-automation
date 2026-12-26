# -*- coding: utf-8 -*-
"""1.1.374 pyrt：转人工（manual）全链路废除，改为完全自动化处理闭环。

用户拍板口径（2026-12-27）：
1. 范围＝方案 1 + 抖店双记自动补：
   - 不再产生任何 manual（客户表 / 捡漏台账 / 看板转人工桶）；
   - 修复无截图 listed 断链假可登记（自动补图提交或按已登记/已无效自动核销）；
   - 余额支付（submit.payMethod == '余额支付'）在 eligible_orders 前置排除 + 提交层兜底自动排除；
   - 抖店双记空位（部门=抖店且双记位空）在 _resolve_customer 放行进入 judge_customer 双记判定（归属/首充/引导规则照常判，合规才双记）。
2. 无效单口径：历史读全（history_complete）后窗口内/订单后无本人客服消息 -> invalid 并自动去星（_queue_star）；
   历史未读全（history_complete=False）或 AI 判定服务不可用（guidance_unavailable）-> failed + 30min 冷却重试，不判死、不落 manual。
3. 捡漏单号查无（leak_order_missing）：仅同一客户（卡绑定 userId == 客户 openid，或同 openid 历史设备号）候选设备号切换查找：
   原 order_no 精确优先；同卡当前设备上「同分钟+同金额+非余额+ERP未登记」唯一一笔兜底；切真实设备号取证、锁真实单号提交，
   台账按原佣金单号闭环回写；仍找不到自动 skipped 核销，绝不转人工、绝不跨客户。
4. 技术失败统一走延迟重试（_submit_cd374），重试前强制复查 ERP 登记状态防重复；超上限自动 skipped 终态，永不落 manual。

安全基线：16 个目标函数基线源码均在 D:/upgrade_343/manual_audit/base374/，构建前先经 base_equiv.assert_all_baselines
与 1.1.373 真实字节码严格等价证明（_record_verdict 含 21 硬负面词与 370 双闸，嵌套规则源 tests/guide_rules_370.py）。
每次 p339.rebuild 前重新 load_mod 取最新 ctx，构建末尾逐函数回读 co_code 断言并跑 370/371/373 既有门禁。
"""
import sys
import os
import types
import textwrap
import hashlib

assert sys.version_info[:2] == (3, 12), 'must use D:/py312/python.exe (3.12)'

sys.path[:0] = [
    r'D:/upgrade_343/manual_audit',
    r'D:/2026-12-04-23-31-49',
    r'D:/2026-12-04-23-31-49/tests',
    r'D:/upgrade_343',
]

import co_utils as u
import base_equiv as be
from patch_368_pyrt import load_mod, replace_code_checked, count_code, assert_only_targets_changed
import patch_339_pickup as p339

SRC = os.environ.get('PYRT_374_SRC', r'D:/upgrade_343/out/zhima-pyrt-373.exe')
OUT = os.environ.get('PYRT_374_OUT', r'D:/upgrade_343/out/zhima-pyrt-374.exe')
SRC_MD5 = 'daa9ba8dc30a7672d38df896f6d89792'


def rep_once(s, old, new, label=''):
    cnt = s.count(old)
    assert cnt == 1, f'rep_once count={cnt} (expected 1) for {label or old[:60]!r}'
    return s.replace(old, new, 1)


# ==================== 各函数 374 增量源码生成 ====================

def build_outcome_for_settlement(base):
    old = (
        "    if reason in (claim_verify.REASON_NO_STAFF_MESSAGE, claim_verify.REASON_GUIDANCE_UNAVAILABLE):\n"
        "        return COMMISSION_MANUAL\n"
        "    if status == claim_store.CUSTOMER_FAILED:\n"
        "        return COMMISSION_FAILED\n"
        "    if status == claim_store.CUSTOMER_MANUAL:\n"
        "        return COMMISSION_MANUAL\n"
    )
    new = (
        "    if reason in (claim_verify.REASON_NO_STAFF_MESSAGE, claim_verify.REASON_GUIDANCE_UNAVAILABLE):\n"
        "        if status == claim_store.CUSTOMER_INVALID:\n"
        "            return COMMISSION_INVALID\n"
        "        return COMMISSION_FAILED\n"
        "    if status == claim_store.CUSTOMER_FAILED:\n"
        "        return COMMISSION_FAILED\n"
        "    if status == claim_store.CUSTOMER_MANUAL:\n"
        "        return COMMISSION_FAILED\n"
    )
    return rep_once(base, old, new, 'outcome_for_settlement')


def build_fetch_commission_rows(base):
    old = "        return {'rows': mine, 'pages': pages, 'raw': len(raw_rows), 'reclaim': reclaim, 'foreign': foreign, 'filter_applied': not (raw_rows and (not mine)), 'start': start, 'end': end}"
    new = (
        "        _icm374 = {}\n"
        "        for _rr374 in (raw_rows or []):\n"
        "            if isinstance(_rr374, dict):\n"
        "                _wn374 = str(_rr374.get('wxOrderNumber') or '')\n"
        "                _ic374 = str(_rr374.get('iccidMark') or '')\n"
        "                if _wn374 and _ic374 and _wn374 not in _icm374:\n"
        "                    _icm374[_wn374] = _ic374\n"
        "        return {'rows': mine, 'pages': pages, 'raw': len(raw_rows), 'reclaim': reclaim, 'foreign': foreign, 'filter_applied': not (raw_rows and (not mine)), 'start': start, 'end': end, 'iccid_map': _icm374}"
    )
    return rep_once(base, old, new, 'fetch_commission_rows')


def build_eligible_orders(base):
    old = "        if not is_claim_window_open(paid_ms, now_ms):\n            continue\n"
    new = (
        "        _sub374 = order.get('submit')\n"
        "        if isinstance(_sub374, dict) and str(_sub374.get('payMethod') or '') == '余额支付':\n"
        "            continue\n"
        "        if str(order.get('payMethod') or '') == '余额支付':\n"
        "            continue\n"
        "        if not is_claim_window_open(paid_ms, now_ms):\n            continue\n"
    )
    return rep_once(base, old, new, 'eligible_orders')


def build_record_verdict(base):
    old = (
        "    elif reason == claim_verify.REASON_NO_STAFF_MESSAGE:\n"
        "        status = claim_store.CUSTOMER_MANUAL\n"
        "        self._bump('manual')\n"
        "    elif reason == claim_verify.REASON_GUIDANCE_UNAVAILABLE:\n"
        "        status = claim_store.CUSTOMER_MANUAL\n"
        "        self._bump('manual')\n"
    )
    new = (
        "    elif reason == claim_verify.REASON_NO_STAFF_MESSAGE:\n"
        "        if verdict.get('history_incomplete'):\n"
        "            status = claim_store.CUSTOMER_FAILED\n"
        "            leak_outcome = claim_store.COMMISSION_FAILED\n"
        "            self._bump('failed')\n"
        "            try:\n"
        "                _cd374 = getattr(self, '_switch_fail_cd', None)\n"
        "                if _cd374 is None:\n"
        "                    _cd374 = {}\n"
        "                    self._switch_fail_cd = _cd374\n"
        "                import time as _t374a\n"
        "                _cd374[(customer.openid, customer.app_id)] = _t374a.time() + 1800\n"
        "            except Exception:\n"
        "                pass\n"
        "        else:\n"
        "            status = claim_store.CUSTOMER_INVALID\n"
        "            leak_outcome = claim_store.COMMISSION_INVALID\n"
        "            detail['star_removal'] = 'queued'\n"
        "            self._bump('invalid')\n"
        "            self._queue_star(customer)\n"
        "    elif reason == claim_verify.REASON_GUIDANCE_UNAVAILABLE:\n"
        "        status = claim_store.CUSTOMER_FAILED\n"
        "        leak_outcome = claim_store.COMMISSION_FAILED\n"
        "        self._bump('failed')\n"
        "        try:\n"
        "            _cd374 = getattr(self, '_switch_fail_cd', None)\n"
        "            if _cd374 is None:\n"
        "                _cd374 = {}\n"
        "                self._switch_fail_cd = _cd374\n"
        "            import time as _t374b\n"
        "            _cd374[(customer.openid, customer.app_id)] = _t374b.time() + 1800\n"
        "        except Exception:\n"
        "            pass\n"
    )
    # 非 manual 分支（含引导判定与 double_claim 建档逻辑）必须逐字未变
    return rep_once(base, old, new, 'record_verdict')


def build_on_messages(base):
    old = "        self._judge_messages(customer, rows)\n"
    new = "        customer.history_incomplete = (not bool(result.get('history_complete', True)))\n        self._judge_messages(customer, rows)\n"
    return rep_once(base, old, new, 'on_messages')


def build_judge_messages(base):
    s = base
    s = rep_once(s, "    if customer.orderless:\n        self._record_verdict(customer, claim_verify.judge_orderless(rows, self.staff_id))\n        return\n",
                 "    _hi374 = bool(getattr(customer, 'history_incomplete', False))\n    if customer.orderless:\n        _v374 = claim_verify.judge_orderless(rows, self.staff_id)\n        _v374['history_incomplete'] = _hi374\n        self._record_verdict(customer, _v374)\n        return\n", 'judge_messages_orderless')
    s = rep_once(s, "    self._record_verdict(customer, claim_verify.judge_customer(orders, perf_map, rows, self.staff_id))",
                 "    _v374 = claim_verify.judge_customer(orders, perf_map, rows, self.staff_id)\n    _v374['history_incomplete'] = _hi374\n    self._record_verdict(customer, _v374)", 'judge_messages_main')
    return s


def build_resolve_customer(base):
    anchor = (
        "        self._bump('skipped')\n"
        "        self._bump('disputable')\n"
        "        self._settle(customer, claim_store.CUSTOMER_SKIPPED, claim_verify.REASON_ALREADY_REGISTERED, detail)\n"
        "        return\n"
    )
    insert = (
        "        _dbl_probe374 = None\n"
        "        try:\n"
        "            for _it374 in results:\n"
        "                _pm374 = getattr(_it374, 'perf_map', None) or {}\n"
        "                _ords374 = getattr(_it374, 'orders', None) or []\n"
        "                for _on374, _rec374 in list(_pm374.items()):\n"
        "                    try:\n"
        "                        if not claim_verify.is_double_claim_target(_rec374) or claim_verify.existing_double_staff(_rec374):\n"
        "                            continue\n"
        "                        _o374 = next((_x374 for _x374 in _ords374 if str(_x374.get('orderNo') or '') == str(_on374)), None)\n"
        "                        if _o374 is None:\n"
        "                            continue\n"
        "                        _sub374 = _o374.get('submit') if isinstance(_o374.get('submit'), dict) else {}\n"
        "                        if str(_sub374.get('payMethod') or '') == '余额支付':\n"
        "                            continue\n"
        "                        _t374 = claim_verify.parse_order_time_ms(_o374.get('paidAt'))\n"
        "                        if _t374 is None or not claim_verify.is_claim_window_open(_t374):\n"
        "                            continue\n"
        "                        _dbl_probe374 = (_o374, _rec374, str(_on374), _it374)\n"
        "                        break\n"
        "                    except Exception:\n"
        "                        continue\n"
        "                if _dbl_probe374 is not None:\n"
        "                    break\n"
        "        except Exception:\n"
        "            _dbl_probe374 = None\n"
        "        if _dbl_probe374 is not None:\n"
        "            _o0, _rec0, _on0, _it0 = _dbl_probe374\n"
        "            _dno374 = str(_o0.get('deviceNo') or getattr(_it0, 'device_no', '') or '')\n"
        "            customer.screen = claim_screen.DeviceScreenResult(device_no=_dno374, decision=claim_screen.DECISION_AVAILABLE, orders=[_o0], perf_map={_on0: _rec0}, registration_checked=True)\n"
        "            customer.device_nos = [_dno374]\n"
        "            detail['double_probe_order'] = _on0\n"
        "            if self._recheck_scope and self._recheck_scope != 'pickup':\n"
        "                self._start_search(customer, constants.SEARCH_PURPOSE_REGISTER, {'device_nos': [_dno374], 'double_probe_order': _on0})\n"
        "                return\n"
        "            self._awaiting_messages.append(customer)\n"
        "            self._store.set_customer_status(customer.openid, customer.app_id, claim_store.CUSTOMER_PROCESSING)\n"
        "            self._store.log_event('search', f'{customer.nickname or customer.openid} 发现抖店双记空位订单 {_on0}，进入本人会话归属与引导判定（合规才双记）', run_id=self.run_id)\n"
        "            return\n"
        + anchor
    )
    return rep_once(base, anchor, insert, 'resolve_customer_double_probe')


def build_settle_search_failure(base):
    old_b1 = (
        "    if customer.leak is not None and (not customer.openid) and (not task.opened_openid):\n"
        "        transient = reason == 'search_failed'\n"
        "        self._bump('failed' if transient else 'manual')\n"
        "        self._drop_search_task()\n"
        "        self._note_leak_outcome(customer, claim_store.COMMISSION_FAILED if transient else claim_store.COMMISSION_MANUAL)\n"
        "        self._store.log_event('leak', f'{customer.nickname or task.keyword} 取人失败（还没认出客户）: {message}', run_id=self.run_id)\n"
        "        return\n"
    )
    new_b1 = (
        "    if customer.leak is not None and (not customer.openid):\n"
        "        self._bump('failed')\n"
        "        self._drop_search_task()\n"
        "        self._note_leak_outcome(customer, claim_store.COMMISSION_FAILED)\n"
        "        self._store.log_event('leak', f'{customer.nickname or task.keyword} 取人未确认本人会话（记 failed 冷却后可重扫，不绑错身份不转人工）: {message}', run_id=self.run_id)\n"
        "        return\n"
    )
    s = rep_once(base, old_b1, new_b1, 'settle_search_failure_b1')
    old_tail = (
        "    if customer.leak is not None and (not customer.openid):\n"
        "        self._bind_leak_identity(customer, task)\n"
        "    self._bump('manual')\n"
        "    self._drop_search_task()\n"
        "    self._settle(customer, claim_store.CUSTOMER_MANUAL, reason, {**task.detail, 'error': message})\n"
        "    self._note_leak_outcome(customer, claim_store.COMMISSION_MANUAL)\n"
        "    self._store.log_event('search', f'{customer.nickname or customer.openid} 取人失败: {message}', run_id=self.run_id)\n"
    )
    new_tail = (
        "    _cd374 = getattr(self, '_switch_fail_cd', None)\n"
        "    if not isinstance(_cd374, dict):\n"
        "        _cd374 = {}\n"
        "        self._switch_fail_cd = _cd374\n"
        "    import time as _t374sf\n"
        "    _cd374[(customer.openid, customer.app_id)] = _t374sf.time() + 7200\n"
        "    self._bump('failed')\n"
        "    self._drop_search_task()\n"
        "    if customer.openid and customer.app_id:\n"
        "        self._settle(customer, claim_store.CUSTOMER_FAILED, reason, {**task.detail, 'error': message})\n"
        "    self._note_leak_outcome(customer, claim_store.COMMISSION_FAILED)\n"
        "    self._store.log_event('search', f'{customer.nickname or customer.openid} 取人未成功（落 failed 冷却 2h 自动重试，不转人工）: {message}', run_id=self.run_id)\n"
    )
    return rep_once(s, old_tail, new_tail, 'settle_search_failure_tail')


def build_on_search_messages(base):
    s = rep_once(base, "        task.best_rows = rows\n        self._finish_search_handoff(task)",
                 "        task.best_rows = rows\n        task.best_history_incomplete = (not bool(result.get('history_complete', True)))\n        self._finish_search_handoff(task)", 'osm_self')
    s = rep_once(s, "        if staff_id:\n            self.staff_id = staff_id\n\n        def score_of(rows_):",
                 "        if staff_id:\n            self.staff_id = staff_id\n        task.last_history_incomplete = (not bool(result.get('history_complete', True)))\n\n        def score_of(rows_):", 'osm_score_flag')
    s = rep_once(s, "                task.best_rows = rows\n",
                 "                task.best_rows = rows\n                task.best_history_incomplete = bool(getattr(task, 'last_history_incomplete', False))\n", 'osm_best_rows')
    return s


def build_finish_search_handoff(base):
    old = "    customer.prefetched = list(task.best_rows) or None\n"
    new = old + "    customer.history_incomplete = bool(getattr(task, 'best_history_incomplete', False))\n"
    return rep_once(base, old, new, 'finish_search_handoff')


def build_start_leak(base):
    old = "        merged = self._store.upsert_commission_rows(month, fetched['rows'])\n"
    new = old + "        self._leak_iccid_map = dict(fetched.get('iccid_map') or {})\n"
    return rep_once(base, old, new, 'start_leak')


def build_leak_candidates(base):
    old = (
        "            _outcome = str(row.get('outcome') or '')\n"
        "            _decided = int(row.get('decided_at') or 0)\n"
        "            if _decided > 0 or _outcome not in ['', 'pending', 'failed']:\n"
        "                skipped_scanned += 1\n"
        "                continue\n"
    )
    new = (
        "            _outcome = str(row.get('outcome') or '')\n"
        "            _decided = int(row.get('decided_at') or 0)\n"
        "            import time as _t374lc\n"
        "            _now374 = int(_t374lc.time())\n"
        "            if ((_outcome == 'failed' and _decided > 0 and _decided > _now374 - 3600) or (_outcome != 'failed' and (_decided > 0 or _outcome not in ['', 'pending']))):\n"
        "                skipped_scanned += 1\n"
        "                continue\n"
    )
    return rep_once(base, old, new, 'leak_candidates')


def build_on_leak_messages(base):
    old = "    self._judge_leak(customer, rows)\n"
    new = "    customer.history_incomplete = (not bool(result.get('history_complete', True)))\n    self._judge_leak(customer, rows)\n"
    return rep_once(base, old, new, 'on_leak_messages')


def build_judge_leak(base):
    s = rep_once(
        base,
        "            self._record_verdict(customer, {'eligible': False, 'reason': claim_verify.REASON_NO_STAFF_MESSAGE, **detail})",
        "            self._record_verdict(customer, {**detail, 'eligible': False, 'reason': claim_verify.REASON_NO_STAFF_MESSAGE, 'history_incomplete': bool(getattr(customer, 'history_incomplete', False))})",
        'judge_leak_precheck_nostaff',
    )
    tail_idx = s.index('            if fact is None:')
    head = s[:tail_idx]
    tail_new = textwrap.dedent('''
        effective_dev374 = item.device_no
        effective_orders374 = orders
        fact_record374 = item.record
        if fact is None:
            # 1.1.374：仅同一客户（卡绑定 userId == customer.openid，或同 customer.openid 历史设备号）候选设备号自动切换
            _chosen374 = None
            _checked_devs374 = []
            _cur_vcode374 = ''
            _same_cust_card374 = False
            _dev_orders_cache374 = {item.device_no: orders}
            try:
                _ic374 = str((getattr(self, '_leak_iccid_map', None) or {}).get(item.order_no) or '')
                if customer.openid and (_ic374 or item.device_no):
                    try:
                        from api_server.qicheng import qicheng_client as _qcli374
                        _qd374 = _qcli374.query_device_basic(_ic374 or item.device_no)
                        _rawd374 = _qd374.get('raw') if isinstance(_qd374, dict) else None
                        if isinstance(_rawd374, dict):
                            _cr1_374 = ((_rawd374.get('device_management') or {}).get('cardRet1')) or {}
                        elif isinstance(_qd374, dict):
                            _cr1_374 = ((_qd374.get('device_management') or {}).get('cardRet1')) or {}
                        else:
                            _cr1_374 = {}
                        _cuid374 = str(((_cr1_374.get('openidCard') or {}).get('userId')) or '')
                        _cur_vcode374 = str(((_cr1_374.get('entity') or {}).get('vcode')) or '')
                        if _cuid374 and _cuid374 == str(customer.openid or ''):
                            _same_cust_card374 = True
                    except Exception as _icerr374:
                        self._store.log_event('leak', f'{item.order_no} 卡 ICCID 信息核对异常（继续同openid设备查找）: {_icerr374}', run_id=self.run_id)
            except Exception:
                pass

            import re as _re374
            import json as _json374
            _cands374 = []
            _raw_pool374 = []
            if _same_cust_card374 and _cur_vcode374:
                _raw_pool374.append(_cur_vcode374)
            try:
                _oid374 = str(customer.openid or '')
                if _oid374:
                    with self._store._connect() as _conn374:
                        for _r374 in _conn374.execute('SELECT device_nos FROM auto_customers WHERE openid = ?', (_oid374,)).fetchall():
                            try:
                                for _d374 in (_json374.loads(_r374['device_nos'] or '[]') or []):
                                    _raw_pool374.append(_d374)
                            except Exception:
                                pass
                        for _r374 in _conn374.execute('SELECT device_no FROM auto_claims WHERE openid = ?', (_oid374,)).fetchall():
                            _raw_pool374.append(_r374['device_no'])
            except Exception:
                pass
            for _d374 in (getattr(customer, 'device_nos', None) or []):
                _raw_pool374.append(_d374)
            for _v374 in _raw_pool374:
                _s374 = str(_v374 or '').strip()
                if _s374 and _s374 != str(item.device_no or '') and _re374.fullmatch(r'[0-9CcMm]{5,14}', _s374) and _s374 not in _cands374:
                    _cands374.append(_s374)
            _cands374 = _cands374[:5]

            for _d374 in _cands374:
                try:
                    _dorders374 = claim_screen.fetch_orders(_d374, log=self._log)
                    _dev_orders_cache374[_d374] = _dorders374
                    _checked_devs374.append(_d374)
                except Exception:
                    continue
                _hit_o374 = next((_o374 for _o374 in _dorders374 if str(_o374.get('orderNo') or '') == item.order_no), None)
                if _hit_o374 is not None:
                    _rec_pick374 = item.record if _d374 == item.device_no else None
                    _chosen374 = (_d374, _hit_o374, _dorders374, _rec_pick374)
                    break

            if _chosen374 is None and _same_cust_card374 and _cur_vcode374:
                try:
                    _cur_list374 = _dev_orders_cache374.get(_cur_vcode374)
                    if _cur_list374 is None:
                        _cur_list374 = claim_screen.fetch_orders(_cur_vcode374, log=self._log)
                        _dev_orders_cache374[_cur_vcode374] = _cur_list374
                    _base_min374 = claim_verify.format_order_time_ms(item.order_ms)[:16]
                    _mh374 = []
                    for _o374 in _cur_list374:
                        if str(_o374.get('paidAt') or '')[:16] != _base_min374:
                            continue
                        _sub374 = _o374.get('submit') if isinstance(_o374.get('submit'), dict) else {}
                        if str(_sub374.get('payMethod') or '') == '余额支付' or str(_o374.get('payMethod') or '') == '余额支付':
                            continue
                        try:
                            _amto374 = _o374.get('orderAmount')
                            if _amto374 is None:
                                _amto374 = _sub374.get('orderAmount')
                            _amt374 = float(str(_amto374))
                            _camt374 = float(item.order_money)
                        except Exception:
                            continue
                        if abs(_amt374 - _camt374) >= 0.01:
                            continue
                        _mh374.append(_o374)
                    if len(_mh374) == 1:
                        _cand_o374 = _mh374[0]
                        _cono374 = str(_cand_o374.get('orderNo') or '')
                        if _cono374:
                            _pmf374 = claim_screen.fetch_performance_map([_cono374], log=self._log)
                            if not claim_verify.registration_status(_pmf374, _cono374):
                                _chosen374 = (_cur_vcode374, _cand_o374, _cur_list374, _pmf374.get(_cono374))
                                self._store.log_event('leak', f'{item.order_no} 原单号未找到，按同卡同客户同分钟同金额唯一兜底匹配新单号 {_cono374}（设备 {_cur_vcode374}）', run_id=self.run_id)
                except Exception as _fb_err374:
                    self._store.log_event('leak', f'{item.order_no} 同卡兜底匹配异常: {_fb_err374}', run_id=self.run_id)

            if _chosen374 is None:
                self._bump('skipped')
                self._settle(customer, claim_store.CUSTOMER_SKIPPED, 'leak_order_missing', {**detail, 'note': f'原设备与同客户候选设备共 {1 + len(_checked_devs374)} 个均已查无对应可登记普通订单，自动跳过核销（不转人工）'})
                self._note_leak_outcome(customer, claim_store.COMMISSION_SKIPPED)
                return
            _dev_found374, fact, effective_orders374, fact_record374 = _chosen374
            effective_dev374 = _dev_found374
            self._store.log_event('leak', f'{item.order_no} 同客户换设备定位成功：切到设备 {effective_dev374}（锁定单号 {fact.get("orderNo")}）继续取证判定', run_id=self.run_id)

        self._store.put_device_query(effective_dev374, claim_screen.DeviceScreenResult(device_no=effective_dev374, decision=claim_screen.DECISION_AVAILABLE, orders=effective_orders374, registration_checked=False).to_payload())
        _pm_final374 = {str(fact.get('orderNo') or item.order_no): fact_record374} if fact_record374 else {}
        customer.screen = claim_screen.DeviceScreenResult(device_no=effective_dev374, decision=claim_screen.DECISION_AVAILABLE, orders=[fact], perf_map=_pm_final374, registration_checked=True)
        verdict = claim_verify.judge_customer([fact], customer.screen.perf_map, rows, self.staff_id)
        verdict['history_incomplete'] = bool(getattr(customer, 'history_incomplete', False))
        self._record_verdict(customer, verdict)
    ''').strip('\n')
    # tail_new 每行缩进 4 空格（dedent 后顶格的是尾行？上面 textwrap.dedent 以缩进最小的非空行对齐）—— 统一整体加 12 空格
    tail_lines = tail_new.splitlines()
    # 将 tail_new 对齐为基线中 12 空格缩进的块
    base_indent = 12
    first = tail_lines[0]
    cur_ind = len(first) - len(first.lstrip())
    norm_lines = []
    for ln in tail_lines:
        if not ln.strip():
            norm_lines.append('')
        else:
            norm_lines.append(' ' * base_indent + ln[cur_ind:])
    return head + '\n'.join(norm_lines) + '\n'


def build_submit_pending(base):
    # 基于基线改 while 循环体 + 追加断链 listed 自愈
    old_loop = base[base.index('    budget = constants.SUBMITS_PER_TICK'):]
    # 用全新的完整循环与自愈尾段替换 base 中 docstring 之后的实现（保留精确 docstring）
    doc_end = base.index('"""\n', base.index('"""') + 3) + 4
    header = base[:doc_end]
    body = textwrap.dedent('''
        budget = constants.SUBMITS_PER_TICK
        index = 0
        while index < len(self._submit_queue) and budget > 0:
            order_no = self._submit_queue[index]
            row = self._store.claim_row(order_no)
            if row is None:
                self._store.log_event('submit', f'订单 {order_no} 不在清单里，跳过提交', run_id=self.run_id)
                self._submit_queue.pop(index)
                continue
            _scd374 = getattr(self, '_submit_cd374', None)
            if isinstance(_scd374, dict) and order_no in _scd374:
                import time as _t374sp
                if float(_scd374[order_no]) > _t374sp.time():
                    index += 1
                    continue
                _scd374.pop(order_no, None)
                try:
                    self._store.set_claim_review_state(order_no, constants.REVIEW_LISTED)
                    row['review_state'] = constants.REVIEW_LISTED
                except Exception:
                    pass
            if row.get('submit_result'):
                self._submit_queue.pop(index)
                continue
            if not row.get('screenshot_path'):
                if self._evidence_pending(order_no):
                    index += 1
                    continue
                import time as _t374sh
                _now374 = int(_t374sh.time())
                _src374 = getattr(self, '_shot_requeue374', None)
                if not isinstance(_src374, dict):
                    _src374 = {}
                    self._shot_requeue374 = _src374
                _cnt374 = int(_src374.get(order_no, 0))
                if _cnt374 < 2:
                    _src374[order_no] = _cnt374 + 1
                    self._enqueue_evidence(order_no)
                    index += 1
                    continue
                _src374[order_no] = 0
                if not isinstance(_scd374, dict):
                    _scd374 = {}
                    self._submit_cd374 = _scd374
                _scd374[order_no] = _t374sh.time() + 1800
                if row.get('openid') and row.get('app_id'):
                    try:
                        self._store.set_customer_status(row['openid'], row['app_id'], claim_store.CUSTOMER_FAILED)
                    except Exception:
                        pass
                self._bump('failed')
                self._store.log_event('submit', f'订单 {order_no} 无证据图，已自动补图重试并冷却 30 分钟再试（不转人工）', run_id=self.run_id)
                index += 1
                continue
            budget -= 1
            self._submit_claim(row)
            _scd_after374 = getattr(self, '_submit_cd374', None)
            if isinstance(_scd_after374, dict) and order_no in _scd_after374:
                index += 1
            else:
                self._submit_queue.pop(index)

        # 1.1.374：历史断链无截图 listed 自愈（节流 30s、每次最多动作 5 条、只碰断链孤儿与已终态核销）
        if self.mode not in (constants.MODE_REGISTER, constants.MODE_LEAK, constants.MODE_RECHECK):
            return
        import time as _t374heal
        _last_heal374 = float(getattr(self, '_listed_heal_at374', 0.0) or 0.0)
        if _t374heal.time() - _last_heal374 < 30:
            return
        self._listed_heal_at374 = _t374heal.time()
        try:
            with self._store._connect() as _hc374:
                _lrows374 = _hc374.execute("SELECT order_no, openid, app_id FROM auto_claims WHERE review_state='listed' AND submit_result IS NULL AND (screenshot_path IS NULL OR screenshot_path='') ORDER BY created_at ASC LIMIT 40").fetchall()
        except Exception:
            _lrows374 = []
        _acted374 = 0
        for _lr374 in _lrows374:
            if _acted374 >= 5:
                break
            _ono374 = str(_lr374['order_no'] or '')
            if not _ono374:
                continue
            _cst374 = self._store.customer_status(str(_lr374['openid'] or ''), str(_lr374['app_id'] or ''))
            if _cst374 == 'done':
                self._store.record_submit_result(_ono374, {'review_state': 'registered', 'at': int(_t374heal.time()), 'submitted': False, 'reconciled_listed': True}, 'registered')
                _acted374 += 1
                self._store.log_event('submit', f'断链清单自愈：订单 {_ono374} 客户已登记，本地核销为已登记（不重复提交）', run_id=self.run_id)
            elif _cst374 in ('invalid', 'skipped'):
                self._store.record_submit_result(_ono374, {'review_state': _cst374, 'at': int(_t374heal.time()), 'submitted': False, 'reconciled_listed': True}, _cst374)
                _acted374 += 1
                self._store.log_event('submit', f'断链清单自愈：订单 {_ono374} 客户已是 {_cst374}，清单同步核销（不再挂可登记）', run_id=self.run_id)
            elif _cst374 == 'hit' and _ono374 not in self._evidence_queue and _ono374 not in self._submit_queue:
                self._enqueue_evidence(_ono374)
                self._submit_queue.append(_ono374)
                _acted374 += 1
                self._store.log_event('submit', f'断链清单自愈：订单 {_ono374} 无截图且无人在途队列，已自动排入补图与提交队列', run_id=self.run_id)
    ''').strip('\n')
    blines = body.splitlines()
    out_lines = []
    for ln in blines:
        out_lines.append(('    ' + ln) if ln.strip() else '')
    return header + '\n'.join(out_lines) + '\n'


def build_submit_claim(base):
    # 在 docstring 后插入 _defer374 闭包
    doc_end = base.index('"""\n', base.index('"""') + 3) + 4
    helper = (
        "\n    def _defer374(cool_sec, log_msg, max_retries=5):\n"
        "        _cnt_m374 = getattr(self, '_submit_retry_cnt374', None)\n"
        "        if not isinstance(_cnt_m374, dict):\n"
        "            _cnt_m374 = {}\n"
        "            self._submit_retry_cnt374 = _cnt_m374\n"
        "        _c374 = int(_cnt_m374.get(order_no, 0))\n"
        "        if _c374 >= max_retries:\n"
        "            return False\n"
        "        _cnt_m374[order_no] = _c374 + 1\n"
        "        _scd374 = getattr(self, '_submit_cd374', None)\n"
        "        if not isinstance(_scd374, dict):\n"
        "            _scd374 = {}\n"
        "            self._submit_cd374 = _scd374\n"
        "        import time as _t374sc\n"
        "        _scd374[order_no] = _t374sc.time() + cool_sec\n"
        "        _fr374 = getattr(self, '_force_recheck374', None)\n"
        "        if not isinstance(_fr374, set):\n"
        "            _fr374 = set()\n"
        "            self._force_recheck374 = _fr374\n"
        "        _fr374.add(order_no)\n"
        "        self._bump('failed')\n"
        "        if row.get('openid') and row.get('app_id'):\n"
        "            try:\n"
        "                self._store.set_customer_status(row['openid'], row['app_id'], claim_store.CUSTOMER_FAILED)\n"
        "            except Exception:\n"
        "                pass\n"
        "        self._store.log_event('submit', f'订单 {order_no} {log_msg}', run_id=self.run_id)\n"
        "        return True\n"
    )
    s = base[:doc_end] + helper + base[doc_end:]

    # 1) need_recheck 强制复查
    s = rep_once(s, "    if double:\n        need_recheck = True\n",
                 "    if double:\n        need_recheck = True\n    _fr374 = getattr(self, '_force_recheck374', None)\n    if isinstance(_fr374, set) and order_no in _fr374:\n        _fr374.discard(order_no)\n        need_recheck = True\n", 'sc_need_recheck')

    # 2) 复查失败（必须 return 防继续往下提交）
    s = rep_once(
        s,
        "        except Exception as error:\n            self._finish_submit(row, constants.REVIEW_SUBMIT_FAILED, constants.REASON_SUBMIT_RECHECK_FAILED, claim_store.CUSTOMER_MANUAL, error=f'登记状态复查失败: {error}')\n",
        "        except Exception as error:\n            if _defer374(900, f'登记状态复查失败，15分钟后自动重试（不转人工）: {error}'):\n                return\n            self._finish_submit(row, constants.REVIEW_MONTH_CLOSED, constants.REASON_SUBMIT_RECHECK_FAILED, claim_store.CUSTOMER_SKIPPED, error=f'登记状态复查多次失败: {error}', detail_log='复查多次失败自动跳过（不转人工）')\n            return\n",
        'sc_recheck_failed',
    )

    # 3) 余额支付提交前硬闸 + 组装失败改自动重试
    s = rep_once(
        s,
        "        fact = next((item for item in screen.orders if str(item.get('orderNo') or '') == order_no), None)\n",
        "        fact = next((item for item in screen.orders if str(item.get('orderNo') or '') == order_no), None)\n"
        "        _sub_pm374 = (fact.get('submit') or {}).get('payMethod') if isinstance(fact, dict) and isinstance(fact.get('submit'), dict) else None\n"
        "        if str((fact or {}).get('payMethod') or '') == '余额支付' or str(_sub_pm374 or '') == '余额支付':\n"
        "            self._finish_submit(row, constants.REVIEW_MONTH_CLOSED, 'balance_pay_forbidden', claim_store.CUSTOMER_SKIPPED, detail_log='余额支付订单不允许登记，自动排除')\n"
        "            if row.get('openid') and row.get('app_id'):\n"
        "                try:\n"
        "                    self._store.mark_star_pending(row['openid'], row['app_id'])\n"
        "                except Exception:\n"
        "                    pass\n"
        "            return\n",
        'sc_balance_precheck',
    )
    s = rep_once(
        s,
        "    except Exception as error:\n        self._finish_submit(row, constants.REVIEW_SUBMIT_FAILED, constants.REASON_SUBMIT_BUILD_FAILED, claim_store.CUSTOMER_MANUAL, error=f'提交体组装失败: {error}')\n",
        "    except Exception as error:\n"
        "        _err_txt374 = str(error or '')\n"
        "        if '余额支付' in _err_txt374:\n"
        "            self._finish_submit(row, constants.REVIEW_MONTH_CLOSED, 'balance_pay_forbidden', claim_store.CUSTOMER_SKIPPED, error=_err_txt374, detail_log='余额支付订单不允许登记，自动排除')\n"
        "            if row.get('openid') and row.get('app_id'):\n"
        "                try:\n"
        "                    self._store.mark_star_pending(row['openid'], row['app_id'])\n"
        "                except Exception:\n"
        "                    pass\n"
        "            return\n"
        "        if _defer374(900, f'提交体组装失败，15分钟后自动重试（不转人工）: {_err_txt374}', max_retries=4):\n"
        "            return\n"
        "        self._finish_submit(row, constants.REVIEW_MONTH_CLOSED, constants.REASON_SUBMIT_BUILD_FAILED, claim_store.CUSTOMER_SKIPPED, error=_err_txt374, detail_log='提交体组装多次失败自动跳过（不转人工）')\n"
        "        return\n",
        'sc_build_failed',
    )

    # 4) 提交返回非 ok 分支（余额支付排除 / 技术错误延迟重试 / 其他业务拒绝 skipped）
    old_fail = "            else:\n                self._finish_submit(row, constants.REVIEW_SUBMIT_FAILED, constants.REASON_SUBMIT_FAILED, claim_store.CUSTOMER_MANUAL, error=str(result.get('error') or '提交失败'), extra={'http_status': result.get('http_status')})\n"
    new_fail = (
        "            else:\n"
        "                _err_s374 = str(result.get('error') or '提交失败')\n"
        "                _hs374 = result.get('http_status')\n"
        "                if '余额支付' in _err_s374:\n"
        "                    self._finish_submit(row, constants.REVIEW_MONTH_CLOSED, 'balance_pay_forbidden', claim_store.CUSTOMER_SKIPPED, error=_err_s374, detail_log='余额支付订单不允许登记，自动排除')\n"
        "                    if row.get('openid') and row.get('app_id'):\n"
        "                        try:\n"
        "                            self._store.mark_star_pending(row['openid'], row['app_id'])\n"
        "                        except Exception:\n"
        "                            pass\n"
        "                elif _hs374 in (None, 429, 500, 502, 503, 504) or '超时' in _err_s374 or 'timeout' in _err_s374.lower():\n"
        "                    if not _defer374(900, f'提交遇临时错误，15分钟后自动重试（重试前先复查登记状态，不转人工）: {_err_s374}'):\n"
        "                        self._finish_submit(row, constants.REVIEW_MONTH_CLOSED, constants.REASON_SUBMIT_FAILED, claim_store.CUSTOMER_SKIPPED, error=_err_s374, detail_log='提交临时错误多次重试未成，自动跳过（不转人工）')\n"
        "                else:\n"
        "                    self._finish_submit(row, 'invalid', 'submit_rejected', claim_store.CUSTOMER_SKIPPED, error=_err_s374, extra={'http_status': _hs374}, detail_log='ERP 业务拒绝登记，自动跳过（不转人工）')\n"
    )
    s = rep_once(s, old_fail, new_fail, 'sc_submit_failed')

    # 5) 两处 submit_unverified -> 延迟重试（重试前强制复查 ERP）
    s = rep_once(
        s,
        "                if not _double_registrant_is_self(verified_record):\n                    self._finish_submit(row, constants.REVIEW_SUBMIT_UNVERIFIED, constants.REASON_SUBMIT_UNVERIFIED, claim_store.CUSTOMER_MANUAL, error=verify_error or '双记提交成功但复核里看不到双记人（ERP 没落上这一笔）', extra={'submitted': True, 'performance_mode': mode})\n                    return\n",
        "                if not _double_registrant_is_self(verified_record):\n                    _defer374(600, '双记提交后复核暂未看到双记人，10分钟后先复查登记状态再自动处理（不转人工）', max_retries=6)\n                    return\n",
        'sc_unverified_double',
    )
    s = rep_once(
        s,
        "                if not confirmed:\n                    self._finish_submit(row, constants.REVIEW_SUBMIT_UNVERIFIED, constants.REASON_SUBMIT_UNVERIFIED, claim_store.CUSTOMER_MANUAL, error=verify_error or '提交成功但复核查不到登记记录', extra={'submitted': True})\n                    return\n",
        "                if not confirmed:\n                    _defer374(600, '提交后复核暂未查到登记记录，10分钟后先复查登记状态再自动处理（不转人工）', max_retries=6)\n                    return\n",
        'sc_unverified_single',
    )
    return s


# ==================== 模块 -> [(key, func_name, class_name, builder)] ====================

PLAN = {
    'api_server.claim.claim_leak': [
        ('outcome_for_settlement', 'outcome_for_settlement', None, build_outcome_for_settlement),
        ('fetch_commission_rows', 'fetch_commission_rows', None, build_fetch_commission_rows),
    ],
    'api_server.claim.claim_verify': [
        ('eligible_orders', 'eligible_orders', None, build_eligible_orders),
    ],
    'api_server.claim.runner.verdict': [
        ('record_verdict', '_record_verdict', 'VerdictMixin', build_record_verdict),
    ],
    'api_server.claim.runner.collect': [
        ('on_messages', '_on_messages', 'CollectMixin', build_on_messages),
        ('judge_messages', '_judge_messages', 'CollectMixin', build_judge_messages),
        ('resolve_customer', '_resolve_customer', 'CollectMixin', build_resolve_customer),
    ],
    'api_server.claim.runner.search': [
        ('settle_search_failure', '_settle_search_failure', 'SearchMixin', build_settle_search_failure),
        ('on_search_messages', '_on_search_messages', 'SearchMixin', build_on_search_messages),
        ('finish_search_handoff', '_finish_search_handoff', 'SearchMixin', build_finish_search_handoff),
    ],
    'api_server.claim.runner.leak_flow': [
        ('start_leak', 'start_leak', 'LeakFlowMixin', build_start_leak),
        ('leak_candidates', '_leak_candidates', 'LeakFlowMixin', build_leak_candidates),
        ('on_leak_messages', '_on_leak_messages', 'LeakFlowMixin', build_on_leak_messages),
        ('judge_leak', '_judge_leak', 'LeakFlowMixin', build_judge_leak),
    ],
    'api_server.claim.runner.submit': [
        ('submit_claim', '_submit_claim', 'SubmitMixin', build_submit_claim),
        ('submit_pending', '_submit_pending', 'SubmitMixin', build_submit_pending),
    ],
}

# 这些函数修改后严禁引用 CUSTOMER_MANUAL / COMMISSION_MANUAL / 'manual' bump
NO_MANUAL_ASSERT_FUNCS = {
    '_record_verdict', '_settle_search_failure', '_judge_leak', '_submit_claim', '_submit_pending', 'outcome_for_settlement',
}


def find_code_exact(co, name):
    for k in co.co_consts:
        if isinstance(k, types.CodeType):
            if k.co_name == name:
                return k
            r = find_code_exact(k, name)
            if r is not None:
                return r
    return None


def main():
    data = open(SRC, 'rb').read()
    md5 = hashlib.md5(data).hexdigest()
    assert md5 == SRC_MD5, f'SRC md5 mismatch: {md5} != {SRC_MD5}'

    # 1) 基线源码与 373 真实字节码严格等价证明（防旧快照覆盖铁律）
    pyz0, toc0 = u.load_toc(SRC)
    n_base = be.assert_all_baselines(pyz0, toc0)
    print(f'[GATE] 基线等价证明通过 {n_base}/{len(be.TARGETS_374)}')

    # 2) 逐模块编译替换并 rebuild（每次 rebuild 前重新 load_mod 取最新 ctx）
    expected_codes = {}  # (mod, fn_name) -> new code object
    for mod, items in PLAN.items():
        co_mod, ctx = load_mod(data, mod)
        targets = set()
        new_code_map = {}
        for key, fn_name, cls_name, builder in items:
            assert count_code(co_mod, fn_name) == 1, f'{mod}::{fn_name} count={count_code(co_mod, fn_name)} != 1'
            base_src = be.load_baseline_src(key)
            orig_co = be.get_fn(pyz0, toc0, mod, fn_name, cls_name)
            new_src = builder(base_src)
            new_co = be.compile_for(orig_co, new_src, fn_name)
            # 门禁：函数内不再引用 manual 写入常量
            if fn_name in NO_MANUAL_ASSERT_FUNCS:
                assert 'COMMISSION_MANUAL' not in new_co.co_names, f'{fn_name} still references COMMISSION_MANUAL'
                if fn_name != 'outcome_for_settlement':
                    assert 'CUSTOMER_MANUAL' not in new_co.co_names, f'{fn_name} still references CUSTOMER_MANUAL'
            if fn_name in ('_record_verdict', '_settle_search_failure', '_judge_leak', '_submit_pending', '_leak_candidates'):
                # 源码层面也不再有 manual bump / COMMISSION_MANUAL 写入
                assert "'manual'" not in new_src or fn_name == '_leak_candidates', f'{fn_name} still has literal manual'
            new_code_map[fn_name] = new_co
            targets.add(fn_name)
            expected_codes[(mod, fn_name)] = new_co

        for fn_name, new_co in new_code_map.items():
            co_mod = replace_code_checked(co_mod, fn_name, new_co)
        assert_only_targets_changed(load_mod(data, mod)[0], co_mod, targets)
        data = p339.rebuild(data, mod, co_mod, ctx[0], ctx[1], ctx[2], ctx[3], ctx[4], ctx[5], ctx[6])

        # rebuild 后立即回读验证，确认落盘字节码确实是本次编译结果
        co_back, _ = load_mod(data, mod)
        for fn_name, new_co in new_code_map.items():
            rb = find_code_exact(co_back, fn_name)
            assert rb is not None and rb.co_code == new_co.co_code, f'readback co_code mismatch {mod}::{fn_name}'
        print(f'[BUILD] {mod} 写入并回读通过 {len(new_code_map)} 函数')

    # 3) 跨模块总回读：对全部 16 个函数逐一验证最终 exe 内字节码 == 新编译 code
    for (mod, fn_name), new_co in expected_codes.items():
        co_m, _ = load_mod(data, mod)
        rb = find_code_exact(co_m, fn_name)
        assert rb is not None and rb.co_code == new_co.co_code, f'final exe co_code mismatch {mod}::{fn_name}'
    print(f'[GATE] 最终 pyrt 16/16 目标函数逐一回读 co_code 完全一致')

    # 4) 非目标模块/引导规则源断言：_record_verdict 嵌套 _is_confirmed_guide / _is_explanatory 与 373 完全一致（防 366 事故回退）
    co_v_new, _ = load_mod(data, 'api_server.claim.runner.verdict')
    co_v_old, _ = load_mod(open(SRC, 'rb').read(), 'api_server.claim.runner.verdict')
    rv_new = find_code_exact(co_v_new, '_record_verdict')
    rv_old = find_code_exact(co_v_old, '_record_verdict')
    nest_new = {k.co_name: k for k in rv_new.co_consts if isinstance(k, types.CodeType)}
    nest_old = {k.co_name: k for k in rv_old.co_consts if isinstance(k, types.CodeType)}
    for nn in ('_is_confirmed_guide', '_is_explanatory', '_is_pay_guide'):
        assert nest_new[nn].co_code == nest_old[nn].co_code, f'{nn} bytecode changed! forbidden regression'
    # 370 金标、371 goto 回退、373 捡漏门禁直接对新产物跑
    sys.path.insert(0, r'D:/2026-12-04-23-31-49/tests')
    import test_pyrt_370_guide as g370
    import test_pyrt_371_goto as g371
    import test_pyrt_373_leak as l373

    tmp_out = OUT + '.tmp'
    open(tmp_out, 'wb').write(data)
    n_g = g370.run_suite(tmp_out)
    n_371 = g371.run_suite(tmp_out)
    l373.run_all(tmp_out)
    print(f'[GATE] 370 金标={n_g} / 371 goto={n_371} / 373 捡漏全部通过')
    os.replace(tmp_out, OUT)
    print(f'[DONE] pyrt 374 written: {OUT} size={len(data)} md5={hashlib.md5(data).hexdigest()}')


if __name__ == '__main__':
    main()
