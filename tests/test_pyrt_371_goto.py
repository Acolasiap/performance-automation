# -*- coding: utf-8 -*-
"""1.1.371 主轮 goto 回退本人搜索 + switch_failed 2h 冷却 离线字节码测试。

直接加载 zhima-pyrt-371.exe PYZ 中真实 _on_goto / _on_collect / _settle_search_failure / _finish_search_handoff 字节码执行。
"""
import os
import sys
import time
import types
import struct
import zlib
import marshal

# 本项目优先：D:/upgrade_343 仅作历史构建脚本兜底，禁止遮蔽本项目模块。
_371_here = os.path.dirname(os.path.abspath(__file__))
_371_root = os.path.dirname(_371_here)
sys.path[:0] = [
    _371_here, _371_root,
    'D:/upgrade_343',
]
import patch_custom_v5 as v5

EXE = os.environ.get('PYRT_371_OUT', r'D:/upgrade_343/out/zhima-pyrt-371.exe')


def load_fns(exe):
    raw = open(exe, 'rb').read()
    cp, ps, pl, to, tl, pyver, pylib, entries = v5.parse_exe(raw)
    pe = next(e for e in entries if e['name'] == 'PYZ.pyz')
    pyz = raw[ps + pe['off']:ps + pe['off'] + pe['clen']]
    toc = dict(marshal.loads(pyz[struct.unpack('!i', pyz[8:12])[0]:]))

    def mod_code(name):
        t, mp, ml = toc[name]
        b = zlib.decompress(pyz[mp:mp + ml])
        hdr = b[:16] if b[:4] == bytes.fromhex('cb0d0d0a') else b''
        return marshal.loads(b[len(hdr):])

    def find(co, name):
        for c in co.co_consts:
            if isinstance(c, types.CodeType):
                if c.co_name == name:
                    return c
                r = find(c, name)
                if r:
                    return r
        return None

    co_c = mod_code('api_server.claim.runner.collect')
    co_s = mod_code('api_server.claim.runner.search')
    return {
        '_on_goto': find(co_c, '_on_goto'),
        '_on_collect': find(co_c, '_on_collect'),
        '_settle_search_failure': find(co_s, '_settle_search_failure'),
        '_finish_search_handoff': find(co_s, '_finish_search_handoff'),
    }


class CustomerRefStub:
    def __init__(self, openid='', app_id='506998', nickname='nick', device_nos=None, star_color='', last_chat_ms=0):
        self.openid = openid
        self.app_id = app_id
        self.nickname = nickname
        self.device_nos = list(device_nos or [])
        self.star_color = star_color
        self.last_chat_ms = last_chat_ms
        self.leak = None
        self.search_opened = False
        self.prefetched = None


class TaskStub:
    def __init__(self, customer, detail=None, opened_openid='', best_rows=None, best_index=0):
        self.customer = customer
        self.purpose = 'register'
        self.keyword = (customer.device_nos or [customer.nickname])[0]
        self.detail = dict(detail or {})
        self.opened_openid = opened_openid
        self.best_rows = list(best_rows or [{'content': 'msg'}])
        self.best_index = best_index


class StoreStub:
    def __init__(self):
        self.status_map = {}
        self.upserts = []
        self.events = []
        self.run_updates = []

    def customer_status(self, openid, app_id):
        return self.status_map.get(openid, 'failed')

    def upsert_customer(self, *a, **kw):
        self.upserts.append((a, kw))

    def set_customer_status(self, *a, **kw):
        raise AssertionError('cooldown logic must NOT write customer status directly')

    def update_run(self, *a, **kw):
        self.run_updates.append((a, kw))

    def log_event(self, *a, **kw):
        self.events.append((a, kw))


class EngineStub:
    def __init__(self):
        self._store = StoreStub()
        self._recheck_scope = ''
        self._current_stage = 'open'
        self._current_customer = None
        self.run_id = 'run_test_371'
        self.staff_id = '810081292'
        self.settled = []
        self.bumps = []
        self.searches = []
        self.pop_awaiting_calls = 0
        self.evidence_goto_calls = []
        self.dropped = 0
        self._awaiting_messages = []
        self._customers = {}
        self._pending_screen = []
        self._collect_needed = 100
        self._batch_collected = 0
        self._collected_total = 0
        self._stop_batching = False
        self._collecting = True
        self._stats = {}
        self._chat_open_key = None

    def _bump(self, k):
        self.bumps.append(k)

    def _settle(self, customer, status, reason, detail=None):
        self.settled.append((customer.openid, status, reason, detail or {}))

    def _pop_awaiting(self):
        self.pop_awaiting_calls += 1

    def _on_evidence_goto(self, ok, error):
        self.evidence_goto_calls.append((ok, error))

    def _start_search(self, customer, purpose, detail):
        self.searches.append((customer.openid, purpose, dict(detail or {})))

    def _fail_run(self, msg):
        raise AssertionError('unexpected _fail_run: ' + str(msg))

    def _drop_search_task(self):
        self.dropped += 1

    def _note_leak_outcome(self, *a):
        pass

    def _bind_leak_identity(self, *a):
        pass


def make_env(exe_path=None):
    codes = load_fns(exe_path or EXE)
    store_mod = types.SimpleNamespace(CUSTOMER_PENDING='pending', CUSTOMER_FAILED='failed', CUSTOMER_INVALID='invalid',
                                      CUSTOMER_MANUAL='manual', CUSTOMER_SKIPPED='skipped',
                                      COMMISSION_FAILED='failed', COMMISSION_MANUAL='manual')
    consts_mod = types.SimpleNamespace(SEARCH_PURPOSE_REGISTER='register', SEARCH_PURPOSE_LEAK='leak')

    g_col = {'str': str, 'int': int, 'float': float, 'list': list, 'dict': dict, 'isinstance': isinstance, 'getattr': getattr,
             'claim_store': store_mod, 'CustomerRef': CustomerRefStub, 'constants': consts_mod, 'Exception': Exception}
    g_se = {'str': str, 'int': int, 'float': float, 'list': list, 'dict': dict, 'isinstance': isinstance, 'getattr': getattr,
            'claim_store': store_mod, 'constants': consts_mod, 'Exception': Exception}

    fn_goto = types.FunctionType(codes['_on_goto'], g_col)
    fn_col = types.FunctionType(codes['_on_collect'], g_col)
    fn_ssf = types.FunctionType(codes['_settle_search_failure'], g_se)
    fn_fh = types.FunctionType(codes['_finish_search_handoff'], g_se)
    return fn_goto, fn_col, fn_ssf, fn_fh


def run_suite(exe_path=None):
    fn_goto, fn_col, fn_ssf, fn_fh = make_env(exe_path)
    return _run_body(fn_goto, fn_col, fn_ssf, fn_fh)


def _run_body(fn_goto, fn_col, fn_ssf, fn_fh):

    # 1. 主轮 goto 失败 → 回退一次本人搜索，不直接落 failed，不写冷却
    e = EngineStub()
    c = CustomerRefStub(openid='oidA.476803', device_nos=['8666459971'], nickname='8666459971')
    e._current_customer = c
    fn_goto(e, False, {}, '客户已失效或无法加载')
    assert len(e.searches) == 1 and e.searches[0][0] == 'oidA.476803' and e.searches[0][2].get('fallback') == 'main_goto_failed', e.searches
    assert len(e.settled) == 0 and not getattr(e, '_switch_fail_cd', None), 'must not settle failed before search fallback'
    assert e.pop_awaiting_calls == 1

    # 同一 customer 再次 goto 失败（标记已在）→ 不再回退，落 failed 并写 2h 冷却
    fn_goto(e, False, {}, '客户已失效或无法加载')
    assert len(e.searches) == 1, 'must NOT retry search fallback twice for same customer object'
    assert len(e.settled) == 1 and e.settled[0][1] == 'failed' and e.settled[0][2] == 'switch_failed'
    cd_until = e._switch_fail_cd.get(('oidA.476803', '506998'), 0)
    assert cd_until > time.time() + 7000, f'cooldown not written correctly: {cd_until}'

    # 2. pickup 原分支不变（用 _pickup_search_fb 与 pickup_goto_failed）
    e2 = EngineStub()
    e2._recheck_scope = 'pickup'
    c2 = CustomerRefStub(openid='oidP.629611', device_nos=['12345678'])
    e2._current_customer = c2
    fn_goto(e2, False, {}, 'err')
    assert len(e2.searches) == 1 and e2.searches[0][2].get('fallback') == 'pickup_goto_failed', e2.searches

    # 3. 出图 evidence_goto 失败不走回退
    e3 = EngineStub()
    e3._current_stage = 'evidence_goto'
    e3._current_customer = c
    fn_goto(e3, False, {}, 'shot err')
    assert len(e3.evidence_goto_calls) == 1 and len(e3.searches) == 0

    # 4. 主轮回退搜索失败（search_not_found / search_no_anchor）→ 一律落 failed + 冷却，不落 manual、不落 invalid
    for rsn in ('search_not_found', 'search_no_anchor', 'search_failed', 'search_not_self_session'):
        e4 = EngineStub()
        cu = CustomerRefStub(openid='oidB.476803', device_nos=['8666459971'])
        t = TaskStub(cu, detail={'fallback': 'main_goto_failed'}, opened_openid='')
        fn_ssf(e4, t, rsn, 'test fail ' + rsn)
        assert len(e4.settled) == 1 and e4.settled[0][1] == 'failed' and e4.settled[0][2] == rsn, f'{rsn} settled wrong: {e4.settled}'
        assert ('oidB.476803', '506998') in e4._switch_fail_cd, 'cooldown missing on search failure'
        assert e4.dropped == 1 and e4.bumps == ['failed'], f'bumps wrong: {e4.bumps}'

    # 1.1.374 用户拍板「转人工完全自动化」：原「非回退普通搜索失败落 manual」旧口径被取代，统一落 failed + 冷却自动重试、永不落 manual
    e4b = EngineStub()
    cu = CustomerRefStub(openid='oidC.476803', device_nos=['12345'])
    fn_ssf(e4b, TaskStub(cu, detail={}), 'search_not_found', 'nf')
    assert e4b.settled[0][1] == 'failed' and e4b.settled[0][1] != 'manual', f'must never settle manual: {e4b.settled}'
    assert ('oidC.476803', '506998') in getattr(e4b, '_switch_fail_cd', {}), 'fallback search failure must have cooldown'

    # 5. _finish_search_handoff 本人硬闸：main_goto_failed 非本人拒绝交接；本人正常交接；非 main_goto_failed 原跨应用逻辑不动
    e5 = EngineStub()
    cu5 = CustomerRefStub(openid='oidX.476803', device_nos=['11111'])
    t_self = TaskStub(cu5, detail={'fallback': 'main_goto_failed'}, opened_openid='oidX.476803')
    # bind _settle_search_failure into engine for callback from handoff
    e5._settle_search_failure = lambda *a: fn_ssf(e5, *a)
    fn_fh(e5, t_self)
    assert len(e5._awaiting_messages) == 1 and e5._awaiting_messages[0] is cu5 and cu5.search_opened is True
    assert not getattr(e5, '_switch_fail_cd', None)

    e6 = EngineStub()
    e6._settle_search_failure = lambda *a: fn_ssf(e6, *a)
    cu6 = CustomerRefStub(openid='oidX.476803', device_nos=['11111'])
    t_other = TaskStub(cu6, detail={'fallback': 'main_goto_failed'}, opened_openid='oidOTHER.629611')
    fn_fh(e6, t_other)
    assert len(e6._awaiting_messages) == 0, 'MUST NOT handoff non-self session messages to customer!'
    assert cu6.prefetched is None and cu6.search_opened is False
    assert len(e6.settled) == 1 and e6.settled[0][1] == 'failed' and e6.settled[0][2] == 'search_not_self_session'
    assert ('oidX.476803', '506998') in e6._switch_fail_cd

    e7 = EngineStub()
    cu7 = CustomerRefStub(openid='oidX.476803', device_nos=['11111'])
    t_orig = TaskStub(cu7, detail={}, opened_openid='oidOTHER.629611')
    fn_fh(e7, t_orig)
    assert len(e7._awaiting_messages) == 1 and t_orig.detail.get('evidence_app_note'), 'original cross-app search behavior broken!'

    # 6. _on_collect 冷却过滤：冷却期内跳过（保留冷却项），到期放行（清除冷却项），不直写状态/不推云
    e8 = EngineStub()
    now = time.time()
    e8._switch_fail_cd = {('cool.1', '506998'): now + 3600, ('exp.1', '506998'): now - 10}
    e8._store.status_map = {'cool.1': 'failed', 'exp.1': 'failed', 'new.1': None}
    items = [
        {'openid': 'cool.1', 'app_id': '506998', 'device_nos': ['11111'], 'nickname': 'cool'},
        {'openid': 'exp.1', 'app_id': '506998', 'device_nos': ['22222'], 'nickname': 'exp'},
        {'openid': 'new.1', 'app_id': '506998', 'device_nos': ['33333'], 'nickname': 'new'},
    ]
    fn_col(e8, True, {'items': items, 'exhausted': True}, '')
    got_oids = set(e8._customers.keys())
    assert ('cool.1', '506998') not in got_oids, 'cooling customer must be skipped by _on_collect'
    assert ('exp.1', '506998') in got_oids and ('new.1', '506998') in got_oids
    assert ('cool.1', '506998') in e8._switch_fail_cd and ('exp.1', '506998') not in e8._switch_fail_cd
    assert len(e8._pending_screen) == 2 and len(e8._store.upserts) == 2, 'cooling customer must not even be upserted'

    return 7


if __name__ == '__main__':
    target = sys.argv[1] if len(sys.argv) > 1 else EXE
    n = run_suite(target)
    print(f'ALL pyrt 371 goto-fallback + cooldown bytecode tests PASSED ({n} groups) on {target}')
