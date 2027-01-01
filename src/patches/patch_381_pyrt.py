# -*- coding: utf-8 -*-
"""1.1.381 pyrt：把「订单全集 − 终态账本」差集合进尾量补漏（recheck scope=pickup）。

第一性原理：
- 尾量补漏的设计职责本来就是「搜索当前客服 + 当前自然月 + 全部应用的全量客户」兜底，
  但现实现按 openid 启发式（handled / status != failed / claimed_devs / star_pending）
  决定谁能进池，导致主流程处理过却没提交的订单被永久排除。
- 改为以 order_no 为唯一主键：源端订单全集（搜索全量客户设备号 × 奇成直查）减去
  终态账本 claim_ledger 与已知事实，差集订单对应的客户才进尾量补漏筛查/判定/提交。
- 星标排除降级为去重提示：差集命中的星标客户同样由尾量补漏兜底提交（用户拍板）。
- 历史订单一次性 seed 为 historical_excluded，只处理上线后新单，绝不重提历史 300+ 单。
- 判定/提交口径完全复用现有 claim_verify / _submit_claim，不改业务规则。
- 380 的持久化 pending 回填保留。

改动仅 4 个函数、4 个模块：
  1) api_server.claim.claim_store.ClaimAutomationStore._initialize：加 3 张表
  2) api_server.claim.claim_automation._handle_claim_auto_recheck：pickup 差集驱动
  3) api_server.claim.runner.base.start_recheck：新增可选 force_openids（默认 None 保持 366 门禁）
  4) api_server.claim.runner.submit._finish_submit：终态写 claim_ledger
"""
import sys
import os
import types
import hashlib
import textwrap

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
import patch_371_pyrt as p371
import patch_366_pyrt as p366

SRC = os.environ.get('PYRT_381_SRC', r'C:\Users\Administrator\AppData\Roaming\zhima-desktop\zhima-hotpatch\pyrt\zhima-pyrt.exe')
OUT = os.environ.get('PYRT_381_OUT', r'D:/upgrade_343/out/zhima-pyrt-381.exe')
SRC_MD5 = '36e3a0a2522fbe2c9515655d53be3bbb'

MOD_STORE = 'api_server.claim.claim_store'
MOD_AUTO = 'api_server.claim.claim_automation'
MOD_BASE = 'api_server.claim.runner.base'
MOD_SUBMIT = 'api_server.claim.runner.submit'

DDL_LEDGER = """
                CREATE TABLE IF NOT EXISTS claim_ledger (
                    order_no TEXT PRIMARY KEY,
                    openid TEXT NOT NULL DEFAULT '',
                    app_id TEXT NOT NULL DEFAULT '',
                    device_no TEXT NOT NULL DEFAULT '',
                    amount REAL,
                    paid_at INTEGER NOT NULL DEFAULT 0,
                    state TEXT NOT NULL,
                    reason TEXT NOT NULL DEFAULT '',
                    source TEXT NOT NULL DEFAULT '',
                    decided_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL
                )
                """

DDL_UNIVERSE = """
                CREATE TABLE IF NOT EXISTS auto_order_universe (
                    order_no TEXT PRIMARY KEY,
                    device_no TEXT NOT NULL DEFAULT '',
                    openid TEXT NOT NULL DEFAULT '',
                    amount REAL,
                    paid_at INTEGER NOT NULL DEFAULT 0,
                    fetched_at INTEGER NOT NULL
                )
                """

DDL_SCAN = """
                CREATE TABLE IF NOT EXISTS auto_universe_scan (
                    device_no TEXT PRIMARY KEY,
                    scanned_at INTEGER NOT NULL,
                    order_count INTEGER NOT NULL DEFAULT 0
                )
                """

DDL_INDEX = (
    'CREATE INDEX IF NOT EXISTS idx_claim_ledger_state ON claim_ledger(state)',
    'CREATE INDEX IF NOT EXISTS idx_order_universe_paid ON auto_order_universe(paid_at)',
)


def build_init_380(live_co):
    """从 380 字节码常量还原 _initialize 源码（基线等价证明用，避免手抄 DDL 偏差）。"""
    strs = [x for x in live_co.co_consts if isinstance(x, str)]
    ddls = [x for x in strs if x.strip().startswith('CREATE')]
    assert len(ddls) == 14, f'unexpected DDL count {len(ddls)}'
    lines = [
        'def _initialize(self):',
        '    self._database_path.parent.mkdir(parents=True, exist_ok=True)',
        '    with self._connect() as connection:',
        f'        connection.execute({ddls[0]!r})',
        "        columns = {row['name'] for row in connection.execute('PRAGMA table_info(auto_customers)').fetchall()}",
        "        if 'star_pending' not in columns:",
        "            connection.execute('ALTER TABLE auto_customers ADD COLUMN star_pending INTEGER NOT NULL DEFAULT 0')",
        "        if 'last_chat_ms' not in columns:",
        "            connection.execute('ALTER TABLE auto_customers ADD COLUMN last_chat_ms INTEGER NOT NULL DEFAULT 0')",
        "        if 'source' not in columns:",
        "            connection.execute(f\"ALTER TABLE auto_customers ADD COLUMN source TEXT NOT NULL DEFAULT '{SOURCE_STAR}'\")",
    ]
    for ddl in ddls[1:]:
        lines.append(f'        connection.execute({ddl!r})')
    lines.extend([
        "        _cols_live = {row['name'] for row in connection.execute('PRAGMA table_info(auto_customers)').fetchall()}",
        "        if 'last_live_check_at' not in _cols_live:",
        "            connection.execute('ALTER TABLE auto_customers ADD COLUMN last_live_check_at INTEGER NOT NULL DEFAULT 0')",
    ])
    return '\n'.join(lines) + '\n'


def build_init_381(live_co):
    s = build_init_380(live_co)
    anchor = "            connection.execute('ALTER TABLE auto_customers ADD COLUMN last_live_check_at INTEGER NOT NULL DEFAULT 0')\n"
    assert s.count(anchor) == 1
    extra = (
        f'        connection.execute({DDL_LEDGER!r})\n'
        f'        connection.execute({DDL_UNIVERSE!r})\n'
        f'        connection.execute({DDL_SCAN!r})\n'
        + ''.join(f'        connection.execute({d!r})\n' for d in DDL_INDEX)
    )
    return s.replace(anchor, anchor + extra, 1)


def build_start_recheck_381():
    s = p366.build_start_recheck()
    old_sig = 'def start_recheck(self, limit=0, scope=constants.RECHECK_SCOPE_NEW, exclude_openids=None):'
    assert s.count(old_sig) == 1
    s = s.replace(old_sig, 'def start_recheck(self, limit=0, scope=constants.RECHECK_SCOPE_NEW, exclude_openids=None, force_openids=None):', 1)
    old = (
        "        if scope == 'pickup':\n"
        "            _ex_ids = {str(x) for x in (exclude_openids or []) if x}\n"
        "            _ex_pre = {x.split('.')[0] for x in _ex_ids if '.' in x}\n"
        "            _kept = []\n"
        "            for _rec in records:\n"
        "                _o = str(_rec.get('openid') or '')\n"
        "                if not _o:\n"
        "                    continue\n"
        "                if int(_rec.get('star_pending') or 0) == 1:\n"
        "                    continue\n"
        "                if _o in _ex_ids or _o.split('.')[0] in _ex_pre:\n"
        "                    continue\n"
        "                _kept.append(_rec)\n"
        "            records = _kept\n"
    )
    assert s.count(old) == 1, 'start_recheck pickup anchor missing'
    new = (
        "        if scope == 'pickup':\n"
        "            _ex_ids = {str(x) for x in (exclude_openids or []) if x}\n"
        "            _ex_pre = {x.split('.')[0] for x in _ex_ids if '.' in x}\n"
        "            _force381 = {str(x) for x in (force_openids or []) if x}\n"
        "            _kept = []\n"
        "            for _rec in records:\n"
        "                _o = str(_rec.get('openid') or '')\n"
        "                if not _o:\n"
        "                    continue\n"
        "                if _force381:\n"
        "                    if _o not in _force381:\n"
        "                        continue\n"
        "                else:\n"
        "                    if int(_rec.get('star_pending') or 0) == 1:\n"
        "                        continue\n"
        "                    if _o in _ex_ids or _o.split('.')[0] in _ex_pre:\n"
        "                        continue\n"
        "                _kept.append(_rec)\n"
        "            records = _kept\n"
    )
    return s.replace(old, new, 1)


def build_finish_submit_380():
    s = open(r'D:/upgrade_343/manual_audit/base375/_finish_submit.py', encoding='utf-8').read().strip()
    block = (
        "    if review_state in (constants.REVIEW_REGISTERED, constants.REVIEW_DOUBLE_REGISTERED):\n"
        "        try:\n"
        "            from .. import custom_bridge\n"
        "            _dev = str(row.get('device_no') or '')\n"
        "            custom_bridge.upload_screenshot_async(self._store, order_no, _dev, self._log)\n"
        "        except Exception:\n"
        "            pass\n"
    )
    assert s.count(block) == 1, '_finish_submit 375 anchor missing'
    return s.replace(block, '', 1)


def build_finish_submit_381():
    s = build_finish_submit_380()
    anchor = "    self._store.log_event('submit', message, run_id=self.run_id)"
    assert s.count(anchor) == 1
    tail = r'''
    # 1.1.381：终态写账本；只有明确结局落终态，失败/待复核保持无终态以便差集重试
    if order_no and review_state in ('registered', 'registered_double', 'double_registered',
                                     'registered_elsewhere', 'disputable', 'month_closed', 'register_skipped'):
        try:
            _st381 = 'registered_backend' if review_state in ('registered', 'registered_double', 'double_registered') else 'terminal_' + str(review_state)
            with self._store._lock:
                _cn381 = self._store._connect()
                try:
                    _cn381.execute(
                        "INSERT INTO claim_ledger(order_no,openid,app_id,device_no,amount,paid_at,state,reason,source,decided_at,updated_at) "
                        "VALUES(?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(order_no) DO UPDATE SET "
                        "state=excluded.state, reason=excluded.reason, source=excluded.source, "
                        "decided_at=excluded.decided_at, updated_at=excluded.updated_at "
                        "WHERE claim_ledger.state NOT IN ('historical_excluded','registered_backend')",
                        (order_no, openid, app_id, str(row.get('device_no') or ''), None, 0,
                         _st381, str(reason or ''), 'submit', int(time.time()), int(time.time())))
                    _cn381.commit()
                finally:
                    _cn381.close()
        except Exception:
            pass
'''
    return s.replace(anchor, anchor + tail, 1)


RECONCILE_BLOCK = r'''        # === 1.1.381 尾量补漏：订单全集 − 终态账本 差集驱动 ===
        import json as _j381
        import re as _re381
        import time as _t381
        import concurrent.futures as _cf381
        from . import claim_screen as _cs381
        store = claim_store_instance()
        _now381 = int(_t381.time())
        _month381 = _t381.strftime('%Y-%m')
        _dev381 = set()
        _d_re381 = _re381.compile(r'[^\dCcMm]+')
        _add_devs381 = lambda _v: _dev381.update(x for x in _d_re381.split(' '.join(map(str, _v or []))) if 5 <= len(x) <= 14)
        for _c381 in cands:
            if isinstance(_c381, dict):
                _dv381 = _c381.get('device_nos')
                if isinstance(_dv381, str):
                    _dv381 = [x for x in _d_re381.split(_dv381) if x]
                _add_devs381(_dv381)
        _diff_dev381 = set()
        _diff_oid381 = set()
        _stat381 = {}
        with store._lock:
            _cn381 = store._connect()
            try:
                # 1) 上线前历史一次性 seed：绝不重提历史漏单
                if not _cn381.execute("SELECT value FROM auto_sync_meta WHERE key='ledger_seed_381'").fetchone():
                    for _sql381 in (
                        "INSERT OR IGNORE INTO claim_ledger(order_no,openid,app_id,device_no,state,reason,source,decided_at,updated_at) "
                        "SELECT order_no,openid,app_id,device_no,'historical_excluded','seed_before_381','auto_claims',?,? FROM auto_claims",
                        "INSERT OR IGNORE INTO claim_ledger(order_no,openid,app_id,device_no,state,reason,source,decided_at,updated_at) "
                        "SELECT wx_order_number,'','','','historical_excluded','seed_before_381','auto_commission_rows',?,? FROM auto_commission_rows",
                        "INSERT OR IGNORE INTO claim_ledger(order_no,openid,app_id,device_no,state,reason,source,decided_at,updated_at) "
                        "SELECT order_no,openid,app_id,device_no,'historical_excluded','seed_before_381','auto_disputes',?,? FROM auto_disputes",
                    ):
                        _cn381.execute(_sql381, (_now381, _now381))
                    _cn381.execute("INSERT OR REPLACE INTO auto_sync_meta(key,value) VALUES('ledger_seed_381',?)", (str(_now381),))
                    _cn381.commit()
                if not _cn381.execute("SELECT value FROM auto_sync_meta WHERE key='universe_field_fix_381'").fetchone():
                    _cn381.execute('DELETE FROM auto_universe_scan')
                    _cn381.execute('DELETE FROM auto_order_universe')
                    _cn381.execute("INSERT OR REPLACE INTO auto_sync_meta(key,value) VALUES('universe_field_fix_381',?)", (str(_now381),))
                    _cn381.commit()
                # 2) 设备全集：搜索当前自然月客户 ∪ 本地客户池 ∪ 设备查询缓存
                for _r381 in _cn381.execute('SELECT device_nos FROM auto_customers'):
                    try:
                        _add_devs381(_j381.loads(_r381['device_nos'] or '[]'))
                    except Exception:
                        pass
                for _r381 in _cn381.execute('SELECT device_no FROM auto_device_queries'):
                    _add_devs381([_r381['device_no']])
                # 3) 24h 内已扫设备跳过，逐轮收敛到全集
                _seen381 = {str(_r381['device_no']) for _r381 in _cn381.execute(
                    'SELECT device_no FROM auto_universe_scan WHERE scanned_at > ?', (_now381 - 86400,))}
                _todo381 = sorted(_dev381 - _seen381)[:2400]
                _stat381['devices'] = len(_dev381)
                _stat381['scan'] = len(_todo381)
            finally:
                _cn381.close()
        # 4) 奇成直查订单全集（并发 12，预算 180s），落 auto_order_universe
        if _todo381:
            def _fetch381(_d):
                try:
                    return (_d, list(_cs381.fetch_orders(_d, log=lambda _m: None) or []))
                except Exception:
                    return (_d, [])
            _deadline381 = _t381.monotonic() + 120
            _done381 = 0
            for _off381 in range(0, len(_todo381), 300):
                if _t381.monotonic() >= _deadline381:
                    break
                _chunk381 = _todo381[_off381:_off381 + 300]
                _ex381 = _cf381.ThreadPoolExecutor(max_workers=12)
                _futs381 = [_ex381.submit(_fetch381, _d) for _d in _chunk381]
                _scanned381 = []
                _upserts381 = []
                try:
                    for _f381 in _futs381:
                        _rem381 = _deadline381 - _t381.monotonic()
                        if _rem381 <= 0:
                            break
                        try:
                            _dev_v381, _rows381 = _f381.result(timeout=min(_rem381, 20))
                        except Exception:
                            break
                        _scanned381.append((_dev_v381, _now381, len(_rows381)))
                        for _o381 in _rows381:
                            if not isinstance(_o381, dict):
                                continue
                            _ono381 = str(_o381.get('orderNo') or _o381.get('orderNumber') or '').strip()
                            if not _ono381:
                                continue
                            _paid381 = str(_o381.get('paidAt') or _o381.get('createTime') or '')
                            if _month381 not in _paid381:
                                continue
                            try:
                                _amt381 = float(_o381.get('orderAmount') or _o381.get('orderActualPayMoney') or _o381.get('orderMoney') or 0)
                            except (TypeError, ValueError):
                                _amt381 = 0.0
                            _upserts381.append((_ono381, str(_o381.get('deviceNo') or _dev_v381), str(_o381.get('openid') or ''),
                                                _amt381, _paid381, _now381))
                finally:
                    _ex381.shutdown(wait=False, cancel_futures=True)
                if _scanned381:
                    with store._lock:
                        _cn381 = store._connect()
                        try:
                            _cn381.executemany(
                                "INSERT INTO auto_order_universe(order_no,device_no,openid,amount,paid_at,fetched_at) "
                                "VALUES(?,?,?,?,?,?) ON CONFLICT(order_no) DO UPDATE SET "
                                "device_no=excluded.device_no, openid=excluded.openid, amount=excluded.amount, "
                                "paid_at=excluded.paid_at, fetched_at=excluded.fetched_at", _upserts381)
                            _cn381.executemany('INSERT OR REPLACE INTO auto_universe_scan(device_no,scanned_at,order_count) VALUES(?,?,?)', _scanned381)
                            _cn381.commit()
                        finally:
                            _cn381.close()
                    _done381 += len(_scanned381)
                _stat381['scanned_now'] = _done381
        # 5) 终态事实并集 + 差集：universe − (claim_ledger ∪ auto_claims ∪ 佣金结局 ∪ 争议)
        with store._lock:
            _cn381 = store._connect()
            try:
                _ledger_ono381 = {str(_r381[0]) for _r381 in _cn381.execute('SELECT order_no FROM claim_ledger')}
                _known_ono381 = {str(_r381[0]) for _r381 in _cn381.execute('SELECT order_no FROM auto_claims')}
                _known_ono381 |= {str(_r381[0]) for _r381 in _cn381.execute(
                    "SELECT wx_order_number FROM auto_commission_rows WHERE outcome != ''")}
                _known_ono381 |= {str(_r381[0]) for _r381 in _cn381.execute('SELECT order_no FROM auto_disputes')}
                _term381 = _ledger_ono381 | _known_ono381
                for _r381 in _cn381.execute('SELECT order_no,device_no,openid,paid_at FROM auto_order_universe'):
                    _ono381 = str(_r381['order_no'] or '')
                    if not _ono381 or _ono381 in _term381:
                        continue
                    if _month381 not in str(_r381['paid_at'] or ''):
                        continue
                    _d381 = str(_r381['device_no'] or '')
                    if _d381:
                        _diff_dev381.add(_d381)
                    _o381 = str(_r381['openid'] or '')
                    if _o381:
                        _diff_oid381.add(_o381)
                for _r381 in _cn381.execute('SELECT openid,device_nos FROM auto_customers'):
                    try:
                        _ds381 = [str(x) for x in _j381.loads(_r381['device_nos'] or '[]')]
                    except Exception:
                        _ds381 = []
                    if any(_d381 in _diff_dev381 for _d381 in _ds381):
                        _diff_oid381.add(str(_r381['openid'] or ''))
                _stat381['orders'] = _cn381.execute('SELECT COUNT(*) FROM auto_order_universe').fetchone()[0]
                _stat381['terminal'] = len(_term381)
                _stat381['diff_dev'] = len(_diff_dev381)
                _stat381['diff_oid'] = len(_diff_oid381)
            finally:
                _cn381.close()
        store.log_event('recheck',
                        f"尾量补漏订单全集对账 设备{_stat381.get('devices',0)}/本轮扫{_stat381.get('scan',0)}/"
                        f"当月订单{_stat381.get('orders',0)}/终态{_stat381.get('terminal',0)}/"
                        f"差集设备{_stat381.get('diff_dev',0)}/差集客户{_stat381.get('diff_oid',0)}")
        _force381_openids = sorted(x for x in _diff_oid381 if x)
'''


def build_handler_381():
    s = p366.build_handler()
    anchor = "        store = claim_store_instance()\n        known = {}\n"
    assert s.count(anchor) == 1
    s = s.replace(anchor, RECONCILE_BLOCK + anchor, 1)

    # 差集驱动替换旧 openid 启发式过滤
    old_filter = (
        "            if oid in handled:\n"
        "                continue\n"
        "            st = known.get((oid, aid))\n"
        "            if st is not None and st != 'failed':\n"
        "                continue\n"
    )
    assert s.count(old_filter) == 1
    s = s.replace(old_filter, '', 1)

    old_keep = (
        "            keep = []\n"
        "            blocked = False\n"
        "            for d in dlist:\n"
        "                if d in seen_devs or d in claimed_devs:\n"
        "                    blocked = True\n"
        "                    break\n"
        "                keep.append(d)\n"
        "            if blocked or not keep:\n"
        "                continue\n"
        "            for d in keep:\n"
        "                seen_devs.add(d)\n"
    )
    assert s.count(old_keep) == 1
    new_keep = (
        "            keep = []\n"
        "            for d in dlist:\n"
        "                if d in _diff_dev381 and d not in seen_devs:\n"
        "                    keep.append(d)\n"
        "                    seen_devs.add(d)\n"
        "            if not keep:\n"
        "                continue\n"
        "            _diff_oid381.add(oid)\n"
    )
    s = s.replace(old_keep, new_keep, 1)

    old_pool = (
        "        _pool_rows = store.customers_by_status('pickup')\n"
        "        total_pool = sum(1 for _r in _pool_rows if str(_r.get('openid') or '') not in star_ex_ids and str(_r.get('openid') or '').split('.')[0] not in star_ex_pre and int(_r.get('star_pending') or 0) != 1)\n"
    )
    assert s.count(old_pool) == 1
    s = s.replace(old_pool, "        total_pool = len(picked)\n", 1)

    old_sr = "run_id = engine.start_recheck(limit=0, scope='pickup', exclude_openids=sorted(star_ex_ids))"
    assert s.count(old_sr) == 1
    s = s.replace(old_sr, "run_id = engine.start_recheck(limit=0, scope='pickup', exclude_openids=sorted(star_ex_ids), force_openids=sorted(_diff_oid381))", 1)
    return s


def main():
    data = open(SRC, 'rb').read()
    md5 = hashlib.md5(data).hexdigest()
    assert md5 == SRC_MD5, f'SRC md5 mismatch: {md5} != {SRC_MD5}'

    # ---------- 1. 基线等价证明（全部 4 个函数对照 380 实包） ----------
    co_st0, ctx_st = load_mod(data, MOD_STORE)
    live_init = p371.v12.find_code(co_st0, '_initialize')
    assert live_init is not None
    b_init = be.compile_for(live_init, build_init_380(live_init), '_initialize')
    assert be.sem_eq(b_init, live_init), '380 _initialize baseline mismatch'
    print('[GATE] 380 _initialize 基线还原等价')

    co_au0, ctx_au = load_mod(data, MOD_AUTO)
    live_handler = p371.v12.find_code(co_au0, '_handle_claim_auto_recheck')
    b_handler = be.compile_for(live_handler, p366.build_handler(), '_handle_claim_auto_recheck')
    assert be.sem_eq(b_handler, live_handler), '380 _handle_claim_auto_recheck != 366'
    print('[GATE] 380 handler == 366 基线')

    co_bs0, ctx_bs = load_mod(data, MOD_BASE)
    live_sr = p371.v12.find_code(co_bs0, 'start_recheck')
    b_sr = p366.compile_src(p366.build_start_recheck(), 'start_recheck')
    assert be.sem_eq(b_sr, live_sr), '380 start_recheck != 366'
    print('[GATE] 380 start_recheck == 366 基线')

    co_sm0, ctx_sm = load_mod(data, MOD_SUBMIT)
    live_fs = p371.v12.find_code(co_sm0, '_finish_submit')
    b_fs = be.compile_for(live_fs, build_finish_submit_380(), '_finish_submit')
    assert be.sem_eq(b_fs, live_fs), '380 _finish_submit baseline mismatch'
    print('[GATE] 380 _finish_submit 基线还原等价')

    # ---------- 2. 编译 381 改动并逐模块回读 ----------
    new_init = be.compile_for(live_init, build_init_381(live_init), '_initialize')
    assert 'claim_ledger' in str(new_init.co_consts)
    co_st1 = replace_code_checked(co_st0, '_initialize', new_init)
    assert_only_targets_changed(co_st0, co_st1, {'_initialize'})
    data = p339.rebuild(data, MOD_STORE, co_st1, *ctx_st)

    co_au1, ctx_au = load_mod(data, MOD_AUTO)
    new_handler = be.compile_for(live_handler, build_handler_381(), '_handle_claim_auto_recheck')
    assert '尾量补漏订单全集对账' in str(new_handler.co_consts)
    co_au2 = replace_code_checked(co_au1, '_handle_claim_auto_recheck', new_handler)
    assert_only_targets_changed(co_au1, co_au2, {'_handle_claim_auto_recheck'})
    data = p339.rebuild(data, MOD_AUTO, co_au2, *ctx_au)

    co_bs1, ctx_bs = load_mod(data, MOD_BASE)
    live_sr2 = p371.v12.find_code(co_bs1, 'start_recheck')
    new_sr = p366.compile_src(build_start_recheck_381(), 'start_recheck')
    assert 'force_openids' in new_sr.co_varnames
    co_bs2 = replace_code_checked(co_bs1, 'start_recheck', new_sr)
    assert_only_targets_changed(co_bs1, co_bs2, {'start_recheck'})
    data = p339.rebuild(data, MOD_BASE, co_bs2, *ctx_bs)

    co_sm1, ctx_sm = load_mod(data, MOD_SUBMIT)
    live_fs2 = p371.v12.find_code(co_sm1, '_finish_submit')
    new_fs = be.compile_for(live_fs2, build_finish_submit_381(), '_finish_submit')
    assert 'claim_ledger' in str(new_fs.co_consts)
    co_sm2 = replace_code_checked(co_sm1, '_finish_submit', new_fs)
    assert_only_targets_changed(co_sm1, co_sm2, {'_finish_submit'})
    data = p339.rebuild(data, MOD_SUBMIT, co_sm2, *ctx_sm)

    for mod, fn, exp in (
        (MOD_STORE, '_initialize', new_init),
        (MOD_AUTO, '_handle_claim_auto_recheck', new_handler),
        (MOD_BASE, 'start_recheck', new_sr),
        (MOD_SUBMIT, '_finish_submit', new_fs),
    ):
        rb = p371.v12.find_code(load_mod(data, mod)[0], fn)
        assert rb is not None and rb.co_code == exp.co_code, f'{mod}.{fn} not persisted'
    print('[BUILD] 381 四处改动写入并回读通过')

    # ---------- 3. 全套真实字节码门禁 ----------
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
    n_378 = 0
    for _fn in ('test_skip_openids_only_true_terminal', 'test_on_collect_refresh_meta_only',
                'test_seed_no_regression_enqueue', 'test_core_invariants',
                'test_set_customer_status_monotonic', 'test_apply_cloud_state_strict_compare'):
        getattr(t378, _fn)(tmp_out)
        n_378 += 1
    n_379 = t379.run_suite(tmp_out)
    import test_pyrt_366_rules as t366
    suite366 = __import__('unittest').defaultTestLoader.loadTestsFromModule(t366)
    r366 = __import__('unittest').TextTestRunner(verbosity=0).run(suite366)
    assert r366.wasSuccessful(), '366 gates failed'
    print(f'[GATE] 全部字节码门禁通过：366=OK, 370={n_g}, 371={n_371}, 373=OK, 374={n_374}, 375={n_375}, 376={n_376}, 378={n_378}/6, 379={n_379}')
    os.replace(tmp_out, OUT)
    print(f'[DONE] pyrt 381 written: {OUT} size={len(data)} md5={hashlib.md5(data).hexdigest()}')


if __name__ == '__main__':
    main()
