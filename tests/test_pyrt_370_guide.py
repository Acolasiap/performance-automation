# -*- coding: utf-8 -*-
"""1.1.370 引导防误提交端到端字节码测试 + 金标回归门禁（可直接挂入 verify_final.py）。

用法：
  D:/py312/python.exe tests/test_pyrt_370_guide.py [pyrt_exe_path]
默认测当前线上热更 pyrt（若存在），否则测 D:/upgrade_343/out/zhima-pyrt-370.exe。

覆盖：
1) 20 条金标正反例：_is_confirmed_guide / _is_explanatory / judge_guidance 三处真实字节码一致；
2) judge_guidance 在「模拟云端 AI 给非引导教程打 0.99 高分」时，候选在进 AI 前已被剔除（HTTP 请求根本不发出）；
3) 完整 _record_verdict 端到端：验证教程类（含同日例外 first_charge=2、含引号套餐订购页面、含修改密码教程）绝不调用
   register_claim / _enqueue_submit，落 invalid_no_guidance；正常引导与 AI 口语化引导正常登记提交；首充有引导/无引导口径与 366 一致。
"""
import os
import sys
import types
import struct
import zlib
import marshal
import dis

_here = os.path.dirname(os.path.abspath(__file__))
_root = os.path.dirname(_here)
# 本项目优先：规则源 tests/guide_rules_370.py 为唯一权威，D:/upgrade_343 仅作历史构建脚本兜底，禁止遮蔽。
_extra_paths = [
    _here, _root, os.path.join(_root, 'src', 'patches'),
    'D:/upgrade_343',
]
sys.path[:0] = [p for p in _extra_paths if os.path.isdir(p)]
import patch_custom_v5 as v5
import guide_rules_370 as rules

LIVE_PYRT = r'C:/Users/Administrator/AppData/Roaming/zhima-desktop/zhima-hotpatch/pyrt/zhima-pyrt.exe'
DEFAULT_EXE = LIVE_PYRT if os.path.exists(LIVE_PYRT) else r'D:/upgrade_343/out/zhima-pyrt-370.exe'


def load_pyz_modules(exe_path):
    raw = open(exe_path, 'rb').read()
    cp, ps, pl, to, tl, pyver, pylib, entries = v5.parse_exe(raw)
    pe = next(e for e in entries if e['name'] == 'PYZ.pyz')
    pyz = raw[ps + pe['off']:ps + pe['off'] + pe['clen']]
    assert pyz[4:8] == bytes.fromhex('cb0d0d0a')
    toc = dict(marshal.loads(pyz[struct.unpack('!i', pyz[8:12])[0]:]))

    def load(mod):
        t, mp, ml = toc[mod]
        b = zlib.decompress(pyz[mp:mp + ml])
        hdr = b[:16] if b[:4] == bytes.fromhex('cb0d0d0a') else b''
        return marshal.loads(b[len(hdr):])

    return load('api_server.claim.runner.verdict'), load('api_server.jev')


def find_direct_or_nested(co, name):
    for c in co.co_consts:
        if isinstance(c, types.CodeType):
            if c.co_name == name:
                return c
            r = find_direct_or_nested(c, name)
            if r:
                return r
    return None


class NS:
    def __init__(self, mapping=None, **kw):
        self._m = dict(mapping or {})
        self._m.update(kw)

    def __getattr__(self, k):
        m = object.__getattribute__(self, '_m')
        if k in m:
            return m[k]
        if k.startswith('REASON_'):
            return k[len('REASON_'):].lower()
        return k.lower()


CV_MAP = {
    'REASON_ELIGIBLE_GUIDED': 'eligible_guided',
    'REASON_INVALID_NO_GUIDANCE': 'invalid_no_guidance',
    'REASON_GUIDANCE_UNAVAILABLE': 'guidance_unavailable',
    'REASON_NO_STAFF_MESSAGE': 'no_staff_message',
    'REASON_NO_ORDER_WAITING': 'no_order_waiting',
    'REASON_INVALID_NO_ORDER_TIMEOUT': 'invalid_no_order_timeout',
    'REASON_INVALID_AFTER_ORDER': 'invalid_after_order',
    'REASON_ALREADY_REGISTERED': 'already_registered',
    'REASON_ELIGIBLE_FIRST_CHARGE': 'eligible_first_charge',
    'build_evidence': lambda v: 'basis_stub',
    'parse_order_time_ms': lambda s: int(__import__('datetime').datetime.strptime(str(s)[:19], '%Y-%m-%d %H:%M:%S').timestamp() * 1000) if s else None,
}

STORE_MAP = {
    'CUSTOMER_HIT': 'hit', 'CUSTOMER_MANUAL': 'manual', 'CUSTOMER_WAITING': 'waiting',
    'CUSTOMER_INVALID': 'invalid', 'CUSTOMER_DONE': 'done', 'CUSTOMER_SKIPPED': 'skipped',
}


class FakeStore:
    def __init__(self):
        self.register_calls = []

    def register_claim(self, payload):
        self.register_calls.append(payload)
        return True


class FakeCustomer:
    def __init__(self):
        self.openid = 'test_openid.476803'
        self.app_id = '506998'
        self.screen = None


class FakeSelf:
    _source = 'commission'

    def __init__(self):
        self._store = FakeStore()
        self.bumps = []
        self.settled = []
        self.evidence_q = []
        self.submit_q = []
        self.star_q = []
        self.logs = []

    def _bump(self, k):
        self.bumps.append(k)

    def _settle(self, customer, status, reason, detail):
        self.settled.append((status, reason))
        return None

    def _queue_star(self, customer):
        self.star_q.append(customer.openid)

    def _note_leak_outcome(self, *a, **kw):
        pass

    def _enqueue_evidence(self, order_no):
        self.evidence_q.append(order_no)

    def _enqueue_submit(self, order_no):
        self.submit_q.append(order_no)


def build_verdict_runner(co_v, jev_module_obj):
    rv = find_direct_or_nested(co_v, '_record_verdict')
    assert rv is not None
    # 校验所有 LOAD_GLOBAL 都有提供
    needed = set(i.argval for i in dis.get_instructions(rv) if i.opname == 'LOAD_GLOBAL')
    g = {
        'str': str, 'dict': dict, 'list': list, 'getattr': getattr, 'int': int,
        'all': all, 'next': next, 'Exception': Exception, 'max': max, 'float': float,
        'claim_verify': NS(CV_MAP),
        'claim_store': NS(STORE_MAP),
        'constants': NS({'REVIEW_DOUBLE_REGISTERED': 'double_registered', 'PERFORMANCE_MODE_DOUBLE': 'double', 'COMMISSION_DOUBLE': 'double'}),
        'jev': jev_module_obj,
        'claim_cloud': NS({'machine_id': lambda: 'm1'}),
        'claim_ingest': NS({'prewarm': lambda *a, **k: None}),
        'claim_leak': NS({'outcome_for_settlement': lambda *a, **k: ''}),
        '_registration_fields': lambda *a, **k: {},
        '_double_registrant_is_self': lambda *a, **k: False,
        '_registrant_is_self': lambda *a, **k: False,
    }
    missing = needed - set(g.keys())
    assert not missing, f'missing globals for _record_verdict: {missing}'
    return types.FunctionType(rv, g)


def build_jev_module(co_j):
    jg_code = find_direct_or_nested(co_j, 'judge_guidance')
    assert jg_code is not None
    state = {'post_calls': [], 'ai_answers': {}, 'enabled': True}

    def fake_post(payload):
        # 从 payload 提取问题 id 顺序（真实 build_guidance_request 格式 m0,m1...，这里用测试桩透传）
        state['post_calls'].append(payload)
        if isinstance(state['ai_answers'], Exception):
            raise state['ai_answers']
        return {'answers': state['ai_answers']}

    def fake_build(cands):
        # 与真实 build_guidance_request 一致按 candidates 顺序编号 m0..mn
        return {'questions': {f'm{i}': {'content': str(c.get('content') or '')} for i, c in enumerate(cands)}}

    ns = {
        'is_enabled': lambda: state['enabled'],
        'build_guidance_request': fake_build,
        '_post_systemone': fake_post,
        'GUIDANCE_MAX_CANDIDATES': 30,
        'GUIDANCE_THRESHOLD': 0.8,
        'isinstance': isinstance, 'dict': dict, 'enumerate': enumerate, 'int': int, 'float': float,
        'max': max, 'type': type, 'list': list, 'Exception': Exception, 'str': str,
    }
    fn = types.FunctionType(jg_code, ns)
    fn.__defaults__ = (None,)
    mod = NS({'judge_guidance': fn})
    return mod, fn, state


def make_verdict(cands, first_charge='2', same_day=True, anchor=None, order_ms=1798237939000):
    anchor = anchor or (cands[0]['msg_id'] if cands else '')
    return {
        'eligible': True,
        'reason': 'eligible_first_charge' if first_charge == '1' else ('eligible_same_day' if same_day else 'eligible'),
        'order_no': '2026122606321941557',
        'device_no': '9570438117',
        'order_time': '2026-12-26 06:32:19.0',
        'anchor_msg_id': anchor,
        'anchor_delta_ms': 140319,
        'same_day_exception': same_day,
        'guidance_required': first_charge != '1',
        'guide_candidates': cands,
        'first_charge': first_charge,
    }


def run_suite(exe_path):
    co_v, co_j = load_pyz_modules(exe_path)
    jev_mod, jg_fn, jev_state = build_jev_module(co_j)
    run_verdict = build_verdict_runner(co_v, jev_mod)

    # --- 1. judge_guidance 金标级行为：AI 想给教程打高分也收不到教程候选 ---
    anchor_text = next(c[2] for c in rules.GOLDEN_CASES if c[0] == 'neg_9570438117_anchor')
    tut_msg = {'msg_id': 'tut1', 'time': 1798237798681, 'content': anchor_text}
    jev_state['post_calls'].clear()
    jev_state['ai_answers'] = {'m0': {'noul': 0.99}}
    r = jg_fn([tut_msg])
    assert r['available'] is True and r['guided'] is False, f'judge_guidance tutorial not blocked: {r}'
    assert len(jev_state['post_calls']) == 0, 'tutorial candidate was SENT to cloud AI!'

    # 混合候选：教程+无交易词问句被剔除，只有真候选进 payload，AI 幻觉返回 m1 不会被采用
    mixed = [
        tut_msg,
        {'msg_id': 'ask1', 'time': 1798237800000, 'content': '您好，麻烦您打字发一下设备号给我哦'},
        {'msg_id': 'real1', 'time': 1798237810000, 'content': '亲您点这个链接支付一下哈'},
    ]
    jev_state['post_calls'].clear()
    jev_state['ai_answers'] = {'m0': {'noul': 0.99}, 'm1': {'noul': 0.99}}  # 假设 AI 幻觉乱打分
    r = jg_fn(mixed)
    sent_qs = jev_state['post_calls'][0]['questions']
    assert list(sent_qs.keys()) == ['m0'], f'expected only 1 filtered candidate sent to AI, got {list(sent_qs.keys())}'
    assert '支付一下' in str(sent_qs['m0']), 'real candidate not kept at index 0'
    # real1 被打了 m0=0.99 高分 → 正常作为 AI 选出的引导（验证 AI 正常通路没被废掉）
    assert r['guided'] is True and r['msg_id'] == 'real1', f'legit AI paraphrase guide broken: {r}'

    # --- 2. 全金标案例走完整 _record_verdict（非首充 first_charge=2, same_day=True 最危险分支） ---
    for cid, desc, text in rules.GOLDEN_CASES:
        m = {'msg_id': 'm_' + cid, 'time': 1798237798681, 'content': text}
        v = make_verdict([m], first_charge='2', same_day=True, anchor=m['msg_id'])
        fs = FakeSelf()
        run_verdict(fs, FakeCustomer(), v)
        if cid.startswith('neg_'):
            assert len(fs._store.register_calls) == 0 and len(fs.submit_q) == 0, \
                f'{cid} ({desc}) MUST NOT submit! register={len(fs._store.register_calls)} submit_q={fs.submit_q} v={v}'
            assert v.get('eligible') is False and v.get('reason') == 'invalid_no_guidance', \
                f'{cid} expected invalid_no_guidance, got eligible={v.get("eligible")} reason={v.get("reason")} detail_guidance={fs and v}'
        else:
            assert len(fs._store.register_calls) == 1 and len(fs.submit_q) == 1, \
                f'{cid} ({desc}) POS guide failed to submit! v={v}'
            assert v.get('reason') == 'eligible_guided' and v.get('anchor_msg_id') == m['msg_id'], f'{cid} anchor/reason wrong: {v}'

    # --- 3. 9570438117 原样场景（即便窗口内还混入一条「麻烦发设备号」使 all(_is_explanatory) 为 False） ---
    ask_dev = {'msg_id': 'askdev', 'time': 1798237780000, 'content': '您好亲亲，麻烦您打字发一下设备号给我哦'}
    v = make_verdict([ask_dev, tut_msg], first_charge='2', same_day=True, anchor='askdev')
    fs = FakeSelf()
    jev_state['post_calls'].clear()
    jev_state['ai_answers'] = {'m0': {'noul': 0.99}}  # 就算 AI 给残留候选打高分，也不该是教程
    run_verdict(fs, FakeCustomer(), v)
    assert len(fs._store.register_calls) == 0 and len(fs.submit_q) == 0, f'mixed tutorial scenario submitted! {v}'
    for call in jev_state['post_calls']:
        for q in call['questions'].values():
            assert '上网手机号验证' not in str(q), 'tutorial leaked into AI request in mixed scenario!'

    # --- 4. 首充口径保持不变（366 规则） ---
    # 4a 首充 + 有确认引导 → eligible_guided，锚点替换为引导并修正 delta
    guide_m = {'msg_id': 'guide_fc', 'time': 1798237939000 - 50000, 'content': '这边查询到您的设备套餐到期了，亲亲重新订购套餐就可以使用了哈'}
    dev_m = {'msg_id': 'dev_fc', 'time': 1798237939000 - 5000, 'content': '麻烦发一下设备号'}
    v = make_verdict([dev_m, guide_m], first_charge='1', same_day=False, anchor='dev_fc', order_ms=1798237939000)
    fs = FakeSelf()
    run_verdict(fs, FakeCustomer(), v)
    assert v['reason'] == 'eligible_guided' and v['anchor_msg_id'] == 'guide_fc', f'first charge guide priority broken: {v}'
    assert v['anchor_delta_ms'] == 50000, f'anchor_delta_ms not synced: {v.get("anchor_delta_ms")}'
    assert len(fs.submit_q) == 1

    # 4b 首充 + 无引导（窗口内只有验证教程） → 按用户拍板保留 eligible_first_charge 兜底提交
    v = make_verdict([tut_msg], first_charge='1', same_day=False, anchor='tut1')
    v['reason'] = 'eligible_first_charge'
    fs = FakeSelf()
    run_verdict(fs, FakeCustomer(), v)
    assert v['eligible'] is True and v['reason'] == 'eligible_first_charge', f'first charge fallback broken: {v}'
    assert len(fs.submit_q) == 1 and len(fs._store.register_calls) == 1

    # 4c 首充 + 空候选 → eligible_first_charge 兜底
    v = make_verdict([], first_charge='1', same_day=False, anchor='')
    v['reason'] = 'eligible_first_charge'
    fs = FakeSelf()
    run_verdict(fs, FakeCustomer(), v)
    assert v['eligible'] is True and v['reason'] == 'eligible_first_charge' and len(fs.submit_q) == 1

    # --- 5. AI 不可用（超时/未配置）时，非教程但未达确定词表的口语消息必须转人工/不可提交（绝不静默放行） ---
    oral = {'msg_id': 'oral1', 'time': 1798237798000, 'content': '亲您点这个进去支付一下就可以啦'}
    v = make_verdict([oral], first_charge='2', same_day=False, anchor='oral1')
    fs = FakeSelf()
    jev_state['ai_answers'] = RuntimeError('timeout')
    run_verdict(fs, FakeCustomer(), v)
    assert len(fs._store.register_calls) == 0 and len(fs.submit_q) == 0 and v['eligible'] is False, \
        f'AI unavailable must NOT submit: {v}'

    return len(rules.GOLDEN_CASES)


if __name__ == '__main__':
    target = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_EXE
    n = run_suite(target)
    print(f'ALL pyrt guide 370 end-to-end & golden tests PASSED on {target} ({n} golden cases + AI high-score trap + first-charge matrix)')
