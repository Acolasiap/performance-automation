# -*- coding: utf-8 -*-
"""1.1.358:
  #1 尾量补漏入池跳过「主流程（register）处理过」的客户
     H = auto_run_items(register runs) ∪ auto_claims，与状态无关
  #3 主流程 _on_collect 接受 status='pickup'（星标客户被误分到补漏时能自动拉回 pending）
"""
import os, sys, struct, zlib, marshal, hashlib, types, dis
sys.path.insert(0, r'D:/upgrade_343')
sys.path.insert(0, r'D:/2026-12-04-23-31-49')
import patch_custom_v5 as v5
import patch_deterministic_guide as v12
import patch_339_pickup as p339

SRC = r'D:/upgrade_343/out/zhima-pyrt-358.exe'
OUT = r'D:/upgrade_343/out/zhima-pyrt-359.exe'

# ---------- #1 改写 _handle_claim_auto_recheck ----------
NEW_RECHECK = p339.NEW_RECHECK
old = """        store = claim_store_instance()
        known = {}
        claimed_devs = set()
        with store._lock:
            conn = store._connect()
            try:
                for r in conn.execute("SELECT openid, app_id, status FROM auto_customers"):
                    known[(str(r['openid']), str(r['app_id']))] = str(r['status'] or '')
                for r in conn.execute("SELECT device_no FROM auto_claims WHERE device_no IS NOT NULL AND device_no != ''"):
                    claimed_devs.add(str(r['device_no']))
            finally:
                conn.close()
"""
new = """        store = claim_store_instance()
        known = {}
        claimed_devs = set()
        handled = set()          # 1.1.358: 主流程处理过的客户永久不归尾量补漏
        with store._lock:
            conn = store._connect()
            try:
                for r in conn.execute("SELECT openid, app_id, status FROM auto_customers"):
                    known[(str(r['openid']), str(r['app_id']))] = str(r['status'] or '')
                for r in conn.execute("SELECT device_no FROM auto_claims WHERE device_no IS NOT NULL AND device_no != ''"):
                    claimed_devs.add(str(r['device_no']))
                for r in conn.execute("SELECT DISTINCT i.openid FROM auto_run_items i JOIN auto_runs r ON r.run_id = i.run_id WHERE r.mode = 'register' AND i.status != 'failed'"):
                    handled.add(str(r[0] or ''))
                for r in conn.execute("SELECT DISTINCT openid FROM auto_claims"):
                    handled.add(str(r[0] or ''))
            finally:
                conn.close()
"""
assert NEW_RECHECK.count(old) == 1, ('old handled anchor', NEW_RECHECK.count(old))
NEW_RECHECK = NEW_RECHECK.replace(old, new, 1)

old2 = """            if not oid:
                continue
            st = known.get((oid, aid))
            if st is not None and st != 'failed':
                continue
"""
new2 = """            if not oid:
                continue
            if oid in handled:
                continue
            st = known.get((oid, aid))
            if st is not None and st != 'failed':
                continue
"""
assert NEW_RECHECK.count(old2) == 1, ('old2 anchor', NEW_RECHECK.count(old2))
NEW_RECHECK = NEW_RECHECK.replace(old2, new2, 1)

data = open(SRC, 'rb').read()
cp, ps, pl, to, tl, pyver, pylib, entries = v5.parse_exe(data)
pe = next(e for e in entries if e['name'] == 'PYZ.pyz')
pyz = data[ps + pe['off']:ps + pe['off'] + pe['clen']]
magic4 = pyz[4:8]
assert magic4 == bytes.fromhex('cb0d0d0a')
tp = struct.unpack('!i', pyz[8:12])[0]
toc = list(marshal.loads(pyz[tp:]))
toc_dict = dict(toc)

MOD1 = 'api_server.claim.claim_automation'
t, mp, ml = toc_dict[MOD1]
raw = zlib.decompress(pyz[mp:mp + ml])
hdr = raw[:16] if raw[:4] == bytes.fromhex('cb0d0d0a') else b''
co = marshal.loads(raw[len(hdr):])
for g in ('misc', 'runner', 'claim_engine', 'claim_store_instance', 'upstream_metrics'):
    assert g in co.co_names, 'missing global ' + g
newcode = p339.compile_func(NEW_RECHECK, '_handle_claim_auto_recheck')
co2 = v12.replace_code(co, '_handle_claim_auto_recheck', newcode)
f = v12.find_code(co2, '_handle_claim_auto_recheck')
assert f is not None and any('handled' in str(c) for c in f.co_consts + f.co_varnames), 'recheck verify fail'
assert 'handled' in f.co_varnames, 'handled var missing'
out1 = p339.rebuild(data, MOD1, co2, entries, ps, pyz, toc, pyver, pylib, magic4)
print('MOD1 done')

# 注：#3（_on_collect 接受 pickup）本次不做：q() 的搜索兜底会带回非星标客户，
# 若放行 pickup 会把补漏池客户抢进主流程。改由 #1（入池跳过 H）+ #2（查询排除 S）闭环。
out2 = out1
os.makedirs(os.path.dirname(OUT), exist_ok=True)
open(OUT, 'wb').write(out2)
print('OUT', OUT, os.path.getsize(OUT), 'md5', hashlib.md5(out2).hexdigest().upper())
