# -*- coding: utf-8 -*-
"""1.1.360 pyrt 搜索取人精确命中优先与早停（基于 359）：
1. _on_search_rows：保留 341 兜底关键词；若候选行中含 openid == customer.openid 的行，直接收窄为精确行，
   不再混入其他应用/其他记录参与打分（精确相等语义明确，不属于猜行）。
2. _on_search_messages：当前已打开会话 friend_openid == customer.openid 时，立即 _finish_search_handoff，
   不再打开其余候选行、不再 reopen；prefetched 直接复用刚读到的会话消息。
"""
import os, sys, struct, zlib, marshal, hashlib
sys.path.insert(0, r'D:/upgrade_343')
sys.path.insert(0, r'D:/2026-12-04-23-31-49')
import patch_custom_v5 as v5
import patch_deterministic_guide as v12
import patch_339_pickup as p339
from patch_io import env_path, write_output

SRC = env_path('PYRT_360_SRC', r'D:/upgrade_343/out/zhima-pyrt-359.exe')
OUT = env_path('PYRT_360_OUT', r'D:/upgrade_343/out/zhima-pyrt-360.exe')
MOD = 'api_server.claim.runner.search'

NEW_ROWS = r'''
def _on_search_rows(self, ok, result, error):
    """Search rows with fallback keywords + exact openid priority (1.1.360)."""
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

NEW_MSGS = r'''
def _on_search_messages(self, ok, result, error):
    """Read candidate session; stop early on exact openid match (1.1.360)."""
    if not self._search_tasks:
        return
    task = self._search_tasks[0]
    customer = task.customer
    rows = [row for row in result.get('messages') or [] if isinstance(row, dict)] if ok else []
    if ok:
        staff_id = str(result.get('staff_id') or '') or self.staff_id
        if staff_id:
            self.staff_id = staff_id
        if task.opened_openid and str(task.opened_openid) == str(customer.openid or ''):
            task.best_index = task.cursor
            task.best_rows = rows
            self._finish_search_handoff(task)
            return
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


def compile_fn(src, name, extra=None):
    ns = {'claim_store': object(), 'constants': object(), 'claim_leak': object(), 'claim_verify': object(),
          'Any': object, 'Optional': object, 'dict': dict, 'int': int}
    if extra:
        ns.update(extra)
    exec(compile('from __future__ import annotations\n' + src.strip(), '<p360>', 'exec'), ns)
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

    c1 = compile_fn(NEW_ROWS, '_on_search_rows')
    co = v12.replace_code(co, '_on_search_rows', c1)
    c2 = compile_fn(NEW_MSGS, '_on_search_messages')
    co = v12.replace_code(co, '_on_search_messages', c2)

    f1 = v12.find_code(co, '_on_search_rows')
    f2 = v12.find_code(co, '_on_search_messages')
    assert f1 and 'target_oid' in f1.co_varnames and 'tried_keywords' in f1.co_names
    assert f2 and any('best_rows' in str(v) for v in f2.co_names)

    out = p339.rebuild(data, MOD, co, entries, ps, pyz, toc, pyver, pylib, magic4)
    write_output(OUT, out)
    print('pyrt 360 md5', hashlib.md5(out).hexdigest())


if __name__ == '__main__':
    main()
