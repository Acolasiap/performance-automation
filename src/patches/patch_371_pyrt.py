# -*- coding: utf-8 -*-
"""1.1.371 pyrt：主轮 goto 失败回退本人会话搜索 + switch_failed 2h 冷却防每轮空转（基于 370，md5 69d4b51d…）。

背景：370 部署后 30 分钟连跑 14 轮正常，但 49 个挂星客户（最后聊天 12-21~12-23）每轮 goto 报
「客户已失效或无法加载」落 failed → _on_collect 又收 failed → 14 轮被重复处理平均 13 次，
361 次 switch_failed 占掉每轮 60–80% 处理名额。

改动严格限定 4 个函数（其余全部函数子树字节级零改动）：
1) collect._on_goto：非 pickup 普通模式（not self._recheck_scope）取人 goto 失败时，回退一次搜索
   （走 362 本人 openid 搜索约束，task.detail 标记 fallback='main_goto_failed'）；每次 customer 对象最多 1 次。
   最终落 switch_failed 时写 2h 内存冷却 self._switch_fail_cd[(openid, app_id)] = now+7200（不写 last_processed_at、不推云）；
   goto 成功清除冷却。pickup 原 367 回退分支完全不动。
2) collect._on_collect：在原 customer_status 状态过滤后加冷却过滤（冷却期内 openid 直接 continue，不进 pending_screen）。
3) search._settle_search_failure：识别 task.detail.fallback == 'main_goto_failed' 且 customer.leak is None：
   一律落 CUSTOMER_FAILED（不落 manual 积压、不误判 invalid 去星）+ 写 2h 冷却。
   其他分支（含原 pickup 分支与 leak/manual 分支）一字不动。
4) search._finish_search_handoff：仅对 fallback == 'main_goto_failed' 任务在入口加
   opened_openid == customer.openid 硬闸（非本人拒绝交接走 _settle_search_failure，防把另一应用/他人会话预读消息判给客户）。
   非 main_goto_failed 任务保持原「另一应用记录」业务逻辑不变。

所有基线源码在构建时先做「与 370 真实字节码等价证明」（co_code/names/varnames/flags/非code常量逐项相等）后才应用增量替换。
构建末尾内建跑 370 引导金标测试，防引导规则回退。
"""
import sys
import types
import textwrap
import hashlib

assert sys.version_info[:2] == (3, 12)

sys.path[:0] = ['D:/2026-12-04-23-31-49', 'D:/2026-12-04-23-31-49/tests', 'D:/upgrade_343']
from patch_io import env_path, write_output
import patch_custom_v5 as v5
import patch_339_pickup as p339
import patch_deterministic_guide as v12
import patch_367_pyrt as p367
from patch_368_pyrt import load_mod, replace_code_checked, count_code, assert_only_targets_changed

SRC = env_path('PYRT_370_SRC', r'D:/upgrade_343/out/zhima-pyrt-370.exe')
OUT = env_path('PYRT_371_OUT', r'D:/upgrade_343/out/zhima-pyrt-371.exe')
SRC_MD5 = '69d4b51d808e8d30fb43277a5a18570b'

MOD_COLLECT = 'api_server.claim.runner.collect'
MOD_SEARCH = 'api_server.claim.runner.search'

# ---------------- 370 基线源码（构建时强制与真实字节码证明等价） ----------------
BASE_ON_COLLECT = r'''
def _on_collect(self, ok: bool, result: dict[str, Any], error: str) -> None:
    if not ok:
        self._fail_run(f'收集失败：{error or "页面未回报原因"}')
        return
    items = result.get('items')
    rows = [row for row in items if isinstance(row, dict)] if isinstance(items, list) else []
    new_count = 0
    for row in rows:
        openid = str(row.get('openid') or '')
        app_id = str(row.get('app_id') or row.get('appId') or '')
        if not (openid and app_id):
            continue
        if self._store.customer_status(openid, app_id) not in (None, claim_store.CUSTOMER_PENDING, claim_store.CUSTOMER_FAILED):
            continue
        import re as _dev_re
        _raw_devs = row.get('device_nos') or []
        if isinstance(_raw_devs, str):
            device_nos = [s for s in _dev_re.split(r'[^\dCcMm]+', _raw_devs) if s]
        elif isinstance(_raw_devs, (list, tuple)):
            device_nos = []
            for _d in _raw_devs:
                if isinstance(_d, str) and _dev_re.fullmatch(r'[0-9CcMm]{5,14}', _d):
                    device_nos.append(_d)
                else:
                    device_nos.extend(s for s in _dev_re.split(r'[^\dCcMm]+', str(_d or '')) if s)
        else:
            device_nos = []
        try:
            last_chat_ms = int(row.get('last_chat_time_ms') or 0)
        except (TypeError, ValueError):
            last_chat_ms = 0
        self._store.upsert_customer(openid, app_id, str(row.get('nickname') or ''), device_nos, claim_store.CUSTOMER_PENDING, last_chat_ms=last_chat_ms)
        if (openid, app_id) in self._customers:
            continue
        customer = CustomerRef(openid=openid, app_id=app_id, nickname=str(row.get('nickname') or ''), device_nos=device_nos, star_color=str(row.get('star_color') or ''), last_chat_ms=last_chat_ms)
        self._customers[(openid, app_id)] = customer
        self._pending_screen.append(customer)
        self._collect_needed -= 1
        self._batch_collected += 1
        self._collected_total += 1
        new_count += 1
        self._bump('collected')
    self._store.update_run(str(self.run_id), stats=self._stats)
    exhausted = result.get('exhausted') is True
    if new_count == 0 and rows:
        self._store.log_event('collect', '本轮回 0 条新客户，停止收集', run_id=self.run_id)
    if exhausted or not rows or new_count == 0:
        self._stop_batching = True
    if self._collect_needed <= 0 or self._stop_batching:
        self._collect_needed = 0
        self._collecting = False
'''

BASE_SETTLE_SEARCH_FAILURE = r'''
def _settle_search_failure(self, task, reason: str, message: str) -> None:
    customer = task.customer
    if customer.leak is not None and not customer.openid and not task.opened_openid:
        transient = reason == 'search_failed'
        self._bump('failed' if transient else 'manual')
        self._drop_search_task()
        self._note_leak_outcome(customer, claim_store.COMMISSION_FAILED if transient else claim_store.COMMISSION_MANUAL)
        self._store.log_event('leak', f'{customer.nickname or task.keyword} 取人失败（还没认出客户）: {message}', run_id=self.run_id)
        return
    if getattr(self, '_recheck_scope', '') == 'pickup' and customer.leak is None:
        detail = dict(task.detail or {})
        detail['error'] = message
        if reason == 'search_no_anchor':
            status = claim_store.CUSTOMER_INVALID
            final_reason = 'invalid_no_guidance'
            bucket = 'invalid'
            detail['note'] = '候选会话没有当前账号黄天胜的引导消息，自动判无效'
        elif reason in ('search_not_found', 'search_ambiguous'):
            status = claim_store.CUSTOMER_SKIPPED
            final_reason = 'other_agent_or_unfound' if reason == 'search_not_found' else 'search_ambiguous_skipped'
            bucket = 'skipped'
            detail['note'] = '搜访客找不到（可能在其他客服名下），自动跳过，不转人工'
        else:
            status = claim_store.CUSTOMER_FAILED
            final_reason = reason or 'search_failed'
            bucket = 'failed'
            detail['note'] = '搜索/点开临时失败，下轮自动重试'
        self._bump(bucket)
        self._drop_search_task()
        self._settle(customer, status, final_reason, detail)
        self._store.log_event('search', f'{customer.nickname or customer.openid} 取人自动处理（{bucket}/{final_reason}）: {message}', run_id=self.run_id)
        return
    if customer.leak is not None and not customer.openid:
        self._bind_leak_identity(customer, task)
    self._bump('manual')
    self._drop_search_task()
    self._settle(customer, claim_store.CUSTOMER_MANUAL, reason, {**task.detail, 'error': message})
    self._note_leak_outcome(customer, claim_store.COMMISSION_MANUAL)
    self._store.log_event('search', f'{customer.nickname or customer.openid} 取人失败: {message}', run_id=self.run_id)
'''

BASE_FINISH_HANDOFF = r'''
def _finish_search_handoff(self, task) -> None:
    """把「会话已停在胜出那一行」的客户交给读消息阶段（跳过切客户）。

        三件事必须在这里定死：
        - `customer.search_opened = True` → 读消息阶段不再发 `goto_customer`（那种客户切不过去）；
        - `customer.prefetched` = **取人时为打分读到的这一次会话** → 判定直接用它，不再读第二遍
          （页面读会话没有目标参数，晚一步读就可能读到被后面取人点开的别人的会话）；
        - `_chat_open_key` 记成**实际打开的那个 openid**（可能是同一设备号在另一个应用下的记录）
          → 出图阶段据此判定「要不要先切过去」。app_id 这里拿不到（结果行只有 openid），
          所以记成空串，由 `_chat_matches` 按 openid 判——不能因此再切一次，一切就把会话弄丢。

        **捡漏客户的身份就是在这里定下来的**（佣金行只有设备号）：`friend_openid` +
        `friend_app_id`（`chat.friend.wechatapp_id`）+ 建档（`source=commission`）。
        app_id 拿不到（老工具箱没回这个字段）时按空串建档并**记一笔** —— 清星标会因为缺 app_id
        回 `unknown`，但那笔欠账留着、下次还能补，比「拿页面 hash 的 app_id 建错应用」好。
        """
    customer = task.customer
    customer.search_opened = True
    customer.prefetched = list(task.best_rows) or None
    if task.opened_openid:
        self._chat_open_key = (task.opened_openid, '')
        if task.opened_openid != customer.openid:
            task.detail['evidence_app_note'] = f'证据取自另一应用记录（openid={task.opened_openid}）'
    if customer.leak is not None and not customer.openid:
        self._bind_leak_identity(customer, task)
    self._store.log_event(
        'search',
        f'{customer.nickname or customer.openid} 取人成功（第 {(task.best_index or 0) + 1} 行）',
        run_id=self.run_id,
    )
    self._drop_search_task()
    self._awaiting_messages.append(customer)
'''


def _strip_code_consts(co):
    return tuple(k for k in co.co_consts if not isinstance(k, types.CodeType))


def assert_co_equiv(a, b, label=''):
    assert a.co_code == b.co_code, f'{label} co_code mismatch'
    assert a.co_names == b.co_names, f'{label} co_names mismatch'
    assert a.co_varnames == b.co_varnames, f'{label} co_varnames mismatch'
    assert a.co_cellvars == b.co_cellvars and a.co_freevars == b.co_freevars, f'{label} closure mismatch'
    assert _strip_code_consts(a) == _strip_code_consts(b), f'{label} non-code consts mismatch'
    ca = [k for k in a.co_consts if isinstance(k, types.CodeType)]
    cb = [k for k in b.co_consts if isinstance(k, types.CodeType)]
    assert len(ca) == len(cb), f'{label} nested code count mismatch'
    for x, y in zip(ca, cb):
        assert_co_equiv(x, y, label + '/' + x.co_name)


def compile_for(orig_co, src, name):
    src_clean = textwrap.dedent(src).strip()
    # 与原函数保持一致的 CO_FUTURE_ANNOTATIONS (0x1000000) 标志，确保注解与 flags 完全同构
    if orig_co.co_flags & 0x1000000:
        full = 'from __future__ import annotations\n' + src_clean
        ns = {}
    else:
        full = src_clean
        from typing import Any, Optional
        ns = {'Any': Any, 'Optional': Optional, 'dict': dict}
    exec(compile(full, '<p371>', 'exec'), ns)
    co = ns[name].__code__
    assert co.co_flags == orig_co.co_flags, f'{name} compiled flags {co.co_flags} != orig {orig_co.co_flags}'
    return co


# ---------------- 在已证明等价的源码上应用 371 增量 ----------------
COOLDOWN_WRITE_SNIPPET = (
    "                    _cd = getattr(self, '_switch_fail_cd', None)\n"
    "                    if not isinstance(_cd, dict):\n"
    "                        _cd = {}\n"
    "                        self._switch_fail_cd = _cd\n"
    "                    import time as _time_cd\n"
    "                    _cd[(customer.openid, customer.app_id)] = _time_cd.time() + 7200\n"
)


def build_on_goto_371():
    s = textwrap.dedent(p367.build_on_goto_367()).strip()
    # 1) 主轮（非 pickup 等 recheck scope）goto 失败回退一次本人会话搜索
    old_fb_tail = (
        "                    self._bump('failed')\n"
        "                    self._settle(customer, claim_store.CUSTOMER_FAILED, 'switch_failed', {'error': error})\n"
        "                    self._pop_awaiting()\n"
        "                    return"
    )
    assert s.count(old_fb_tail) == 1
    new_fb_tail = (
        "                    if not self._recheck_scope and customer.openid and not getattr(customer, '_main_search_fb', False):\n"
        "                        if list(customer.device_nos or []) or str(customer.nickname or '').strip():\n"
        "                            try:\n"
        "                                customer._main_search_fb = True\n"
        "                            except Exception:\n"
        "                                pass\n"
        "                            try:\n"
        "                                self._pop_awaiting()\n"
        "                                self._start_search(customer, constants.SEARCH_PURPOSE_REGISTER, {'fallback': 'main_goto_failed', 'error': str(error or '')})\n"
        "                                self._store.log_event('search', '主轮 goto 失败回退本人会话搜索 openid=' + str(customer.openid), run_id=self.run_id)\n"
        "                                return\n"
        "                            except Exception as _mfb_err:\n"
        "                                self._store.log_event('search', '主轮回退搜索异常: ' + str(_mfb_err), run_id=self.run_id)\n"
        + COOLDOWN_WRITE_SNIPPET
        + old_fb_tail
    )
    s = s.replace(old_fb_tail, new_fb_tail, 1)

    # 2) goto 成功清除冷却
    old_ok = "                    self._chat_open_key = (customer.openid, customer.app_id)"
    assert s.count(old_ok) == 1
    new_ok = (
        "                    _cd_ok = getattr(self, '_switch_fail_cd', None)\n"
        "                    if isinstance(_cd_ok, dict):\n"
        "                        _cd_ok.pop((customer.openid, customer.app_id), None)\n"
        + old_ok
    )
    s = s.replace(old_ok, new_ok, 1)
    return s


def build_on_collect_371():
    s = textwrap.dedent(BASE_ON_COLLECT).strip()
    anchor = "        import re as _dev_re\n"
    assert s.count(anchor) == 1
    cd_filter = (
        "        _cd_map = getattr(self, '_switch_fail_cd', None)\n"
        "        if isinstance(_cd_map, dict) and _cd_map:\n"
        "            import time as _time_cd\n"
        "            _until = _cd_map.get((openid, app_id), 0)\n"
        "            if _until:\n"
        "                if float(_until) > _time_cd.time():\n"
        "                    continue\n"
        "                _cd_map.pop((openid, app_id), None)\n"
        + anchor
    )
    s = s.replace(anchor, cd_filter, 1)
    return s


def build_settle_search_failure_371():
    s = textwrap.dedent(BASE_SETTLE_SEARCH_FAILURE).strip()
    anchor = "    if getattr(self, '_recheck_scope', '') == 'pickup' and customer.leak is None:\n"
    assert s.count(anchor) == 1
    main_fb_branch = (
        "    if customer.leak is None and (task.detail or {}).get('fallback') == 'main_goto_failed':\n"
        "        detail = dict(task.detail or {})\n"
        "        detail['error'] = message\n"
        "        final_reason = reason or 'search_failed'\n"
        "        _cd = getattr(self, '_switch_fail_cd', None)\n"
        "        if not isinstance(_cd, dict):\n"
        "            _cd = {}\n"
        "            self._switch_fail_cd = _cd\n"
        "        import time as _time_cd\n"
        "        _cd[(customer.openid, customer.app_id)] = _time_cd.time() + 7200\n"
        "        self._bump('failed')\n"
        "        self._drop_search_task()\n"
        "        self._settle(customer, claim_store.CUSTOMER_FAILED, final_reason, detail)\n"
        "        self._store.log_event('search', f'{customer.nickname or customer.openid} 主轮 goto 回退搜索未成功（落 failed 冷却 2h）: {message}', run_id=self.run_id)\n"
        "        return\n"
        + anchor
    )
    s = s.replace(anchor, main_fb_branch, 1)
    return s


def build_finish_handoff_371():
    s = textwrap.dedent(BASE_FINISH_HANDOFF).strip()
    anchor = "    customer = task.customer\n"
    assert s.count(anchor) == 1
    guard = (
        "    customer = task.customer\n"
        "    if (task.detail or {}).get('fallback') == 'main_goto_failed':\n"
        "        if str(task.opened_openid or '') != str(customer.openid or ''):\n"
        "            self._settle_search_failure(task, 'search_not_self_session', f'回退会话非本人 openid（{task.opened_openid} != {customer.openid}），拒绝交接')\n"
        "            return\n"
    )
    s = s.replace(anchor, guard, 1)
    return s


def main():
    data = open(SRC, 'rb').read()
    assert hashlib.md5(data).hexdigest() == SRC_MD5, 'SRC md5 mismatch'

    # ---- 基线等价证明（在动刀前证明基线源码与 370 真实字节码完全一致） ----
    co_col, ctx_col = load_mod(data, MOD_COLLECT)
    og370 = v12.find_code(co_col, '_on_goto')
    oc370 = v12.find_code(co_col, '_on_collect')
    base_goto_co = compile_for(og370, p367.build_on_goto_367(), '_on_goto')
    assert_co_equiv(base_goto_co, og370, 'base _on_goto')
    base_oc_co = compile_for(oc370, BASE_ON_COLLECT, '_on_collect')
    assert_co_equiv(base_oc_co, oc370, 'base _on_collect')

    co_se, ctx_se = load_mod(data, MOD_SEARCH)
    ssf370 = v12.find_code(co_se, '_settle_search_failure')
    fh370 = v12.find_code(co_se, '_finish_search_handoff')
    assert_co_equiv(compile_for(ssf370, BASE_SETTLE_SEARCH_FAILURE, '_settle_search_failure'), ssf370, 'base _settle_search_failure')
    assert_co_equiv(compile_for(fh370, BASE_FINISH_HANDOFF, '_finish_search_handoff'), fh370, 'base _finish_search_handoff')
    print('基线字节码等价证明 4/4 全部通过')

    # ---- 编译 371 修改版并替换 ----
    new_og = compile_for(og370, build_on_goto_371(), '_on_goto')
    new_oc = compile_for(oc370, build_on_collect_371(), '_on_collect')
    assert count_code(co_col, '_on_goto') == 1 and count_code(co_col, '_on_collect') == 1
    co_col2 = replace_code_checked(co_col, '_on_goto', new_og)
    co_col2 = replace_code_checked(co_col2, '_on_collect', new_oc)
    assert_only_targets_changed(co_col, co_col2, {'_on_goto', '_on_collect'})
    data = p339.rebuild(data, MOD_COLLECT, co_col2, ctx_col[0], ctx_col[1], ctx_col[2], ctx_col[3], ctx_col[4], ctx_col[5], ctx_col[6])

    # 铁律：p339.rebuild 使用传入 pyz/toc 拼包，跨模块第二次 rebuild 前必须从最新 data 重新 load_mod 取 ctx，否则旧 pyz 会盖回前次修改！
    co_se, ctx_se = load_mod(data, MOD_SEARCH)
    ssf370 = v12.find_code(co_se, '_settle_search_failure')
    fh370 = v12.find_code(co_se, '_finish_search_handoff')
    new_ssf = compile_for(ssf370, build_settle_search_failure_371(), '_settle_search_failure')
    new_fh = compile_for(fh370, build_finish_handoff_371(), '_finish_search_handoff')
    assert count_code(co_se, '_settle_search_failure') == 1 and count_code(co_se, '_finish_search_handoff') == 1
    co_se2 = replace_code_checked(co_se, '_settle_search_failure', new_ssf)
    co_se2 = replace_code_checked(co_se2, '_finish_search_handoff', new_fh)
    assert_only_targets_changed(co_se, co_se2, {'_settle_search_failure', '_finish_search_handoff'})
    data = p339.rebuild(data, MOD_SEARCH, co_se2, ctx_se[0], ctx_se[1], ctx_se[2], ctx_se[3], ctx_se[4], ctx_se[5], ctx_se[6])

    # ---- 全部 4 个目标函数落盘 co_code 回读硬校验（任一未写入立即失败） ----
    co_c_chk, _ = load_mod(data, MOD_COLLECT)
    co_s_chk, _ = load_mod(data, MOD_SEARCH)
    for mod_co, nm, exp in (
        (co_c_chk, '_on_goto', new_og),
        (co_c_chk, '_on_collect', new_oc),
        (co_s_chk, '_settle_search_failure', new_ssf),
        (co_s_chk, '_finish_search_handoff', new_fh),
    ):
        f = v12.find_code(mod_co, nm)
        assert f is not None and f.co_code == exp.co_code and f.co_consts == exp.co_consts or (f and f.co_code == exp.co_code), f'{nm} bytecode NOT persisted in PYZ!'
    assert 'main_goto_failed' in [k for k in v12.find_code(co_c_chk, '_on_goto').co_consts if isinstance(k, str)] or any(isinstance(t, tuple) and 'main_goto_failed' in t for t in v12.find_code(co_c_chk, '_on_goto').co_consts), 'main_goto_failed marker missing after reload!'

    # ---- 引导金标门禁（确保 370 引导规则 0 回退） ----
    import os
    sys.path.insert(0, r'D:/2026-12-04-23-31-49/tests')
    os.environ['PYRT_370_EXE_FOR_GATE'] = '1'
    import test_pyrt_370_guide as g370
    write_output(OUT, data)
    n = g370.run_suite(OUT)
    print(f'pyrt 371 written {OUT} size={len(data)} md5={hashlib.md5(data).hexdigest()} golden 370 gate PASS ({n} cases)')


if __name__ == '__main__':
    main()
