# -*- coding: utf-8 -*-
"""1.1.366 pyrt：尾量补漏严格排除星标 + 来源标 pickup + 首充有引导优先 + switch_failed 不落 invalid。

基线：D:/upgrade_343/out/zhima-pyrt-365.exe（md5 d42e06e792c4ce1c05965d8925687095）
输出：D:/upgrade_343/out/zhima-pyrt-366.exe
边界：
- 不改 performance_mode（single/double）与 operator 归属规则；
- 首充有确认引导消息 -> eligible_guided 且锚点=引导消息（同步修正 anchor_delta_ms）；
- 首充无确认引导 -> 原样保留 eligible_first_charge 兜底，绝不改判 invalid_no_guidance；
- 非首充与非 custom 引导分支原样不动。
"""
import os
import sys
import struct
import zlib
import marshal
import hashlib
import textwrap
import types

sys.path[:0] = ['D:/2026-12-04-23-31-49', 'D:/2026-12-04-23-31-49/tests', 'D:/upgrade_343']
from patch_io import env_path, write_output
import patch_custom_v5 as v5
import patch_deterministic_guide as v12
import patch_339_pickup as p339

SRC = env_path('PYRT_365_SRC', r'D:/upgrade_343/out/zhima-pyrt-365.exe')
OUT = env_path('PYRT_366_OUT', r'D:/upgrade_343/out/zhima-pyrt-366.exe')
SRC_MD5 = 'd42e06e792c4ce1c05965d8925687095'


def compile_src(src, name):
    ns = {'runner': type('R', (), {'RECHECK_SCOPE_NEW': 'new', 'ClaimRunError': Exception})(),
          'constants': type('C', (), {'RECHECK_SCOPE_NEW': 'new', 'MODE_RECHECK': 'recheck'})()}
    exec(compile('from __future__ import annotations\n' + textwrap.dedent(src).strip(), '<p366>', 'exec'), ns)
    return ns[name].__code__


def extract_mod_co(data, mod_name):
    cp, ps, pl, to, tl, pyver, pylib, entries = v5.parse_exe(data)
    pe = next(e for e in entries if e['name'] == 'PYZ.pyz')
    pyz = data[ps + pe['off']:ps + pe['off'] + pe['clen']]
    magic4 = pyz[4:8]
    tp = struct.unpack('!i', pyz[8:12])[0]
    toc = list(marshal.loads(pyz[tp:]))
    td = dict(toc)
    t, mp, ml = td[mod_name]
    raw = zlib.decompress(pyz[mp:mp + ml])
    hdr = raw[:16] if raw[:4] == bytes.fromhex('cb0d0d0a') else b''
    return marshal.loads(raw[len(hdr):]), (entries, ps, pyz, toc, pyver, pylib, magic4)


def rebuild_one(data, mod_name, new_co):
    co_mod, (entries, ps, pyz, toc, pyver, pylib, magic4) = extract_mod_co(data, mod_name)
    co2 = v12.replace_code(co_mod, new_co.co_name, new_co)
    return p339.rebuild(data, mod_name, co2, entries, ps, pyz, toc, pyver, pylib, magic4)


def build_record_verdict():
    rv_raw = open(r'D:/upgrade_343/record_verdict_365_baseline.py.txt', encoding='utf-8').read()
    s = textwrap.dedent(rv_raw).strip()

    old_c = "if verdict.get('guidance_required') and verdict.get('eligible'):"
    # 第一处是 custom 分支（_is_custom 开头），第二处才是普通 else 分支；直接精确带前导上下文替换
    old_blk = "    else:\n        if verdict.get('guidance_required') and verdict.get('eligible'):"
    assert s.count(old_blk) == 1, ('old_blk', s.count(old_blk))
    new_blk = (
        "    else:\n"
        "        if (verdict.get('guidance_required') or (not _is_custom and str(verdict.get('first_charge') or '') == '1')) and verdict.get('eligible'):"
    )
    s = s.replace(old_blk, new_blk, 1)

    old_hit = (
        "                    verdict['anchor_msg_id'] = str(_hit.get('msg_id') or verdict.get('anchor_msg_id') or '')\n"
        "                    verdict['guidance_required'] = False"
    )
    assert s.count(old_hit) == 1, ('old_hit', s.count(old_hit))
    new_hit = (
        "                    verdict['anchor_msg_id'] = str(_hit.get('msg_id') or verdict.get('anchor_msg_id') or '')\n"
        "                    _om = claim_verify.parse_order_time_ms(verdict.get('order_time'))\n"
        "                    _ht = _hit.get('time')\n"
        "                    if _om is not None and _ht:\n"
        "                        try:\n"
        "                            verdict['anchor_delta_ms'] = int(_om) - int(_ht)\n"
        "                        except Exception:\n"
        "                            pass\n"
        "                    verdict['guidance_required'] = False"
    )
    s = s.replace(old_hit, new_hit, 1)

    old_elif = "                elif _cands and all((_is_explanatory(m) for m in _cands)):"
    assert s.count(old_elif) == 1, ('old_elif', s.count(old_elif))
    new_elif = (
        "                elif not _is_custom and str(verdict.get('first_charge') or '') == '1':\n"
        "                    detail['guidance'] = {'available': True, 'guided': False, 'probability': 0.0, 'msg_id': '', 'error': 'first_charge_fallback_no_guide'}\n"
        + old_elif
    )
    s = s.replace(old_elif, new_elif, 1)
    return s


def build_on_goto():
    s = textwrap.dedent(open(r'D:/upgrade_343/on_goto_365_baseline.py.txt', encoding='utf-8').read()).strip()
    old = (
        "if not ok:\n"
        "                    self._bump('failed')\n"
        "                    _err_txt = str(error or '')\n"
        "                    _stale = ('客户已失效' in _err_txt) or ('无法加载' in _err_txt)\n"
        "                    _end_status = claim_store.CUSTOMER_INVALID if _stale else claim_store.CUSTOMER_FAILED\n"
        "                    self._settle(customer, _end_status, 'switch_failed', {'error': error})"
    )
    assert s.count(old) == 1, ('old on_goto', s.count(old))
    new = (
        "if not ok:\n"
        "                    self._bump('failed')\n"
        "                    # 1.1.366：客户已失效/无法加载多为 getFriendInfo 瞬时返回空，统一落 failed 下轮重试，不误判 invalid 终态\n"
        "                    self._settle(customer, claim_store.CUSTOMER_FAILED, 'switch_failed', {'error': error})"
    )
    s = s.replace(old, new, 1)
    # 去掉 _end_status 残留引用（已整段替换）
    assert '_stale' not in s
    return s


def build_start_recheck():
    s = open(r'D:/upgrade_343/start_recheck_365_baseline.py.txt', encoding='utf-8').read().strip()
    old_sig = "def start_recheck(self, limit=0, scope=constants.RECHECK_SCOPE_NEW):"
    assert s.count(old_sig) == 1
    s = s.replace(old_sig, "def start_recheck(self, limit=0, scope=constants.RECHECK_SCOPE_NEW, exclude_openids=None):", 1)

    old_rec = (
        "        records = self._store.customers_by_status(pool)\n"
        "        if not records:"
    )
    assert s.count(old_rec) == 1, ('old_rec', s.count(old_rec))
    new_rec = (
        "        records = self._store.customers_by_status(pool)\n"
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
        "        if not records:"
    )
    s = s.replace(old_rec, new_rec, 1)
    return s


def build_handler():
    s = open(r'D:/upgrade_343/recheck_handler_365_baseline.py.txt', encoding='utf-8').read().strip()

    # 0) fail-closed：pickup 必须显式携带 star_openids 列表（可为空列表，不允许缺字段绕过）
    old_cands_chk = "        if not isinstance(cands, list):\n            self._send_json({'ok': False, 'error': '尾量补漏缺少候选客户列表'}, 400)\n            return"
    assert s.count(old_cands_chk) == 1
    new_cands_chk = old_cands_chk + "\n        if 'star_openids' not in payload or not isinstance(payload.get('star_openids'), list):\n            self._send_json({'ok': False, 'error': '尾量补漏必须携带实时星标列表 star_openids（请先调 __AR_STAR_SET__）'}, 400)\n            return"
    s = s.replace(old_cands_chk, new_cands_chk, 1)

    # 1) 初始化 star_ex_ids 并读入 star_openids
    old_init = "        store = claim_store_instance()\n        known = {}"
    assert s.count(old_init) == 1
    new_init = (
        "        star_openids_in = payload.get('star_openids')\n"
        "        star_ex_ids = {str(x) for x in star_openids_in if x} if isinstance(star_openids_in, list) else set()\n"
        "        store = claim_store_instance()\n        known = {}"
    )
    s = s.replace(old_init, new_init, 1)

    # 2) 查 DB 时把 star_pending=1 也并入 star_ex_ids
    old_q = (
        '                for r in conn.execute("SELECT openid, app_id, status FROM auto_customers"):\n'
        "                    known[(str(r['openid']), str(r['app_id']))] = str(r['status'] or '')"
    )
    assert s.count(old_q) == 1, ('old_q', s.count(old_q))
    new_q = (
        '                for r in conn.execute("SELECT openid, app_id, status, star_pending FROM auto_customers"):\n'
        "                    known[(str(r['openid']), str(r['app_id']))] = str(r['status'] or '')\n"
        "                    if int(r['star_pending'] or 0) == 1:\n"
        "                        star_ex_ids.add(str(r['openid'] or ''))"
    )
    s = s.replace(old_q, new_q, 1)

    # 3) 候选过滤：精确 openid 与前缀双匹配星标排除
    old_loop = (
        "            if not oid:\n"
        "                continue\n"
        "            if oid in handled:\n"
        "                continue"
    )
    assert s.count(old_loop) == 1, ('old_loop', s.count(old_loop))
    new_loop = (
        "            if not oid:\n"
        "                continue\n"
        "            if oid in star_ex_ids or (oid.split('.')[0] in star_ex_pre):\n"
        "                continue\n"
        "            if oid in handled:\n"
        "                continue"
    )
    s = s.replace(old_loop, new_loop, 1)

    # 在 seen_devs 初始化处生成 star_ex_pre
    old_sd = "        seen_devs = set()\n        picked = []"
    assert s.count(old_sd) == 1, ('old_sd', s.count(old_sd))
    s = s.replace(old_sd, "        star_ex_pre = {x.split('.')[0] for x in star_ex_ids if '.' in x}\n        seen_devs = set()\n        picked = []", 1)

    # 4) upsert_customer 传 source='pickup'
    old_up = "store.upsert_customer(oid, aid, nick, keep, 'pickup', last_chat_ms=lc)"
    assert s.count(old_up) == 1, ('old_up', s.count(old_up))
    s = s.replace(old_up, "store.upsert_customer(oid, aid, nick, keep, 'pickup', last_chat_ms=lc, source='pickup')", 1)

    # 5) total_pool 按排除星标后计算，且 start_recheck 传 exclude_openids
    old_tp = "        total_pool = len(store.customers_by_status('pickup'))"
    assert s.count(old_tp) == 1
    new_tp = (
        "        _pool_rows = store.customers_by_status('pickup')\n"
        "        total_pool = sum(1 for _r in _pool_rows if str(_r.get('openid') or '') not in star_ex_ids and str(_r.get('openid') or '').split('.')[0] not in star_ex_pre and int(_r.get('star_pending') or 0) != 1)"
    )
    s = s.replace(old_tp, new_tp, 1)

    old_sr = "run_id = engine.start_recheck(limit=0, scope='pickup')"
    assert s.count(old_sr) == 1
    s = s.replace(old_sr, "run_id = engine.start_recheck(limit=0, scope='pickup', exclude_openids=sorted(star_ex_ids))", 1)
    return s


def build_all():
    return {
        'api_server.claim.claim_automation': ('_handle_claim_auto_recheck', compile_src(build_handler(), '_handle_claim_auto_recheck')),
        'api_server.claim.runner.base': ('start_recheck', compile_src(build_start_recheck(), 'start_recheck')),
        'api_server.claim.runner.collect': ('_on_goto', compile_src(build_on_goto(), '_on_goto')),
        'api_server.claim.runner.verdict': ('_record_verdict', compile_src(build_record_verdict(), '_record_verdict')),
    }


def main():
    raw = open(SRC, 'rb').read()
    md5 = hashlib.md5(raw).hexdigest()
    assert md5 == SRC_MD5, ('SRC md5 mismatch', md5)
    out = raw
    for mod, (name, new_co) in build_all().items():
        out = rebuild_one(out, mod, new_co)
        co_mod, _ = extract_mod_co(out, mod)
        assert v12.find_code(co_mod, name).co_code == new_co.co_code, 'post rebuild verify failed: ' + mod
        print('patched module ok:', mod, name)

    # 验证新函数属性
    co_v, _ = extract_mod_co(out, 'api_server.claim.runner.verdict')
    fv = v12.find_code(co_v, '_record_verdict')
    assert 'parse_order_time_ms' in fv.co_names
    co_b, _ = extract_mod_co(out, 'api_server.claim.runner.base')
    fb = v12.find_code(co_b, 'start_recheck')
    assert 'exclude_openids' in fb.co_varnames
    co_c, _ = extract_mod_co(out, 'api_server.claim.runner.collect')
    fc = v12.find_code(co_c, '_on_goto')
    assert 'CUSTOMER_INVALID' not in fc.co_names and 'CUSTOMER_FAILED' in fc.co_names
    co_h, _ = extract_mod_co(out, 'api_server.claim.claim_automation')
    fh = v12.find_code(co_h, '_handle_claim_auto_recheck')
    assert 'star_openids' in fh.co_consts and 'pickup' in fh.co_consts

    write_output(OUT, out)
    print('pyrt 366 md5', hashlib.md5(out).hexdigest(), 'size', len(out))




if __name__ == "__main__":
    main()
