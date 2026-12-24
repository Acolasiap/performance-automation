"""重判存量候选归属（新规则：付款前 + 引导性内容才算）。

对 eligible 候选：搜索打开会话 → 翻页拉全部历史 → 新规则判定 → 更新归属。
无效的标 excluded 移出列表；有效的更新 evidence.attribution。

用法：
  python scripts/rejudge_eligible.py --limit 3      # 小批量验证
  python scripts/rejudge_eligible.py                # 全量
"""
import argparse
import asyncio
import importlib.util
import json
import os
import sys
import time
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
ROOT = SCRIPT_DIR.parent
sys.path.insert(0, str(ROOT))

from app import cdp, db  # noqa: E402

# 直接加载 attribution 模块文件，绕过 claim 包的 cryptography 依赖
_spec = importlib.util.spec_from_file_location("attribution", ROOT / "app" / "claim" / "attribution.py")
attribution = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(attribution)

# 复用 run_evidence_auto 的 JS（直接加载模块，避免跑 main）
_spec2 = importlib.util.spec_from_file_location("rea", SCRIPT_DIR / "run_evidence_auto.py")
rea = importlib.util.module_from_spec(_spec2)
_spec2.loader.exec_module(rea)

TENANT = "t-demo"
ACTOR = "admin"
LOGIN_URL = "https://im.xiaokefu.com.cn/message/chat/#/chat/receive?wechatapp_id=506998&type=2"
DISABLE_WS_JS = rea.DISABLE_WS_JS
READY_JS = rea.READY_JS

# 返回所有命中会话的 openid/appid（不读消息），供 Python 逐个会话精确判定
JS_SEARCH_HITS = r"""
(async () => {
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  const q = s => document.querySelector(s);
  const qa = s => Array.from(document.querySelectorAll(s));
  const findComp = () => {
    const root = q('.chat_search');
    if (!root) return null;
    if (root.__vue__) return root.__vue__;
    for (const e of qa('*')) { if (root.contains(e) && e.__vue__) return e.__vue__; }
    return null;
  };
  const keyword = /*KEYWORD*/, searchType = /*TYPE*/;
  if (!q('#app')) return JSON.stringify({ok:false, error:'页面未就绪'});
  if (!location.hash.includes('/search')) {
    const menu = q('li.search-menu'); if (menu) menu.click();
  }
  let comp = null;
  for (let i = 0; i < 80; i++) {
    comp = findComp();
    if (comp && comp.appList && comp.appList.length > 2 && comp.newPageData && comp.newPageData.list_loading === false) break;
    await sleep(150);
  }
  if (!comp) return JSON.stringify({ok:false, error:'组件未就绪'});
  comp.newPageData.contents = [];
  comp.newPageData.searchType = searchType;
  comp.newPageData.searchValue = keyword;
  if (typeof comp.searchTypeChange === 'function') comp.searchTypeChange(searchType);
  try { await comp.getNewVersionData(); } catch (e) { return JSON.stringify({ok:false, error:'查询失败'}); }
  for (let i = 0; i < 60; i++) { if (!comp.newPageData.list_loading) break; await sleep(100); }
  await sleep(400);
  let hits = comp.newPageData.contents || [];
  for (let retry = 0; retry < 2 && !hits.length; retry++) {
    await sleep(500);
    try { await comp.getNewVersionData(); } catch (e) {}
    for (let i = 0; i < 60; i++) { if (!comp.newPageData.list_loading) break; await sleep(100); }
    hits = comp.newPageData.contents || [];
  }
  if (!hits.length) return JSON.stringify({ok:false, error:'无命中'});
  const sessions = [];
  const seen = new Set();
  for (const h of hits.slice(0, 8)) {
    const s = h._source || {};
    const oid = String(s.openid || s.real_open_id || '');
    if (!oid || seen.has(oid)) continue;
    seen.add(oid);
    sessions.push({
      openid: oid,
      appid: String(s.wechatapp_id || ''),
      name: String(s.nickname || ''),
      sid: String(s.chat_session_id || '')
    });
  }
  return JSON.stringify({ok:true, count: sessions.length, sessions: sessions});
})()
"""


def js_search_hits(keyword: str, stype: str) -> str:
    return (JS_SEARCH_HITS.replace("/*KEYWORD*/", json.dumps(keyword, ensure_ascii=False))
            .replace("/*TYPE*/", json.dumps(stype)))


WORKER_TARGET = Path(os.environ.get("APPDATA", "")) / "own-workbench" / "data" / "rejudge_worker_target.json"


async def ensure_worker(port: int) -> cdp.CDP:
    """复用一个 worker 页卡（导航后 target_id 会变，靠保存的 id 复用）。"""
    ws = ""
    tid = ""
    try:
        tid = WORKER_TARGET.read_text(encoding="utf-8").strip()
    except Exception:
        pass
    if tid:
        ws = cdp.find_target_ws(port, tid)
    if not ws:
        # 依次找带标记的 worker（1 被导航后无标记，从2开始）
        for idx in range(1, 9):
            hit = cdp.find_page_target(port, f"wb-worker-{idx}", timeout=2)
            if hit:
                tid, _url, ws = hit
                break
    if not ws:
        raise RuntimeError("未找到可用 worker 页卡")
    WORKER_TARGET.write_text(tid, encoding="utf-8")
    client = cdp.CDP(ws)
    await client._call("Page.addScriptToEvaluateOnNewDocument", {"source": DISABLE_WS_JS})
    cur = ""
    try:
        cur = str(await client.evaluate("location.href") or "")
    except Exception:
        pass
    ready = False
    try:
        ready = await asyncio.wait_for(client.evaluate(READY_JS), timeout=8) is True
    except Exception:
        pass
    if not (ready and "im.xiaokefu.com.cn" in cur):
        await client._call("Page.navigate", {"url": LOGIN_URL})
        deadline = time.time() + 180
        while time.time() < deadline:
            await asyncio.sleep(2)
            try:
                if await asyncio.wait_for(client.evaluate(READY_JS), timeout=6) is True:
                    ready = True
                    break
            except Exception:
                pass
        if not ready:
            raise RuntimeError("worker-1 未在180秒内就绪（可能未登录）")
    return client


async def rejudge_one(client: cdp.CDP, cid: str, facts: dict) -> dict:
    r = {"id": cid, "ok": False, "valid": False, "reason": "", "code": ""}
    # 构造搜索键（与补图一致）：设备号/ICCID/手机号 × 昵称(2)+内容(1) + openid(3)
    zid = (evidence := dict((db.get_claim_candidate(TENANT, cid) or {}).get("evidence") or {})).get("zhima_identity") or {}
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
    r["keys"] = len(keys)
    if not keys:
        r["reason"] = "无搜索键"
        return r
    try:
        payment = facts.get("order_time") or facts.get("paid_at")

        # 1) 依次尝试多个搜索键，拿到所有命中会话的 openid
        sessions = []
        staff_id = ""
        for keyword, stype in keys:
            raw = await client.evaluate(js_search_hits(keyword, stype))
            hit = json.loads(raw) if isinstance(raw, str) else (raw or {})
            if hit.get("ok") and hit.get("sessions"):
                sessions = hit["sessions"]
                r["hit_key"] = f"{stype}:{keyword[:16]}"
                # staff_id 从搜索结果里取（复用一次完整搜索）
                sraw = await client.evaluate(rea.js_search_open(keyword, stype))
                sres = json.loads(sraw) if isinstance(sraw, str) else (sraw or {})
                staff_id = str(sres.get("staff_id") or "")
                break
        if not sessions:
            r["reason"] = "搜索失败:无命中"
            return r
        r["sessions"] = len(sessions)

        # 2) 逐个会话：翻页拉全部历史 → 判定；第一个 valid 就采用
        best = None
        last_verdict = {"code": "no_sessions", "reason": "无可判定会话"}
        any_messages = False
        for sidx, sess in enumerate(sessions):
            oid = str(sess.get("openid") or "")
            appid = str(sess.get("appid") or "")
            if not oid or not appid:
                appid = appid or "506998"
            if not oid:
                continue
            hist_expr = rea.JS_HISTORY_MSG_PAGED.replace(
                "/*OPENID*/", json.dumps(oid)
            ).replace("/*APPID*/", json.dumps(appid))
            hist_raw = await client.evaluate(hist_expr)
            hist = json.loads(hist_raw) if isinstance(hist_raw, str) else (hist_raw or {})
            messages = list(hist.get("messages") or [])
            if messages:
                any_messages = True
            verdict = attribution.judge_attribution(payment, rea._staff_messages(messages), staff_id)
            last_verdict = verdict
            r[f"session_{sidx}"] = f"{len(messages)}条/{verdict.get('code')}"
            if verdict.get("valid"):
                best = (sidx, oid, appid, messages, verdict)
                break  # 第一个有结果的会话就采用，跳过其他
        if not best and not any_messages:
            # 所有会话都没拉到消息（网络问题）→ 不判定，保留候选
            r["reason"] = "翻页未拉到消息，跳过（不误判）"
            return r
        if not best:
            # 所有会话都无有效引导 → 用第一个会话的判定作为原因（超期/无响应等）
            r["valid"] = False
            r["code"] = last_verdict.get("code") or "no_guide_all_sessions"
            r["reason"] = f"所有会话均无有效引导（{last_verdict.get('code')}：{last_verdict.get('reason')}）"[:100]
            db.review_claim_candidate(TENANT, cid, "excluded", ACTOR,
                                      note=f"重判归属无效：{r['reason']}")
            r["ok"] = True
            return r

        sidx, oid, appid, messages, verdict = best
        r["valid"] = True
        r["reason"] = str(verdict.get("reason") or "")[:80]
        r["code"] = verdict.get("code")
        r["adopted_session"] = sidx
        r["openid"] = oid[:16]
        r["msg_count"] = len(messages)

        # 3) 更新库（valid）
        verdict["rejudged_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        verdict["rejudge_method"] = "full_history_paged_multi_session"
        verdict["adopted_session"] = sidx
        # 2026-12-10：必须存采用会话的 openid/appid，否则补图找不到正确会话（多app同设备号会点错）
        verdict["openid"] = str(oid or "")
        verdict["appid"] = str(appid or "")
        evidence = dict((db.get_claim_candidate(TENANT, cid) or {}).get("evidence") or {})
        evidence["attribution"] = verdict
        db.update_claim_candidate_evidence(TENANT, cid, evidence)
        r["ok"] = True
    except Exception as exc:
        r["reason"] = f"{type(exc).__name__}: {exc}"[:100]
    return r


async def reset_worker(client: cdp.CDP) -> None:
    """刷新 worker 页卡，重置搜索组件状态（跑几十条后组件会劣化导致假无命中）。"""
    try:
        await client._call("Page.navigate", {"url": LOGIN_URL})
        deadline = time.time() + 120
        while time.time() < deadline:
            await asyncio.sleep(2)
            try:
                if await asyncio.wait_for(client.evaluate(READY_JS), timeout=6) is True:
                    return
            except Exception:
                pass
    except Exception:
        pass


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0, help="只处理前N条（验证用）")
    ap.add_argument("--port", type=int, default=9223)
    ap.add_argument("--batch", type=int, default=30, help="每N条刷新worker重置组件状态")
    args = ap.parse_args()

    rows = db.list_claim_candidates(TENANT, status="eligible", limit=10000)
    # list_claim_candidates 返回结构需确认；兼容 dict/list
    if isinstance(rows, dict):
        rows = rows.get("items") or rows.get("candidates") or []
    rows = [r for r in rows if str(r.get("status") or "eligible") == "eligible"]
    if args.limit:
        rows = rows[:args.limit]
    print(f"待重判: {len(rows)}", flush=True)

    client = await ensure_worker(args.port)
    t0 = time.time()
    stats = {"valid": 0, "invalid": 0, "error": 0}
    out = []
    consecutive_nohit = 0
    for i, row in enumerate(rows):
        cid = str(row.get("id") or "")
        facts = row.get("facts") or {}
        if isinstance(facts, str):
            try:
                facts = json.loads(facts)
            except Exception:
                facts = {}
        res = await rejudge_one(client, cid, facts)
        # 连续2条无命中才怀疑组件劣化：刷新重试一次（单条可能是真的搜不到）
        if "无命中" in res.get("reason", "") and consecutive_nohit >= 1:
            await reset_worker(client)
            res = await rejudge_one(client, cid, facts)
            consecutive_nohit = 0
        if "无命中" in res.get("reason", ""):
            consecutive_nohit += 1
        else:
            consecutive_nohit = 0
        if res["ok"]:
            stats["valid" if res["valid"] else "invalid"] += 1
        else:
            stats["error"] += 1
        out.append(res)
        print(f"[{i+1}/{len(rows)}] {cid[:16]} 设备{str(facts.get('order_vcode'))[:12]} "
              f"→ valid={res['valid']} code={res['code']} 消息{res.get('msg_count',0)} "
              f"页{res.get('pages',0)} {res['reason'][:40]}", flush=True)
        # 每批刷新 worker，重置搜索组件状态
        if args.batch and (i + 1) % args.batch == 0 and i + 1 < len(rows):
            await reset_worker(client)
            print(f"  -- 已刷新worker（第{i+1}条，组件状态重置）--", flush=True)

    elapsed = time.time() - t0
    print(f"\n完成: 有效{stats['valid']} 无效{stats['invalid']} 错误{stats['error']} "
          f"耗时{elapsed/60:.1f}分钟", flush=True)
    log = Path(os.environ.get("APPDATA", "")) / "own-workbench" / "data" / "rejudge_log.json"
    log.write_text(json.dumps({"elapsed": elapsed, "stats": stats, "items": out},
                              ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"日志: {log}", flush=True)


if __name__ == "__main__":
    asyncio.run(main())
