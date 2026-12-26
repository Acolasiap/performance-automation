# -*- coding: utf-8 -*-
"""1.1.375 否定陈述非引导三层同口径 + ledger_shots 多余上传去除 · 真实打包字节码测试。"""
import os
import sys
import types
import struct
import zlib
import marshal
import json
import dis

sys.path[:0] = ['D:/2026-12-04-23-31-49/tests', 'D:/2026-12-04-23-31-49', 'D:/upgrade_343']

import guide_rules_370 as rules
import test_pyrt_370_guide as g370

EXE_375 = r'D:/upgrade_343/out/zhima-pyrt-375.exe'

EXTRA_NEG = [
    '这边看是没有扫码付款呢', '我这边查到你是没订购套餐的', '系统显示您未充值呢',
    '您这边还没有下单付款呢', '后台看到您尚未订购呢', '您这还没有续费呢',
    '不需要订购套餐的哈', '无需购买套餐哦', '您这边无订购记录呢', '查了一下你是没有再订购的',
    '这边显示您没有订购也没有付款', '您是没有支付成功的哈',
]

POS_PROTECT = [
    '您这个套餐没有了，需要重新订购套餐才可以使用哈',
    '亲流量没有了哦，现在扫码订购套餐就行',
    '这边看到您是没有套餐流量了，点这个链接支付一下就能复机',
    '您套餐还没到期但是流量没了，需要重新订购设备套餐',
    '没有流量的哈亲，重新订购就可以了',
    '您这边查询到是没有剩余流量了，重新订购一下套餐吧',
    '这边看到是没有订购套餐呢，您点下方链接重新订购一下就可以',
]


def load_mod_co(exe, modname):
    raw = open(exe, 'rb').read()
    cp, ps, pl, to, tl, pyver, pylib, entries = g370.v5.parse_exe(raw)
    pe = next(e for e in entries if e['name'] == 'PYZ.pyz')
    pyz = raw[ps + pe['off']:ps + pe['off'] + pe['clen']]
    toc = dict(marshal.loads(pyz[struct.unpack('!i', pyz[8:12])[0]:]))
    t, mp, ml = toc[modname]
    b = zlib.decompress(pyz[mp:mp + ml])
    return marshal.loads(b[16 if b[:4] == bytes.fromhex('cb0d0d0a') else 0:])


def test_golden_only_append():
    snap_p = r'D:/upgrade_343/manual_audit/golden_20_snapshot.json'
    if os.path.isfile(snap_p):
        snap = json.load(open(snap_p, encoding='utf-8'))
        assert [list(x) for x in rules.GOLDEN_CASES[:20]] == [list(x) for x in snap], 'GOLDEN_CASES first 20 modified!'
    assert len(rules.GOLDEN_CASES) == 21, f'GOLDEN_CASES should be 21 (20+1 appended), got {len(rules.GOLDEN_CASES)}'
    assert rules.GOLDEN_CASES[-1][2] == '这边看到是没有订购套餐呢', 'appended golden text mismatch'
    print('[PASS] G1 GOLDEN_CASES 前20条逐字节未改、只追加第21条用户案例原文')


def test_three_layers_same口径(exe):
    co_j = load_mod_co(exe, 'api_server.jev')
    jev_mod, jg_fn, jev_state = g370.build_jev_module(co_j)
    co_v = load_mod_co(exe, 'api_server.claim.runner.verdict')
    run_verdict = g370.build_verdict_runner(co_v, jev_mod)
    rv_co = g370.find_direct_or_nested(co_v, '_record_verdict')
    nest = {k.co_name: k for k in rv_co.co_consts if isinstance(k, types.CodeType)}
    icg_co, iex_co = nest['_is_confirmed_guide'], nest['_is_explanatory']
    assert icg_co.co_freevars == () and iex_co.co_freevars == (), 'nested guide predicates must stay closure-free'
    icg_fn = types.FunctionType(icg_co, {'str': str, 'any': any, 'bool': bool})
    iex_fn = types.FunctionType(iex_co, {'str': str, 'any': any, 'bool': bool})

    all_negs = ['这边看到是没有订购套餐呢'] + EXTRA_NEG

    for idx, text in enumerate(all_negs):
        m = {'msg_id': f'neg_m{idx}', 'time': 1798237798681, 'content': text}
        assert icg_fn(m) is False and iex_fn(m) is True, f'deterministic predicate mismatch on neg {text!r}'
        # A) judge_guidance must filter before AI (0 HTTP call, guided=False even with 0.99 ready)
        m = {'msg_id': f'neg_m{idx}', 'time': 1798237798681, 'content': text}
        jev_state['post_calls'].clear()
        jev_state['ai_answers'] = {'m0': {'noul': 0.99}}
        r = jg_fn([m])
        assert r['available'] is True and r['guided'] is False, f'judge_guidance not blocked for {text!r}: {r}'
        assert len(jev_state['post_calls']) == 0, f'negative statement sent to cloud AI for {text!r}!'

        # B) _record_verdict single negative candidate (same_day=True most dangerous branch) -> invalid_no_guidance, no submit
        v = g370.make_verdict([m], first_charge='2', same_day=True, anchor=m['msg_id'])
        fs = g370.FakeSelf()
        run_verdict(fs, g370.FakeCustomer(), v)
        assert v['eligible'] is False and v['reason'] == 'invalid_no_guidance', f'_record_verdict failed single neg {text!r}: {v}'
        assert len(fs._store.register_calls) == 0 and len(fs.submit_q) == 0

        # C) mixed with non-guide 'ask device' message so all(_is_explanatory) is False -> neg must still not be in AI nor anchor
        ask_dev = {'msg_id': f'ask_{idx}', 'time': 1798237780000, 'content': '您好，麻烦您打字发一下设备号给我哦'}
        v2 = g370.make_verdict([ask_dev, m], first_charge='2', same_day=False, anchor=ask_dev['msg_id'])
        fs2 = g370.FakeSelf()
        jev_state['post_calls'].clear()
        # AI gives non-guide ask_dev 0.99 if asked; key assertion: neg never sent to AI & never chosen as anchor
        jev_state['ai_answers'] = {'m0': {'noul': 0.99}}
        run_verdict(fs2, g370.FakeCustomer(), v2)
        for call in jev_state['post_calls']:
            for q in call.get('questions', {}).values():
                qs = str(q)
                assert '没有订购' not in qs and '没订购' not in qs and '不需要订购' not in qs and '没有扫码付款' not in qs and '还没有下单付款' not in qs and '未充值' not in qs, (
                    f'negative text leaked into AI request in mixed scenario: {qs}'
                )
        # verify no evidence anchor ever equals the negative msg id even if submitted via AI hallucination on ask_dev
        assert v2.get('anchor_msg_id') != m['msg_id'], f'negative anchor selected in mixed case for {text!r}: {v2}'
        if len(fs2._store.register_calls) > 0:
            # if ask_dev got submitted via AI hallucination, anchor must be ask_dev not neg
            assert v2.get('anchor_msg_id') == ask_dev['msg_id']

    # genuine positive protection: must not be blocked by negation logic
    for idx, text in enumerate(POS_PROTECT):
        m = {'msg_id': f'pos_m{idx}', 'time': 1798237798681, 'content': text}
        # deterministic + judge_guidance must both keep genuine guidance (not killed by negation words)
        assert icg_fn(m) is True, f'_is_confirmed_guide killed genuine guide: {text!r}'
        jev_state['post_calls'].clear()
        jev_state['ai_answers'] = {'m0': {'noul': 0.99}}
        r = jg_fn([m])
        assert r['guided'] is True or (r.get('msg_id') is not None and r['probability'] >= 0.8), f'positive guide blocked by AI filter: {text!r} -> {r}'

    print(f'[PASS] G2 三层同口径：{len(all_negs)} 个否定案例 judge_guidance 0 AI 拦截 + _record_verdict 不提交（含 same_day 与混合 AI 0.99 陷阱）+ {len(POS_PROTECT)} 真引导保护不误杀')


def test_finish_submit_no_extra_upload(exe):
    co_sub = load_mod_co(exe, 'api_server.claim.runner.submit')
    cls = next(k for k in co_sub.co_consts if isinstance(k, types.CodeType) and k.co_name == 'SubmitMixin')
    fs_co = next(k for k in cls.co_consts if isinstance(k, types.CodeType) and k.co_name == '_finish_submit')
    assert 'upload_screenshot_async' not in fs_co.co_names, 'upload_screenshot_async still referenced in _finish_submit!'

    co_cb = load_mod_co(exe, 'api_server.claim.custom_bridge')
    up_fn = next((k for k in co_cb.co_consts if isinstance(k, types.CodeType) and k.co_name == 'upload_screenshot_async'), None)
    assert up_fn is not None, 'upload_screenshot_async def must remain for verify_final compat'

    # execute _finish_submit on mock store for REVIEW_REGISTERED and verify normal registration bookkeeping runs without upload
    calls = []
    store = types.SimpleNamespace(
        record_submit_result=lambda on, res, st: calls.append(('record', on, st)),
        set_commission_outcome=lambda on, oc, r: calls.append(('outcome', on, oc)),
        set_customer_status=lambda oid, aid, st: calls.append(('cust', st)),
        log_event=lambda *a, **k: calls.append(('log',)),
        run_items=lambda r: [],
    )
    g = {
        'str': str, 'int': int, 'dict': dict, 'isinstance': isinstance, 'next': next, 'time': __import__('time'),
        'constants': types.SimpleNamespace(
            REVIEW_REGISTERED='registered', REVIEW_DOUBLE_REGISTERED='double_registered',
            _REVIEW_LEAK_OUTCOMES={'registered': 'registered'}, _REVIEW_STAT_KEYS={'registered': 'registered'},
        ),
        'claim_store': types.SimpleNamespace(COMMISSION_REGISTERED='registered'),
    }
    # fill globals referenced in _finish_submit
    needed = set(i.argval for i in dis.get_instructions(fs_co) if i.opname == 'LOAD_GLOBAL')
    for n in needed:
        if n not in g:
            if n == 'custom_bridge':
                g[n] = types.SimpleNamespace(upload_screenshot_async=lambda *a: (_ for _ in ()).throw(AssertionError('must not upload to ledger_shots!')))
            else:
                # provide safe fallbacks for upload helper call inside _finish_submit (custom_bridge imported locally via IMPORT_NAME)
                pass
    fn = types.FunctionType(fs_co, g)
    fn.__defaults__ = (None, None, '')
    row = {'order_no': 'O_DONE1', 'openid': 'oid1', 'app_id': 'app1', 'device_no': '86001', 'basis': {'reason': 'eligible_guided'}}
    fn(types.SimpleNamespace(_store=store, run_id='r1', _bump=lambda k: calls.append(('bump', k)), _merge_item_detail=lambda *a, **k: None, _log=lambda *a: None), row, 'registered', 'registered', 'done')
    assert ('record', 'O_DONE1', 'registered') in calls, f'record_submit_result not called: {calls}'
    assert any(c[0] == 'cust' and c[1] == 'done' for c in calls), f'customer status not set to done: {calls}'
    print('[PASS] G3 _finish_submit 不再调用 ledger_shots 多余上传且登记落库/状态/结局闭环完整')


def run_suite(exe_path=None):
    exe = exe_path or EXE_375
    test_golden_only_append()
    test_three_layers_same口径(exe)
    test_finish_submit_no_extra_upload(exe)
    return 3


if __name__ == '__main__':
    print('suite groups:', run_suite())
