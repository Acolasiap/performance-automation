# -*- coding: utf-8 -*-
"""一次性归位：pickup ∩ H（主流程处理过）→ 按最近主流程结论还原；pickup ∩ S（本月星标）→ pending。
用法：python cleanup_pickup_pool.py          # 干跑
      python cleanup_pickup_pool.py --apply  # 执行
"""
import sqlite3, json, sys, time
from collections import Counter

DB = r"C:/Users/Administrator/AppData/Local/芝麻助手/claim_automation.sqlite"
S_FILE = r"C:/tmp/star_ids.json"
APPLY = "--apply" in sys.argv
VALID = {"pending","pickup","processing","done","skipped","invalid","manual","waiting","renewing","failed","hit"}

con = sqlite3.connect(DB, timeout=30)
con.row_factory = sqlite3.Row
now = int(time.time())

S = set(json.load(open(S_FILE, encoding="utf-8"))["ids"])

H = set(r[0] for r in con.execute(
    "select distinct i.openid from auto_run_items i join auto_runs r on r.run_id=i.run_id where r.mode='register'"))
H |= set(r[0] for r in con.execute("select distinct openid from auto_claims"))
print("S(本月星标) =", len(S), " H(主流程处理过) =", len(H))

rows = con.execute("""select i.openid, i.status, i.reason, i.updated_at
                      from auto_run_items i join auto_runs r on r.run_id=i.run_id
                      where r.mode='register' order by i.updated_at""").fetchall()
last = {}
for r in rows:
    last[r["openid"]] = (r["status"], r["reason"])

pick = con.execute("select openid, app_id, nickname, device_nos, status, first_seen_at, last_processed_at from auto_customers where status='pickup'").fetchall()
plan = []
for p in pick:
    oid = p["openid"]
    if oid in H:
        st, reason = last.get(oid, ("pending", ""))
        if st not in VALID:
            st = "pending"
        plan.append((p, st, "restore:" + str(reason)))
    elif oid in S:
        plan.append((p, "pending", "star_back"))

cnt = Counter((st, why) for _, st, why in plan)
print("计划变更:", sum(cnt.values()), "条（pickup 池共", len(pick), "）")
for k, n in cnt.most_common():
    print("  ", k, n)
print("清理后 pickup 预计:", len(pick) - len(plan))

if not APPLY:
    print("DRY-RUN，未写库。加 --apply 执行。")
    sys.exit(0)

cur = con.cursor()
outbox = []
for p, st, why in plan:
    cur.execute("update auto_customers set status=?, last_processed_at=? where openid=? and app_id=? and status='pickup'",
                (st, now, p["openid"], p["app_id"]))
    try:
        devs = json.loads(p["device_nos"] or "[]")
    except Exception:
        devs = []
    payload = json.dumps({"openid": p["openid"], "app_id": p["app_id"], "nickname": p["nickname"],
                          "device_nos": devs, "status": st,
                          "first_seen_at": p["first_seen_at"], "last_processed_at": now}, ensure_ascii=False)
    cur.execute("insert into auto_sync_outbox (kind,payload,created_at,attempts) values ('customer',?,?,0)", (payload, now))
con.commit()
print("已写入 DB；outbox 新条目:", len(plan))
print("status 分布:", [(r[0], r[1]) for r in con.execute("select status,count(*) from auto_customers group by status order by 2 desc")])
con.close()
