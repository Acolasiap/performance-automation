# -*- coding: utf-8 -*-
"""1.1.378 pyrt：判定后新单回炉补全（skipped 纳入）+ 元数据刷新 + 优先查「判定后新活跃」+ 云 LWW 自愈。

根因（2026-12-27 用户 3 个标星客户 M82100577 / 9720454338 / M82121476 均当日下新单未提交）：
  1) `skipped`（already_registered / no_device_no 等）是终态，不在实时查单状态白名单里，判定后下新单永不回炉；
  2) `_on_collect` 对已存在客户直接 continue，且 `skip_openids` 把 skipped/renewing/waiting/invalid 整批跳过，
     页面星标行的最新昵称/设备号/最后聊天时间从未写回库；
  3) 实时查单固定 `last_live_check_at ASC LIMIT 8`，池子 3800+，刚判定过的客户排到 1500 名后；
  4) 回炉写 `last_processed_at=now+3600`（未来时间戳）推云后，客户 settle 写 now 被云端 LWW 判旧盖回 pending，
     导致刚提交完成的客户被云拉回重复处理；同时元数据刷新不改时间戳，云拉取等值覆盖又把昵称/设备号刷回旧值。

1.1.378 改动（5 个函数，签名不变，其余函数子树零改动）：
  A. claim_store.skip_openids：只跳过真终态 done/hit/manual；skipped/renewing/waiting/invalid 回传页面做元数据刷新；
     6h 冷却期满的 renewing/waiting/invalid 仍按最旧优先每轮最多回炉 30 个 pending（不变）。
  B. collect._on_collect：先解析昵称/设备号/最后聊天时间；已存在非 pending/failed 客户只做受保护元数据更新
     （昵称非空才写、设备号非空才写、last_chat_ms 只增不减、设备号从空变有时 last_live_check_at 归零），
     不改 status、不入队；pending/failed/新客户流程不变。
  C. verdict._seed_pending_stars：实时查单状态白名单加入 skipped，排除空设备号；优先 `last_chat_ms > last_processed_at*1000+5000`
     再按 last_live_check_at 公平轮转；每轮额度 8→10；修正多命中后内层 break 误跳后续客户多设备查询；
     两处回炉时间戳由 `now+3600` 改为 `max(now, 旧值+1)`（不再造未来时间戳）。
  D. claim_store.set_customer_status：processed 时 stamp 取 `max(now, 旧 last_processed_at+1)`，保证落终态压过回炉 pending，
     不再被云端 LWW 盖回。
  E. claim_store.apply_cloud_state：客户合并判定 `<` → `<=`（仅云端严格更新才覆盖），等值旧云快照不再冲掉本地元数据。
"""
import os
import sys
import types
import hashlib
import textwrap
import dis
import struct
import marshal
import zlib

assert sys.version_info[:2] == (3, 12), 'must use D:/py312/python.exe (3.12)'

sys.path[:0] = [
    r'D:/2026-12-04-23-31-49/tests',
    r'D:/upgrade_343/manual_audit',
    r'D:/2026-12-04-23-31-49',
    r'D:/upgrade_343',
]

import base_equiv as be
from patch_368_pyrt import load_mod, replace_code_checked, count_code, assert_only_targets_changed
import patch_339_pickup as p339
import patch_371_pyrt as p371
import patch_v16_invalid_cooldown as p16
import patch_v18_order_reconcile as v18
import patch_v21_live_fix as v21

SRC = os.environ.get('PYRT_378_SRC', r'D:/upgrade_343/out/zhima-pyrt-376.exe')
OUT = os.environ.get('PYRT_378_OUT', r'D:/upgrade_343/out/zhima-pyrt-378.exe')
SRC_MD5 = 'd22fa75e9953f23f587b78fd5b1a093c'

MOD_STORE = 'api_server.claim.claim_store'
MOD_COLLECT = 'api_server.claim.runner.collect'
MOD_VERDICT = 'api_server.claim.runner.verdict'


def rep_once(s, old, new, label=''):
    cnt = s.count(old)
    assert cnt == 1, f'rep_once count={cnt} (expected 1) for {label or old[:70]!r}'
    return s.replace(old, new, 1)


# ---------------- A. skip_openids ----------------
NEW_SKIP = """    def skip_openids(self) -> list[str]:
        \"\"\"本批收集只跳过真终态（done/hit/manual）；冷却/跳过态回传页面做元数据刷新。

        6 小时冷却期满的 renewing/waiting/invalid 仍按最旧优先每轮最多回炉 30 个 pending；
        skipped/renewing/waiting/invalid 不再整批跳过，由 collect 回传最新昵称/设备号/最后聊天时间
        （_on_collect 仅刷新元数据、不改状态），供实时查单优先发现判定后的新订单。
        \"\"\"
        now = _now_seconds()
        cool = 21600
        with self._lock:
            with self._connect() as connection:
                rows = connection.execute("SELECT DISTINCT openid FROM auto_customers WHERE status IN ('done','hit','manual')").fetchall()
                stale = connection.execute(
                    "SELECT openid, app_id, nickname, device_nos, first_seen_at, last_processed_at FROM auto_customers WHERE status IN ('renewing','waiting','invalid') AND last_processed_at <= ? ORDER BY last_processed_at ASC LIMIT 30",
                    (now - cool,),
                ).fetchall()
                for r in stale:
                    connection.execute("UPDATE auto_customers SET status='pending', last_processed_at=? WHERE openid=? AND app_id=?", (now, r['openid'], r['app_id']))
                    payload = {'openid': r['openid'], 'app_id': r['app_id'], 'nickname': r['nickname'],
                               'device_nos': json.loads(r['device_nos'] or '[]'), 'status': 'pending',
                               'first_seen_at': r['first_seen_at'] or 0, 'last_processed_at': now}
                    connection.execute('INSERT INTO auto_sync_outbox (kind, payload, created_at, attempts) VALUES (?,?,?,0)',
                                       ('customer', json.dumps(payload, ensure_ascii=False), now))
        skip = {str(row['openid']) for row in rows}
        return sorted(skip)
"""


# ---------------- B. _on_collect ----------------
def build_on_collect_378():
    s = p371.build_on_collect_371()
    a = "        if self._store.customer_status(openid, app_id) not in (None, claim_store.CUSTOMER_PENDING, claim_store.CUSTOMER_FAILED):\n            continue\n"
    b = "        _cd_map = getattr(self, '_switch_fail_cd', None)\n"
    c = "        import re as _dev_re\n"
    d = "        self._store.upsert_customer(openid, app_id, str(row.get('nickname') or ''), device_nos, claim_store.CUSTOMER_PENDING, last_chat_ms=last_chat_ms)\n"
    ia, ib, ic, id_ = s.find(a), s.find(b), s.find(c), s.find(d)
    assert 0 <= ia < ib < ic < id_, f'anchor order wrong: {ia},{ib},{ic},{id_}'
    parse_block = s[ic:id_]
    cd_block = s[ib:ic]
    new_status = (
        "        _status_c = self._store.customer_status(openid, app_id)\n"
        "        if _status_c is not None and _status_c not in (claim_store.CUSTOMER_PENDING, claim_store.CUSTOMER_FAILED):\n"
        "            try:\n"
        "                import json as _json_c\n"
        "                _meta_upd.append((openid, app_id, str(row.get('nickname') or ''), _json_c.dumps(device_nos, ensure_ascii=False), last_chat_ms))\n"
        "            except Exception:\n"
        "                pass\n"
        "            continue\n"
    )
    s = s[:ia] + parse_block + new_status + cd_block + s[id_:]
    old2 = "    new_count = 0\n    for row in rows:\n"
    new2 = "    new_count = 0\n    _meta_upd = []\n    for row in rows:\n"
    s = rep_once(s, old2, new2, 'on_collect_meta_init')
    old3 = "    self._store.update_run(str(self.run_id), stats=self._stats)\n"
    new3 = (
        "    if _meta_upd:\n"
        "        try:\n"
        "            with self._store._lock:\n"
        "                _conn_m = self._store._connect()\n"
        "                try:\n"
        "                    for _oid_m, _aid_m, _nick_m, _devs_m, _chat_m in _meta_upd:\n"
        "                        _conn_m.execute(\n"
        "                            \"UPDATE auto_customers SET nickname = CASE WHEN ? <> '' THEN ? ELSE nickname END, device_nos = CASE WHEN ? <> '[]' THEN ? ELSE device_nos END, last_live_check_at = CASE WHEN (device_nos IS NULL OR device_nos IN ('', '[]', 'null')) AND ? <> '[]' THEN 0 ELSE last_live_check_at END, last_chat_ms = CASE WHEN ? > COALESCE(last_chat_ms, 0) THEN ? ELSE last_chat_ms END WHERE openid = ? AND app_id = ?\",\n"
        "                            (_nick_m, _nick_m, _devs_m, _devs_m, _devs_m, _chat_m, _chat_m, _oid_m, _aid_m),\n"
        "                        )\n"
        "                    _conn_m.commit()\n"
        "                finally:\n"
        "                    _conn_m.close()\n"
        "        except Exception:\n"
        "            pass\n"
        "    self._store.update_run(str(self.run_id), stats=self._stats)\n"
    )
    s = rep_once(s, old3, new3, 'on_collect_meta_update')
    return s


# ---------------- C. _seed_pending_stars LIVE_BLOCK v22 ----------------
V22_LIVE_BLOCK = """        # === 实时查本月冷却/跳过客户（v22）：判定后新单即回炉；优先查判定后又有新消息的客户 ===
        try:
            import importlib as _il
            _cs = _il.import_module('api_server.claim.claim_screen')
            import datetime as _dt2
            import time as _t2
            now2 = int(_t2.time())
            m0 = int(_dt2.datetime.now().replace(day=1, hour=0, minute=0, second=0, microsecond=0).timestamp() * 1000)
            with self._store._lock:
                conn = self._store._connect()
                try:
                    claimed2 = {str(r['order_no']) for r in conn.execute('SELECT order_no FROM auto_claims')}
                    rows2 = conn.execute(
                        "SELECT openid, app_id, nickname, device_nos, first_seen_at, last_processed_at, last_chat_ms FROM auto_customers WHERE status IN ('renewing','waiting','invalid','skipped') AND last_chat_ms >= ? AND last_live_check_at <= ? AND device_nos IS NOT NULL AND device_nos NOT IN ('', '[]', 'null') ORDER BY (CASE WHEN last_chat_ms > last_processed_at * 1000 + 5000 THEN 0 ELSE 1 END) ASC, (CASE WHEN last_chat_ms > last_processed_at * 1000 + 5000 THEN -last_chat_ms ELSE last_live_check_at END) ASC, last_chat_ms DESC LIMIT 10",
                        (m0, now2 - 1800),
                    ).fetchall()
                finally:
                    conn.close()
            live_hit = []
            checked2 = []
            for r in rows2:
                try:
                    devs2 = _json.loads(r['device_nos'] or '[]')
                except Exception:
                    devs2 = []
                last2 = int(r['last_processed_at'] or 0)
                _hit_r = False
                for d2 in devs2:
                    try:
                        orders2 = _cs.fetch_orders(str(d2))
                    except Exception:
                        continue
                    for o2 in orders2 or []:
                        on2 = str(o2.get('orderNo') or '')
                        paid2 = str(o2.get('paidAt') or '')
                        if not on2 or on2 in claimed2 or o2.get('orderStatus') != '已支付':
                            continue
                        try:
                            ts2 = _dt2.datetime.strptime(paid2[:19], '%Y-%m-%d %H:%M:%S').timestamp()
                        except Exception:
                            continue
                        if ts2 > last2 + 5:
                            live_hit.append((r, now2))
                            _hit_r = True
                            break
                    if _hit_r:
                        break
                checked2.append(r)
                if len(live_hit) >= 10:
                    break
            if checked2:
                with self._store._lock:
                    conn = self._store._connect()
                    try:
                        for r in checked2:
                            conn.execute("UPDATE auto_customers SET last_live_check_at=? WHERE openid=? AND app_id=?", (now2, r['openid'], r['app_id']))
                        conn.commit()
                    finally:
                        conn.close()
            if live_hit:
                with self._store._lock:
                    conn = self._store._connect()
                    try:
                        for r, stamp in live_hit:
                            _nlp = max(stamp, int(r['last_processed_at'] or 0) + 1)
                            conn.execute("UPDATE auto_customers SET status='pending', last_processed_at=? WHERE openid=? AND app_id=?", (_nlp, r['openid'], r['app_id']))
                            payload = {'openid': r['openid'], 'app_id': r['app_id'], 'nickname': r['nickname'],
                                       'device_nos': _json.loads(r['device_nos'] or '[]'), 'status': 'pending',
                                       'first_seen_at': r['first_seen_at'] or 0, 'last_processed_at': _nlp}
                            conn.execute('INSERT INTO auto_sync_outbox (kind, payload, created_at, attempts) VALUES (?,?,?,0)',
                                         ('customer', _json.dumps(payload, ensure_ascii=False), stamp))
                        conn.commit()
                    finally:
                        conn.close()
                self._store.log_event('reconcile_live', f'实时查单回炉 {len(live_hit)} 个本月冷却/跳过客户', run_id=self.run_id)
        except Exception as _e:
            try:
                self._store.log_event('reconcile_live_err', str(_e)[:200], run_id=self.run_id)
            except Exception:
                pass
"""


def build_seed_378():
    s = v18.NEW_SEED.rstrip()
    old = "                for ts, r, on in picked[:30]:\n                    stamp = now + 3600\n"
    new = "                for ts, r, on in picked[:30]:\n                    stamp = max(now, int(r['last_processed_at'] or 0) + 1)\n"
    s = rep_once(s, old, new, 'v18_stamp_no_future')
    return s + '\n' + V22_LIVE_BLOCK


# ---------------- D. set_customer_status ----------------
SET_CS_BASE = """    def set_customer_status(self, openid: str, app_id: str, status: str, processed: bool = True, queue_sync: bool = True) -> None:
        stamp = _now_seconds() if processed else None
        with self._lock:
            with self._connect() as connection:
                connection.execute('UPDATE auto_customers SET status = ?, last_processed_at = ? WHERE openid = ? AND app_id = ?', (status, stamp, openid, app_id))
                row = connection.execute('SELECT * FROM auto_customers WHERE openid = ? AND app_id = ?', (openid, app_id)).fetchone()
        if queue_sync and row is not None:
            self.queue_sync('customer', {
                'openid': openid,
                'app_id': app_id,
                'nickname': str(row['nickname'] or ''),
                'device_nos': json.loads(row['device_nos'] or '[]'),
                'status': status,
                'first_seen_at': int(row['first_seen_at'] or 0),
                'last_processed_at': stamp,
            })
"""

SET_CS_NEW = """    def set_customer_status(self, openid: str, app_id: str, status: str, processed: bool = True, queue_sync: bool = True) -> None:
        stamp = _now_seconds() if processed else None
        with self._lock:
            with self._connect() as connection:
                if processed:
                    _old = connection.execute('SELECT last_processed_at FROM auto_customers WHERE openid = ? AND app_id = ?', (openid, app_id)).fetchone()
                    _old_lp = int((_old['last_processed_at'] if _old is not None else 0) or 0)
                    if _old_lp >= stamp:
                        stamp = _old_lp + 1
                connection.execute('UPDATE auto_customers SET status = ?, last_processed_at = ? WHERE openid = ? AND app_id = ?', (status, stamp, openid, app_id))
                row = connection.execute('SELECT * FROM auto_customers WHERE openid = ? AND app_id = ?', (openid, app_id)).fetchone()
        if queue_sync and row is not None:
            self.queue_sync('customer', {
                'openid': openid,
                'app_id': app_id,
                'nickname': str(row['nickname'] or ''),
                'device_nos': json.loads(row['device_nos'] or '[]'),
                'status': status,
                'first_seen_at': int(row['first_seen_at'] or 0),
                'last_processed_at': stamp,
            })
"""


# ---------------- E. apply_cloud_state compare op ( < -> <= ) ----------------
def make_apply_cloud_378(live):
    instrs = list(dis.get_instructions(live))
    hits = []
    for idx, ins in enumerate(instrs):
        if ins.opname == 'COMPARE_OP' and ins.argval == '<':
            window = instrs[max(0, idx - 25):idx]
            if any(w.opname == 'LOAD_CONST' and w.argval == 'last_processed_at' for w in window):
                hits.append(ins)
    assert len(hits) == 1, f'customer LWW COMPARE_OP (<) hits={len(hits)} expected 1'
    off = hits[0].offset
    raw = bytearray(live.co_code)
    assert raw[off] == dis.opmap['COMPARE_OP'] and raw[off + 1] == 2, (raw[off], raw[off + 1])
    raw[off + 1] = 26  # 3.12 COMPARE_OP oparg for '<='
    new_co = live.replace(co_code=bytes(raw))
    chk = [i for i in dis.get_instructions(new_co) if i.offset == off]
    assert len(chk) == 1 and chk[0].argval == '<=' and chk[0].opname == 'COMPARE_OP', 'compare op patch verification failed'
    # 设备缓存 checked_at 的 < 比较保持不变
    assert len([i for i in dis.get_instructions(new_co) if i.opname == 'COMPARE_OP' and i.argval == '<']) == 1
    assert new_co.co_names == live.co_names and new_co.co_varnames == live.co_varnames and new_co.co_consts == live.co_consts
    return new_co


PLAN = {
    MOD_STORE: [
        ('skip_openids', 'skip_openids', 'ClaimAutomationStore', 'skip'),
        ('set_customer_status', 'set_customer_status', 'ClaimAutomationStore', 'set_cs'),
        ('apply_cloud_state', 'apply_cloud_state', 'ClaimAutomationStore', 'apply_cloud'),
    ],
    MOD_COLLECT: [
        ('_on_collect', '_on_collect', 'CollectMixin', 'on_collect'),
    ],
    MOD_VERDICT: [
        ('_seed_pending_stars', '_seed_pending_stars', 'VerdictMixin', 'seed'),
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


def baseline_src(key):
    if key == 'skip':
        return p16.NEW_SKIP
    if key == 'on_collect':
        return p371.build_on_collect_371()
    if key == 'seed':
        return v18.NEW_SEED.rstrip() + '\n' + v21.LIVE_BLOCK
    if key == 'set_cs':
        return SET_CS_BASE
    return None


def build_new_co(key, live):
    if key == 'apply_cloud':
        return make_apply_cloud_378(live)
    if key == 'skip':
        src = NEW_SKIP
    elif key == 'on_collect':
        src = build_on_collect_378()
    elif key == 'seed':
        src = build_seed_378()
    elif key == 'set_cs':
        src = SET_CS_NEW
    else:
        raise KeyError(key)
    return be.compile_for(live, src, live.co_name)


def main():
    data = open(SRC, 'rb').read()
    assert hashlib.md5(data).hexdigest() == SRC_MD5, 'SRC md5 mismatch'

    # 1) 基线等价证明（sem_eq + 名称/局部变量一致）
    for mod, items in PLAN.items():
        co_m0, _ = load_mod(data, mod)
        for key, fn_name, cls_name, kind in items:
            live = find_cls_or_mod_fn(co_m0, fn_name, cls_name)
            if kind == 'apply_cloud':
                make_apply_cloud_378(live)
                continue
            bsrc = baseline_src(kind)
            co_b = be.compile_for(live, bsrc, fn_name)
            assert be.sem_eq(co_b, live), f'baseline sem_eq mismatch: {mod}::{fn_name}'
    print('[GATE] 5 个目标函数基线源码与 376 线上 sem_eq 通过（apply_cloud_state 比较位点唯一确认）')

    # 2) 非目标对照
    co_v0, _ = load_mod(data, 'api_server.claim.runner.verdict')
    rv_376 = find_cls_or_mod_fn(co_v0, '_record_verdict', 'VerdictMixin')
    co_c0, _ = load_mod(data, 'api_server.claim.runner.collect')
    og_376 = find_cls_or_mod_fn(co_c0, '_on_goto', 'CollectMixin')

    # 3) 逐模块替换 + rebuild（每次 rebuild 前重新 load_mod 取 ctx）
    expected = {}
    for mod, items in PLAN.items():
        co_mod, ctx = load_mod(data, mod)
        orig_co_mod = co_mod
        targets = set()
        new_map = {}
        for key, fn_name, cls_name, kind in items:
            assert count_code(co_mod, fn_name) == 1, f'{mod}::{fn_name} count={count_code(co_mod, fn_name)} != 1'
            live = find_cls_or_mod_fn(orig_co_mod, fn_name, cls_name)
            co_new = build_new_co(kind, live)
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
            rb = find_cls_or_mod_fn(co_back, fn_name, next(c for k, fn, c, _ in items if fn == fn_name))
            assert rb.co_code == co_new.co_code, f'readback co_code mismatch {mod}::{fn_name}'
        print(f'[BUILD] {mod} 写入 {len(new_map)} 函数并回读通过，非目标子树零改动')

    # 4) 跨模块总回读 + 关键非目标未动断言
    for (mod, fn_name), co_new in expected.items():
        co_m, _ = load_mod(data, mod)
        rb = find_cls_or_mod_fn(co_m, fn_name, next(c for k, fn, c, _ in PLAN[mod] if fn == fn_name))
        assert rb.co_code == co_new.co_code and rb.co_names == co_new.co_names
    assert find_cls_or_mod_fn(load_mod(data, 'api_server.claim.runner.verdict')[0], '_record_verdict', 'VerdictMixin').co_code == rv_376.co_code
    assert find_cls_or_mod_fn(load_mod(data, 'api_server.claim.runner.collect')[0], '_on_goto', 'CollectMixin').co_code == og_376.co_code
    co_st = load_mod(data, MOD_STORE)[0]
    assert "'done','hit','manual'" in str(find_cls_or_mod_fn(co_st, 'skip_openids', 'ClaimAutomationStore').co_consts)
    assert 'SELECT last_processed_at FROM auto_customers' in str(find_cls_or_mod_fn(co_st, 'set_customer_status', 'ClaimAutomationStore').co_consts)
    _ac = find_cls_or_mod_fn(co_st, 'apply_cloud_state', 'ClaimAutomationStore')
    assert len([i for i in dis.get_instructions(_ac) if i.opname == 'COMPARE_OP' and i.argval == '<=']) == 1
    assert len([i for i in dis.get_instructions(_ac) if i.opname == 'COMPARE_OP' and i.argval == '<']) == 1
    assert 'last_live_check_at' in str(find_cls_or_mod_fn(load_mod(data, MOD_COLLECT)[0], '_on_collect', 'CollectMixin').co_consts)
    f_seed = find_cls_or_mod_fn(load_mod(data, MOD_VERDICT)[0], '_seed_pending_stars', 'VerdictMixin')
    assert "'skipped'" in str(f_seed.co_consts) and 'last_live_check_at' in str(f_seed.co_consts)
    print('[GATE] 最终 pyrt 5/5 目标回读一致；_record_verdict / _on_goto 未改；新 SQL/状态断言通过')

    sys.path.insert(0, r'D:/2026-12-04-23-31-49/tests')
    import test_pyrt_370_guide as g370
    import test_pyrt_371_goto as g371
    import test_pyrt_373_leak as l373
    import test_pyrt_374_no_manual as t374
    import test_pyrt_375_negation as t375
    import test_pyrt_376_tiered_leak as t376
    import test_pyrt_378_new_order_reconcile as t378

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
    print(f'[GATE] 全部字节码门禁通过：370={n_g}, 371={n_371}, 373=OK, 374={n_374}, 375={n_375}, 376={n_376}, 378={n_378}')
    os.replace(tmp_out, OUT)
    print(f'[DONE] pyrt 378 written: {OUT} size={len(data)} md5={hashlib.md5(data).hexdigest()}')


if __name__ == '__main__':
    main()
