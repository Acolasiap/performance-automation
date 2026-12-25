# -*- coding: utf-8 -*-
"""离线单测：358 版 _handle_claim_auto_recheck 的 pickup 入池过滤（H 跳过 / 新人放行 / pending 跳过）"""
import sys, os, struct, zlib, marshal, types, sqlite3, threading, json, tempfile
sys.path.insert(0, r'D:/upgrade_343'); sys.path.insert(0, r'D:/2026-12-04-23-31-49')
import patch_custom_v5 as v5

EXE = r'D:/upgrade_343/out/zhima-pyrt-359.exe'
data = open(EXE, 'rb').read()
cp, ps, pl, to, tl, pyver, pylib, entries = v5.parse_exe(data)
pe = next(e for e in entries if e['name'] == 'PYZ.pyz')
pyz = data[ps + pe['off']:ps + pe['off'] + pe['clen']]
tp = struct.unpack('!i', pyz[8:12])[0]
toc = dict(marshal.loads(pyz[tp:]))


def load(n):
    t, mp, ml = toc[n]
    raw = zlib.decompress(pyz[mp:mp + ml])
    hdr = raw[:16] if raw[:4] == bytes.fromhex('cb0d0d0a') else b''
    return marshal.loads(raw[len(hdr):])


def find(c, name):
    st = [c]
    while st:
        x = st.pop()
        for k in x.co_consts:
            if isinstance(k, types.CodeType):
                if k.co_name == name:
                    return k
                st.append(k)
    return None


co = load('api_server.claim.claim_automation')
fn_code = find(co, '_handle_claim_auto_recheck')
assert fn_code is not None

db_file = os.path.join(tempfile.mkdtemp(), 't.sqlite')
c0 = sqlite3.connect(db_file)
c0.executescript('''
create table auto_customers(openid text primary key, app_id text, nickname text, device_nos text, status text, last_processed_at int default 0, last_chat_ms int default 0, last_live_check_at int default 0);
create table auto_claims(openid text, app_id text, device_no text);
create table auto_run_items(openid text, app_id text, run_id text, status text);
create table auto_runs(run_id text, mode text);
''')
c0.execute("insert into auto_customers(openid,app_id,nickname,device_nos,status,last_processed_at) values('h_cust','506998','n','[\"111\"]','waiting',0)")
c0.execute("insert into auto_customers(openid,app_id,nickname,device_nos,status,last_processed_at) values('p_cust','506998','n','[\"222\"]','pending',0)")
c0.execute("insert into auto_customers(openid,app_id,nickname,device_nos,status,last_processed_at) values('keep_cust','506998','n','[\"444\"]','pickup',0)")
c0.execute("insert into auto_run_items values('h_cust','506998','run_1','waiting')")
c0.execute("insert into auto_runs values('run_1','register')")
c0.execute("insert into auto_run_items values('f_cust','506998','run_1','failed')")
c0.execute("insert into auto_customers(openid,app_id,nickname,device_nos,status,last_processed_at) values('f_cust','506998','n','[\"666\"]','failed',0)")
c0.execute("insert into auto_claims values('c_cust','506998','333')")
c0.commit(); c0.close()


class FakeStore:
    def __init__(self):
        self._lock = threading.Lock()
        self.upserts = []
        self.updated = []
    def _connect(self):
        c = sqlite3.connect(db_file, timeout=5)
        c.row_factory = sqlite3.Row
        return c
    def upsert_customer(self, oid, aid, nick, devs, status, last_chat_ms=0):
        self.upserts.append((oid, aid, status))
        c = self._connect()
        c.execute("insert or ignore into auto_customers(openid,app_id,nickname,device_nos,status,last_processed_at) values(?,?,?,?,?,0)",
                  (oid, aid, nick, json.dumps(devs), status))
        c.execute("update auto_customers set status=?, device_nos=? where openid=? and app_id=?", (status, json.dumps(devs), oid, aid))
        c.commit(); c.close()
    def customers_by_status(self, st):
        c = self._connect(); rows = c.execute("select openid from auto_customers where status=?", (st,)).fetchall(); c.close()
        return [dict(r) for r in rows]


store = FakeStore()
sent = {}
state = {'picked': None}


class Engine:
    def summary(self): return {'run_id': 'run_test'}
    def start_recheck(self, limit=0, scope='new'):
        state['picked'] = [r[0] for r in store._connect().execute("select openid from auto_customers where status='pickup'").fetchall()]
        return 'run_test'


class Runner:
    class ClaimRunError(Exception):
        pass


class UM:
    class _Ctx:
        def __enter__(self): return self
        def __exit__(self, *a): return False
    def automation_scope(self): return self._Ctx()


payload = {'scope': 'pickup', 'candidates': [
    {'openid': 'h_cust', 'app_id': '506998', 'device_nos': ['111'], 'nickname': 'n'},   # H → 应跳过
    {'openid': 'p_cust', 'app_id': '506998', 'device_nos': ['222'], 'nickname': 'n'},   # 已存在 pending → 跳过
    {'openid': 'new_cust', 'app_id': '506998', 'device_nos': ['555'], 'nickname': 'new'},  # 新人 → 入池
    {'openid': 'c_cust', 'app_id': '506998', 'device_nos': ['333'], 'nickname': 'c'},   # 有 auto_claims → 跳过
    {'openid': 'f_cust', 'app_id': '506998', 'device_nos': ['666'], 'nickname': 'f'},   # 只失败过 → 应放行
    {'openid': 'h_cust', 'app_id': '506998', 'device_nos': ['111'], 'nickname': 'n'},   # 重复
]}


class FakeSelf:
    def _read_body_json(self): return payload
    def _require_claim_automation(self, x): return True
    def _send_json(self, obj, code=200): sent['obj'] = obj; sent['code'] = code


g = {'claim_store_instance': lambda: store, 'claim_engine': lambda: Engine(), 'runner': Runner,
     'upstream_metrics': UM(), 'claim_store': types.SimpleNamespace()}
func = types.FunctionType(fn_code, g)
FakeSelf._handle = func
FakeSelf()._handle() if False else func(FakeSelf())

print('sent:', sent)
ids = [r[0] for r in sqlite3.connect(db_file).execute("select openid from auto_customers order by openid")]
stat = [tuple(r) for r in sqlite3.connect(db_file).execute("select openid,status from auto_customers order by openid")]
print('db after:', stat)
print('picked(run pool view):', state['picked'])
ok = (sent.get('code') == 200 and sent['obj'].get('picked') == 2
      and sent['obj'].get('candidates') == 3
      and 'new_cust' in state['picked'] and 'f_cust' in state['picked'] and 'h_cust' not in state['picked'] and 'c_cust' not in state['picked'])
print('TEST', 'PASS' if ok else 'FAIL')
