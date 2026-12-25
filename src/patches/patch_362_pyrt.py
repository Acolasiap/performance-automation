# -*- coding: utf-8 -*-
"""1.1.362 pyrt 证据会话一致性（基于 360）：
铁律：截图证据必须来自清单归属 openid（customer.openid）本人的会话，禁止把搜索结果里其他 openid
（同设备号/同昵称的另一条应用记录）会话里的引导消息拿来给 customer 判归属与出图。

改动（只动 api_server.claim.runner.search 的 3 个方法）：
1. _on_search_rows：保留 341 兜底关键词 + 360 精确 openid 候选收窄（精确行排最前）。
2. _on_search_row_opened：
   - 非 reopen 阶段，若点开后 friend_openid != customer.openid，直接跳过该行（不读不判），看下一候选；
   - 若候选行全部不是本人 openid，不判 invalid，回退到 _awaiting_messages 常规 goto_customer 本人会话路径。
3. _on_search_messages：仅 opened_openid == customer.openid 时允许使用 prefetched 早停交接（与清单 openid 一致）。
"""
import os, sys, struct, zlib, marshal, hashlib
sys.path.insert(0, r'D:/upgrade_343')
sys.path.insert(0, r'D:/2026-12-04-23-31-49')
import patch_custom_v5 as v5
import patch_deterministic_guide as v12
import patch_339_pickup as p339
from patch_io import env_path, write_output

SRC = env_path('PYRT_362_SRC', r'D:/upgrade_343/out/zhima-pyrt-360.exe')
OUT = env_path('PYRT_362_OUT', r'D:/upgrade_343/out/zhima-pyrt-362.exe')
MOD = 'api_server.claim.runner.search'

NEW_ROWS = r'''
def _on_search_rows(self, ok, result, error):
    """Search rows with fallback keywords + exact openid narrowing."""
    if not self._search_tasks:
        return
    task = self._search_tasks[0]
    rows = [row for row in result.get('rows') or [] if isinstance(row, dict)] if ok else []
    cust = task.customer
    if not ok:
        self._settle_search_failure(task, 'search_failed', error or '搜索失败')
        return
    if not rows:
        import re as _re
        tried = list(getattr(task, 'tried_keywords', None) or [])
        if not tried:
            tried = [str(task.keyword or '')]
        cands = []
        def _addk(v):
            v = str(v or '').strip()
            if v and v not in tried and v not in cands:
                cands.append(v)
        for _d in (cust.device_nos or []):
            _addk(_re.sub(r'\s+', '', str(_d)))
        _addk(_re.sub(r'\s+', '', str(task.keyword or '')))
        _nick = str(cust.nickname or '')
        if _nick:
            for _tok in _re.split(r'[^0-9A-Za-z]+', _nick):
                if len(_tok) >= 5 and _re.search(r'\d', _tok):
                    _addk(_tok)
        if cands:
            _nxt = cands[0]
            task.tried_keywords = tried + [_nxt]
            task.keyword = _nxt
            task.stage = 'search'
            self._store.log_event('search', f'搜访客 0 结果，改用兜底关键词再搜: {_nxt}', run_id=self.run_id)
            return
        self._settle_search_failure(task, 'search_not_found', '搜索没有结果（设备号/昵称 token 兜底关键词都没搜到）')
        return
    target_oid = str(getattr(cust, 'openid', '') or '')
    if target_oid:
        exact = [r for r in rows if str(r.get('openid') or '') == target_oid]
        if exact:
            rows = exact
    if len(rows) > constants.MAX_SEARCH_ROWS:
        self._settle_search_failure(task, 'search_ambiguous', f'搜索结果 {len(rows)} 行（上限 {constants.MAX_SEARCH_ROWS}），不猜')
        return
    task.candidates = rows
    task.cursor = 0
    task.stage = 'open'
'''

NEW_OPENED = r'''
def _on_search_row_opened(self, ok, result, error):
    """Open candidate row; skip non-self openid rows (1.1.362 evidence identity rule)."""
    if not self._search_tasks:
        return
    task = self._search_tasks[0]
    if not ok:
        task.cursor += 1
        if task.cursor >= len(task.candidates):
            if task.best_index is not None:
                task.stage = 'reopen'
                return
            self._settle_search_failure(task, 'search_open_failed', error or '点开搜索结果失败')
        return
    task.opened_openid = str(result.get('friend_openid') or '')
    task.opened_app_id = str(result.get('friend_app_id') or '')
    if task.stage == 'reopen':
        self._finish_search_handoff(task)
        return
    target_oid = str(getattr(task.customer, 'openid', '') or '')
    if target_oid and task.opened_openid != target_oid:
        task.cursor += 1
        if task.cursor < len(task.candidates):
            task.stage = 'open'
            return
        # 候选行均非本人 openid：回退常规 goto_customer(customer.openid) 流程，不猜、不拿别人会话当证据
        customer = task.customer
        self._drop_search_task()
        customer.prefetched = None
        customer.search_opened = False
        self._awaiting_messages.append(customer)
        self._store.log_event('search', f'{customer.openid} 候选行非本人 openid，转按 openid 打开本人会话', run_id=self.run_id)
        return
    task.stage = 'read'
'''

NEW_MSGS = r'''
def _on_search_messages(self, ok, result, error):
    """Read self session; early-stop only when opened session is exactly customer's openid."""
    if not self._search_tasks:
        return
    task = self._search_tasks[0]
    customer = task.customer
    rows = [row for row in result.get('messages') or [] if isinstance(row, dict)] if ok else []
    is_self_session = bool(task.opened_openid) and str(task.opened_openid) == str(customer.openid or '')
    if ok and is_self_session:
        staff_id = str(result.get('staff_id') or '') or self.staff_id
        if staff_id:
            self.staff_id = staff_id
        task.best_index = task.cursor
        task.best_rows = rows
        self._finish_search_handoff(task)
        return
    if ok:
        staff_id = str(result.get('staff_id') or '') or self.staff_id
        if staff_id:
            self.staff_id = staff_id
        def score_of(rows_):
            order_ms = self._search_order_ms(customer)
            if order_ms is None:
                return None
            if task.purpose == constants.SEARCH_PURPOSE_LEAK:
                return claim_leak.nearest_staff_distance_ms(rows_, staff_id, order_ms)
            return claim_verify.nearest_anchor_distance_ms(rows_, order_ms, staff_id, guidance_only=self._search_needs_guidance(customer))
        value = score_of(rows)
        if value is not None:
            better = task.best_score is None or value < task.best_score
            if better:
                task.best_index = task.cursor
                task.best_score = value
                task.best_rows = rows
    task.cursor += 1
    if task.cursor < len(task.candidates):
        task.stage = 'open'
        return
    if task.best_index is None:
        self._settle_search_failure(task, 'search_no_anchor', '候选会话里都没有可用的锚点（无当前客服消息 / 无引导话术）')
        return
    if task.best_index == task.cursor - 1 and task.opened_openid:
        self._finish_search_handoff(task)
    else:
        task.stage = 'reopen'
'''


def compile_fn(src, name):
    ns = {'claim_store': object(), 'constants': object(), 'claim_leak': object(), 'claim_verify': object(),
          'Any': object, 'Optional': object, 'dict': dict, 'int': int}
    exec(compile('from __future__ import annotations\n' + src.strip(), '<p362>', 'exec'), ns)
    return ns[name].__code__


def main():
    data = open(SRC, 'rb').read()
    cp, ps, pl, to, tl, pyver, pylib, entries = v5.parse_exe(data)
    pe = next(e for e in entries if e['name'] == 'PYZ.pyz')
    pyz = data[ps + pe['off']:ps + pe['off'] + pe['clen']]
    magic4 = pyz[4:8]
    assert magic4 == bytes.fromhex('cb0d0d0a')
    tp = struct.unpack('!i', pyz[8:12])[0]
    toc = list(marshal.loads(pyz[tp:]))
    toc_dict = dict(toc)
    t, mp, ml = toc_dict[MOD]
    raw = zlib.decompress(pyz[mp:mp + ml])
    hdr = raw[:16] if raw[:4] == bytes.fromhex('cb0d0d0a') else b''
    co = marshal.loads(raw[len(hdr):])

    for fn_name, src in [('_on_search_rows', NEW_ROWS), ('_on_search_row_opened', NEW_OPENED), ('_on_search_messages', NEW_MSGS)]:
        co = v12.replace_code(co, fn_name, compile_fn(src, fn_name))

    f_open = v12.find_code(co, '_on_search_row_opened')
    f_msg = v12.find_code(co, '_on_search_messages')
    assert f_open and 'target_oid' in f_open.co_varnames and 'search_opened' in f_open.co_names
    assert f_msg and 'is_self_session' in f_msg.co_varnames

    out = p339.rebuild(data, MOD, co, entries, ps, pyz, toc, pyver, pylib, magic4)
    write_output(OUT, out)
    print('pyrt 362 md5', hashlib.md5(out).hexdigest())


if __name__ == '__main__':
    main()
