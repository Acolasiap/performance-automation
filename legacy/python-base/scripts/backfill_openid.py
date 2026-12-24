#!/usr/bin/env python
"""回填：给 eligible 且 attribution.openid 为空的候选，找回正确会话 openid/appid。
只更新 evidence.attribution 的 openid/appid，不改 valid 判定。
"""
from __future__ import annotations

import argparse
import asyncio
import importlib.util
import json
import os
import sqlite3
import sys
import time
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
ROOT = SCRIPT_DIR.parent
sys.path.insert(0, str(ROOT))

from app import db  # noqa: E402

spec = importlib.util.spec_from_file_location("rj", SCRIPT_DIR / "rejudge_eligible.py")
rj = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rj)

DB_PATH = Path(os.environ.get("WORKBENCH_DATA_DIR", r"C:\Users\Administrator\AppData\Roaming\own-workbench\data")) / "workbench.sqlite3"


def load_targets(limit: int) -> list[tuple[str, dict, dict]]:
    c = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
    rows = c.execute("SELECT id,facts,evidence FROM claim_candidates WHERE status='eligible'").fetchall()
    out = []
    for cid, fx, ev in rows:
        f = json.loads(fx or "{}")
        e = json.loads(ev or "{}")
        a = e.get("attribution") or {}
        # 回填所有 valid 但未经本脚本回填过的（包括已有旧openid的）
        if a.get("valid") is True and not a.get("openid_backfilled_at"):
            out.append((cid, f, e))
        if len(out) >= limit:
            break
    c.close()
    return out


async def find_openid(client, cid: str, facts: dict, evidence: dict) -> dict:
    """用与重判一致的搜索键，拿所有命中会话，取第一个 valid 会话的 openid/appid。"""
    zid = (evidence.get("zhima_identity") or {})
    keys = []
    for k in ("order_vcode", "card_vcode"):
        v = str(facts.get(k) or "").strip()
        for stype in ("2", "1"):
            if v and (v, stype) not in keys:
                keys.append((v, stype))
    if zid.get("openid"):
        keys.append((str(zid["openid"]), "3"))
    for k in ("order_phone", "card_phone", "order_iccid"):
        v = str(facts.get(k) or "").strip()
        for stype in ("2", "1"):
            if v and (v, stype) not in keys:
                keys.append((v, stype))
    keys = keys[:6]
    payment = facts.get("order_time") or facts.get("paid_at")
    sessions = []
    staff_id = ""
    for keyword, stype in keys:
        raw = await client.evaluate(rj.js_search_hits(keyword, stype))
        hit = json.loads(raw) if isinstance(raw, str) else (raw or {})
        if hit.get("ok") and hit.get("sessions"):
            sessions = hit["sessions"]
            sraw = await client.evaluate(rj.rea.js_search_open(keyword, stype))
            sres = json.loads(sraw) if isinstance(sraw, str) else (sraw or {})
            staff_id = str(sres.get("staff_id") or "")
            break
    if not sessions:
        return {"ok": False, "reason": "无命中会话"}
    for sidx, sess in enumerate(sessions):
        oid = str(sess.get("openid") or "")
        appid = str(sess.get("appid") or "506998")
        if not oid:
            continue
        hist_raw = await client.evaluate(rj.rea.JS_HISTORY_MSG_PAGED.replace(
            "/*OPENID*/", json.dumps(oid)).replace("/*APPID*/", json.dumps(appid)))
        hist = json.loads(hist_raw) if isinstance(hist_raw, str) else (hist_raw or {})
        messages = list(hist.get("messages") or [])
        verdict = rj.attribution.judge_attribution(payment, rj.rea._staff_messages(messages), staff_id)
        if verdict.get("valid"):
            return {"ok": True, "openid": oid, "appid": appid, "session_index": sidx, "msg_count": len(messages)}
    return {"ok": False, "reason": "所有会话均判无效", "sessions": len(sessions)}


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=5)
    ap.add_argument("--port", type=int, default=9223)
    args = ap.parse_args()

    targets = load_targets(args.limit)
    print(f"待回填 {len(targets)} 条", flush=True)
    if not targets:
        return

    client = await rj.ensure_worker(args.port)
    ok = fail = 0
    for i, (cid, facts, evidence) in enumerate(targets):
        try:
            res = await find_openid(client, cid, facts, evidence)
        except Exception as exc:
            res = {"ok": False, "reason": f"{type(exc).__name__}: {exc}"}
        if res.get("ok"):
            a = evidence.setdefault("attribution", {})
            a["openid"] = res["openid"]
            a["appid"] = res["appid"]
            a["openid_backfilled_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
            db.update_claim_candidate_evidence(rj.TENANT, cid, evidence)
            ok += 1
            print(f"[{i+1}/{len(targets)}] {cid[:16]} ✓ {res['openid'][:16]}/{res['appid']}", flush=True)
        else:
            fail += 1
            print(f"[{i+1}/{len(targets)}] {cid[:16]} ✗ {res.get('reason','')[:50]}", flush=True)
        if (i + 1) % 8 == 0:
            await rj.reset_worker(client)
    print(f"完成：成功 {ok} / 失败 {fail}", flush=True)


if __name__ == "__main__":
    asyncio.run(main())
