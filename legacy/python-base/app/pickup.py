"""捡单：检索「有订购但未标星」的客户并走普通订单导入流程提交业绩。

用户规则（2026-12-06）：
  1. 只检索当前登录客服账号 + 当前月份的客户（芝麻客服「搜索」页高级查询）。
  2. 排除已标星客户（星标巡检会处理，不属于捡单范围）。
  3. 排除已登记过的客户（避免重复提交、浪费查询时间）。
  4. 剩下的设备号交给 import_service.execute() 走完整流程：
     查售后订单(当月/已支付/未申请) → 聊天归属判定(本人引导) → 截图 → 提交。

流程复用导入服务的 job 机制：start_job 立即返回 job_id，前端轮询 status。
"""
from __future__ import annotations

import asyncio
import json
import os
import threading
from pathlib import Path
from datetime import datetime
from typing import Any

from . import cdp, db, import_service, settings

# CDP 查询搜索页：设当前客服 + 当月日期，点立即查询，返回客户 openid/昵称列表。
# 关键字段（实测 2026-12-06）：comp.staff_user_id + comp.start_time/end_time（unix秒），
# 不是 newPageData.kefu_id。查询结果在 comp.newPageData.contents[]._source。
JS_QUERY_SEARCH = r"""(async () => {
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  const app = document.querySelector('#app');
  const st = app && app.__vue__ && app.__vue__.$store;
  if (!st) return JSON.stringify({ok:false, error:'页面未就绪'});
  // 当前登录客服账号
  const uid = String((st.getters || {}).user_id || (st.state.user || {}).user_id || '');
  if (!uid) return JSON.stringify({ok:false, error:'读不到当前登录客服账号'});
  // 搜索页已由 JS_ENSURE_SEARCH_PAGE 切好，但客服页可能被消息/路由切走。
  // 2026-12-07：这里再等 root 出现（最多 15s），别一没有就立即失败。
  let root = document.querySelector('.chat_search');
  for (let i = 0; i < 30 && !root; i++) {
    await sleep(500);
    root = document.querySelector('.chat_search');
    // 页面被切走（会话/已接待）→ 主动切回搜索页
    if (!root && i === 4) {
      const m = document.querySelector('li.search-menu');
      if (m) m.click();
      else location.hash = '#/search?wechatapp_id=506998';
    }
  }
  if (!root) return JSON.stringify({ok:false, error:'搜索页组件未就绪'});
  let comp = root.__vue__;
  if (!comp) {
    for (const e of document.querySelectorAll('*')) {
      if (root.contains(e) && e.__vue__) { comp = e.__vue__; break; }
    }
  }
  if (!comp) return JSON.stringify({ok:false, error:'搜索组件未找到'});
  // 展开更多查询条件（确保客服/日期输入框挂载）
  const more = document.querySelector('.more-search-item-btn');
  if (more && (more.textContent || '').includes('查看更多')) { more.click(); await sleep(400); }
  // 设置：当前客服 + 当月
  const now = new Date(), y = now.getFullYear(), m = now.getMonth();
  const stSec = Math.floor(new Date(y, m, 1).getTime() / 1000);
  const enSec = Math.floor(new Date(y, m + 1, 0, 23, 59, 59).getTime() / 1000);
  comp.staff_user_id = uid;
  comp.start_time = stSec;
  comp.end_time = enSec;
  comp.newPageData.page = 1;
  comp.newPageData.contents = [];
  comp.newPageData.isAlldata = false;
  comp.newPageData.list_loading = false;  // 残留 true 会让 getNewVersionData 直接空转
  try { await comp.getNewVersionData(); } catch (e) {
    return JSON.stringify({ok:false, error:'查询失败:' + String(e).slice(0,150)});
  }
  await sleep(1200);
  // 2026-12-07：放宽翻页——直到「连续 2 页没有新客户」才停，不设固定页数上限。
  // getNewVersionData() 内部是 push 追加，递增 page 即可累积。
  // 用「新 openid」而非 has_more 判停（实测 has_more 不准，后面全是重复/空页）。
  const seenPages = {};
  const countNew = () => {
    let n = 0;
    for (const c of (comp.newPageData.contents || [])) {
      const oid = String((c._source || {}).openid || '');
      if (oid && !seenPages[oid]) { seenPages[oid] = 1; n += 1; }
    }
    return n;
  };
  countNew();  // 第 1 页
  let pages = 1, emptyStreak = 0;
  while (hasMoreSafe()) {
    comp.newPageData.page += 1;
    comp.newPageData.list_loading = false;
    try { await comp.getNewVersionData(); } catch (e) { break; }
    // 2026-12-07：不能固定 sleep(400)——服务端慢时上页请求还没返回，
    // 下一次翻页会并发请求导致数据重复/早停。等 list_loading 真正变 false。
    for (let w = 0; w < 40 && comp.newPageData.list_loading; w++) await sleep(250);
    await sleep(150);
    pages += 1;
    const added = countNew();
    if (added === 0) { emptyStreak += 1; } else { emptyStreak = 0; }
    // 连续 2 页无新客户 → 已经翻到底，停
    if (emptyStreak >= 2) break;
    // 硬上限 100 页(2000条)兜底，防止接口异常导致无限翻页卡死
    if (pages >= 100) break;
  }
  function hasMoreSafe() {
    // 2026-12-07：不能再依赖 has_more —— 实测同一查询有时第3页就返回 false（只抓20条），
    // 有时一直 true（抓1960条）。服务端这个字段不稳定。
    // 只用「连续2页无新客户」判停 + 100页硬上限，避免误停。
    return true;
  }
  const contents = comp.newPageData.contents || [];
  const seen = {}, customers = [];
  for (const c of contents) {
    const s = c._source || {};
    const oid = String(s.openid || '');
    if (!oid || seen[oid]) continue;
    seen[oid] = 1;
    customers.push({
      openid: oid,
      name: String(s.nickname || s.name || ''),
      kefu: String(s.kefu_name || ''),
      ts: Number(s.create_time || 0),
    });
  }
  // 查询完成：切回「已接待」视图，避免搜索页组件状态污染后续导入的会话定位/截图
  try {
    const recv = document.querySelector('li.chat-menu') || document.querySelector('[class*=receive]');
    if (recv) recv.click();
  } catch (e) {}
  return JSON.stringify({ok:true, staff_id:uid, month:`${y}-${String(m+1).padStart(2,'0')}`,
                         total:contents.length, pages, customers});
})()"""

# 读当前星标客户名（receive.list），用于排除已标星
JS_STAR_NAMES = r"""(() => {
  const st = document.querySelector('#app').__vue__.$store;
  const list = (st.state.receive && st.state.receive.list) || [];
  return JSON.stringify(list.map(x => String(x.name || '')));
})()"""


def _cdp_eval(expr: str, timeout: float = 30.0) -> Any:
    """连一个客服页，执行 JS，返回解析后的对象。"""
    ws = cdp.get_page_ws(9223, url_contains="im.xiaokefu.com.cn", timeout=6)
    client = cdp.CDP(ws)
    # timeout 必须透传给内层 _call（默认60s），否则长任务会返回空 dict
    raw = asyncio.run(asyncio.wait_for(client.evaluate(expr, timeout=timeout), timeout=timeout + 5))
    if isinstance(raw, dict) and "error" in raw:
        return raw
    return json.loads(raw) if isinstance(raw, str) else (raw or {})


# 独立 CDP 调用：切到搜索页并等组件就绪。
# 必须和查询分开成两次 evaluate——同一次 evaluate 内「切页+查询」时，
# Vue 路由切换无法在 JS 执行栈中完成渲染，导致查到 0 客户（2026-12-07 实测）。
JS_ENSURE_SEARCH_PAGE = r"""(async () => {
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  const getComp = () => {
    const r = document.querySelector('.chat_search');
    if (!r) return null;
    if (r.__vue__) return r.__vue__;
    const hit = Array.from(r.querySelectorAll('*')).find(e => e.__vue__);
    return hit ? hit.__vue__ : null;
  };
  const ready = () => {
    const c = getComp();
    return c && (c.appList || []).length > 2 && c.newPageData && !c.newPageData.list_loading;
  };
  if (ready()) return JSON.stringify({ok:true, ready:true});

  // 2026-12-07：menu.click() 在 CDP evaluate 内有时不触发 Vue 路由（实测偶发）。
  // 优先直接改 hash，失败再点菜单，最后整页 reload 兜底。
  if (!location.hash.includes('/search')) {
    location.hash = '#/search?wechatapp_id=506998';
    for (let i = 0; i < 40 && !location.hash.includes('/search'); i++) await sleep(200);
    for (let i = 0; i < 40 && !ready(); i++) await sleep(300);
    if (!ready()) {
      const menu = document.querySelector('li.search-menu');
      if (menu) menu.click();
      for (let i = 0; i < 40 && !ready(); i++) await sleep(300);
    }
  }
  if (!ready()) {
    // 带上诊断信息：下次失败能看到卡在哪一步（冷启动时页面可能还没加载完）
    const r = document.querySelector('.chat_search');
    let c = r && r.__vue__;
    if (r && !c) { const hit = Array.from(r.querySelectorAll('*')).find(e => e.__vue__); c = hit && hit.__vue__; }
    const diag = {hash: location.hash, hasRoot: !!r, hasComp: !!c,
                  appList: c && (c.appList||[]).length || 0,
                  loading: !!(c && c.newPageData && c.newPageData.list_loading)};
    // 最后兜底：整页重载后回搜索页
    location.reload();
    return JSON.stringify({ok:false, error:'搜索页未就绪('+JSON.stringify(diag)+')', need_reload:true});
  }
  return JSON.stringify({ok:true, ready:true});
})()"""


def _diag_log(msg: str) -> None:
    """2026-12-07：捡单查询诊断日志（界面偶发失败，需要看 core 实际执行轨迹）。"""
    try:
        import datetime as _dt
        from pathlib import Path as _P
        p = _P(os.getenv("WORKBENCH_DATA_DIR", str(Path(__file__).resolve().parents[2] / "data"))) / "pickup_diag.log"
        with p.open("a", encoding="utf-8") as f:
            f.write(f"{_dt.datetime.now().isoformat(timespec='seconds')} {msg}\n")
    except Exception:
        pass


def query_candidates() -> dict[str, Any]:
    """查询当前客服+当月客户，过滤已标星/已登记，返回可捡单的设备号列表。"""
    _diag_log("query start")
    # 先单独一次 CDP 调用切到搜索页并等就绪（不能和查询合并到同一次 evaluate）
    try:
        ready = _cdp_eval(JS_ENSURE_SEARCH_PAGE, timeout=30)
        _diag_log(f"ensure: {str(ready)[:300]}")
        # 组件状态异常时页面已 reload，等它起来再试（冷启动慢，等 8 秒，最多 2 次）
        import time as _t
        for _retry in range(2):
            if not ready.get("need_reload"):
                break
            _t.sleep(8)
            try:
                ready = _cdp_eval(JS_ENSURE_SEARCH_PAGE, timeout=30)
            except Exception:
                ready = {"ok": False, "need_reload": True, "error": "重载后仍无响应"}
        if not ready.get("ok"):
            return {"ok": False, "error": ready.get("error") or "搜索页未就绪"}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"切换搜索页失败：{type(exc).__name__}: {exc}"}
    # 组件 ready 后仍需给 Vue 一点时间完成搜索参数初始化，否则刚设的 staff/date 会被异步回调覆盖，
    # 导致查到 0 客户（实测：切页后立刻查=0，等 4 秒再查=1020）。
    import time as _time
    _time.sleep(3.5)
    res: dict[str, Any] = {}
    for attempt in range(2):
        try:
            # 翻页最多 100 页、每页 ~0.5-1s，实测 60-90s；40s 会 TimeoutError
            res = _cdp_eval(JS_QUERY_SEARCH, timeout=180) or {}
        except Exception as exc:  # noqa: BLE001
            res = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        _diag_log(f"query attempt{attempt}: ok={res.get('ok')} err={str(res.get('error'))[:150]} keys={list(res.keys())[:6]}")
        if res.get("ok"):
            break
        # 返回空（页面刚 reload / CDP 未就绪）→ 重建搜索页再试一次
        if attempt == 0:
            try:
                _cdp_eval(JS_ENSURE_SEARCH_PAGE, timeout=30)
            except Exception:
                pass
            _time.sleep(3)
    if not res.get("ok"):
        return {"ok": False, "error": res.get("error") or
                f"搜索失败（页面无响应，第{attempt + 1}次）"}

    customers = res.get("customers") or []
    # 2026-12-08：记录客户名样本，用于确认设备号提取规则是否正确
    _diag_log(f"customers={len(customers)} sample={str([c.get('name') for c in customers[:20]])[:500]}")
    # 已标星名字
    try:
        star_names = set(_cdp_eval(JS_STAR_NAMES, timeout=10) or [])
    except Exception:
        star_names = set()
    # 已登记设备号（从候选池取）
    seen_devices: set[str] = set()
    try:
        rows = db.list_claim_candidates("t-demo", limit=10000)
        for r in rows:
            d = str(r.get("device_no") or (r.get("facts") or {}).get("order_phone") or "")
            if d:
                seen_devices.add(d)
    except Exception:
        pass
    # 2026-12-11：候选池被清空后，已提交过的设备会从台账"复活"成新候选，
    # 导致批量提交时售后返回"已存在有效业绩申请"全部失败。
    # 补：从提交台账的成功记录关联候选，把已提交设备也纳入过滤。
    try:
        conn = db.connect()
        reg_rows = conn.execute(
            "SELECT DISTINCT candidate_id FROM claim_registrations "
            "WHERE tenant_id='t-demo' AND status='success' AND target_system='aftersales'"
        ).fetchall()
        conn.close()
        for (cid,) in reg_rows:
            r = db.get_claim_candidate("t-demo", str(cid))
            if r:
                d = str(r.get("device_no") or (r.get("facts") or {}).get("order_phone") or "")
                if d:
                    seen_devices.add(d)
    except Exception:
        pass

    candidates: list[dict[str, Any]] = []
    skipped_star = skipped_registered = skipped_no_device = 0
    # 2026-12-08：客户名常是「标签+设备号」格式（如"月租客户 8800499633"）。
    # 必须用与星标巡检相同的 _name_tokens 逻辑，从名字里提取数字 token 当设备号，
    # 而不是拿整个名字去查单（那样永远查不到）。没有数字 token 的纯昵称才跳过。
    import re as _re
    split_re = _re.compile(r"[\s,，;；/、]+")
    # 2026-12-08：设备号两种格式——纯数字(如56514283) 或 M+数字(如M81536637)。
    # M 前缀是设备号一部分，丢了查不到（实测 M81536637=18单，81536637=0单）。
    token_re = _re.compile(r"[Mm]?\d{5,}")  # 可选 M 前缀 + 至少5位数字

    def _device_tokens(name: str) -> list[str]:
        out: list[str] = []
        for part in split_re.split(name):
            # 先去括号备注：8820713680(已登记换货) → 8820713680
            part = _re.sub(r"[（(].*?[)）]", "", part)
            # token_re 已含可选 M 前缀，会匹配 M81536637 整体
            for m in token_re.finditer(part):
                token = m.group(0)
                # 大写 M 标准化（设备号规范是 M 大写）
                if token[:1].lower() == "m":
                    token = "M" + token[1:]
                if token not in out:
                    out.append(token)
        return out

    for c in customers:
        name = str(c.get("name") or "").strip()
        if not name:
            continue
        devices = _device_tokens(name)
        if not devices:
            skipped_no_device += 1
            continue
        # 一个客户名可能有多个设备号，逐个建候选
        for device in devices:
            if device in star_names:
                skipped_star += 1
                continue
            if device in seen_devices:
                skipped_registered += 1
                continue
            candidates.append({"device": device, "openid": c.get("openid") or "", "kefu": c.get("kefu") or ""})

    _diag_log(f"candidates={len(candidates)} skipped_no_device={skipped_no_device} "
              f"device_sample={str([c['device'] for c in candidates[:20]])[:400]}")
    return {
        "ok": True,
        "staff_id": res.get("staff_id") or "",
        "month": res.get("month") or "",
        "found": len(customers),
        "messages": res.get("total") or 0,
        "pages": res.get("pages") or 0,
        "skipped_starred": skipped_star,
        "skipped_registered": skipped_registered,
        "skipped_no_device": skipped_no_device,
        "candidates": candidates,
    }


# ---- 后台 job（复用导入 job 机制）----
_PICKUP_JOBS: dict[str, dict[str, Any]] = {}
_JOB_LOCK = threading.Lock()


def start_pickup(dry_run: bool = False) -> dict[str, Any]:
    """启动捡单任务，立即返回 job_id；前端轮询 status 看进度。"""
    from uuid import uuid4
    with _JOB_LOCK:
        if any(j.get("status") == "running" for j in _PICKUP_JOBS.values()):
            return {"ok": False, "error": "已有捡单任务正在运行"}
        job_id = "pick-" + datetime.now().strftime("%Y%m%d%H%M%S") + "-" + uuid4().hex[:6]
        _PICKUP_JOBS[job_id] = {
            "job_id": job_id, "status": "running",
            "message": "正在检索当前客服+当月客户…",
            "dry_run": bool(dry_run),
            "query": None, "import_result": None,
            # 实时监视：前端拿到 query 后才显示进度区块
            "checked": 0, "fit": 0, "unfit": 0, "current_device": "", "results": [],
            "started_at": datetime.now().isoformat(timespec="seconds"),
            "finished_at": "",
        }
    threading.Thread(target=_worker, args=(job_id, dry_run), daemon=True,
                     name="pickup-" + job_id).start()
    return {"ok": True, "job_id": job_id}


def _worker(job_id: str, dry_run: bool) -> None:
    with _JOB_LOCK:
        job_started = str((_PICKUP_JOBS.get(job_id) or {}).get("started_at") or "")

    def patch(**kw: Any) -> None:
        with _JOB_LOCK:
            job = _PICKUP_JOBS.get(job_id)
            if job:
                job.update(kw)

    # 查询期间暂停巡检，避免 CDP 页面被巡检线程操作（execute 内部也会暂停/恢复）
    original_paused = bool(settings.load().get("paused"))
    settings.save({"paused": True})
    try:
        query = query_candidates()
        patch(query=query)
        if not query.get("ok"):
            patch(status="failed", message=query.get("error") or "检索失败",
                  finished_at=datetime.now().isoformat(timespec="seconds"))
            return
        devices = [c["device"] for c in query.get("candidates") or []]
        if not devices:
            patch(status="done", message=f"检索到 {query.get('found')} 个客户，均已标星/已登记，无需捡单",
                  finished_at=datetime.now().isoformat(timespec="seconds"))
            return
        # 总数以实际处理的 devices 为准（candidates 可能含重复设备号，提取时一个名多号）
        patch(total=len(devices), message=f"检索到 {len(devices)} 个待捡客户，开始查单提交…")
        # 2026-12-07：实时监视数据。后端逐条累计，前端每 1.5s 轮询即可看到进度。
        live_results: list[dict[str, Any]] = []

        def _get_job_field(key: str) -> Any:
            with _JOB_LOCK:
                job = _PICKUP_JOBS.get(job_id)
                return (job or {}).get(key)

        def _on_progress(event: str, payload: Any) -> None:
            """execute 用 progress(event, payload) 两参调用。"""
            if event == "result" and isinstance(payload, dict):
                device = str(payload.get("device") or "")
                status = str(payload.get("status") or "")
                # 处理中：更新当前设备，不计入已完成
                if status == "处理中":
                    patch(current_device=device)
                elif device and device != "-":
                    # 同一设备可能被重试，覆盖旧记录
                    live_results[:] = [r for r in live_results
                                       if str(r.get("device") or "") != device]
                    live_results.append({"device": device, "status": status,
                                         "reason": str(payload.get("reason") or "")})
                    checked = len(live_results)
                    ok = sum(1 for r in live_results
                             if str(r.get("status") or "") == "已提交"
                             or "预演未提交" in str(r.get("reason") or ""))
                    patch(results=list(live_results), checked=checked,
                          fit=ok, unfit=checked - ok,
                          message=f"查单 {checked}/{len(devices)} · 符合 {ok} · 不符合 {checked - ok}")
            elif event == "fit" and isinstance(payload, dict):
                # 2026-12-08：查到可登记订单→实时累加「符合」
                # 同时以 DB 候选数为权威校准（防止事件丢失导致 fit 恒0）
                n = int(payload.get("count") or 1)
                job_fit = int(_get_job_field("fit") or 0) + n
                try:
                    from . import db as _db
                    rows = _db.list_claim_candidates("t-demo", status="eligible", limit=2000)
                    db_fit = sum(1 for r in rows if str(r.get("status") or "") == "eligible"
                                 and str(r.get("created_at") or "") >= job_started)
                    if db_fit > job_fit:
                        job_fit = db_fit
                except Exception:
                    pass
                _diag_log(f"FIT event device={payload.get('device')} n={n} fit={job_fit}")
                patch(fit=job_fit, unfit=max(0, (int(_get_job_field("checked") or 0)) - job_fit))
            elif event == "results" and isinstance(payload, list):
                # 最终全量结果，覆盖 checked（不覆盖 fit——fit 用 candidate_count 权威口径）
                items = list(payload or [])
                patch(results=items, checked=len(items))

        # 复用普通订单导入全流程（查单→判定→截图→提交）
        result = import_service.execute(
            filename="捡单.txt", content_b64="", dry_run=dry_run,
            devices=devices, order_type=import_service.ORDER_TYPE_NORMAL,
            # 搜索页拿到的 wm-format openid：客服系统认这个格式，
            # zhima_local 查到的 o-format 搜不到会话（捡单截图0的根因）
            openid_map={str(c["device"]): str(c["openid"])
                        for c in (query.get("candidates") or []) if c.get("openid")},
            progress=_on_progress,
        )
        # 2026-12-08：用权威的 candidate_count 覆盖「符合」——预演模式下 eligible
        # 候选不会变成"已提交/预演未提交"，之前按提交状态数导致符合恒为0。
        # candidate_count=查到可登记订单的数量（已含归属判定通过）。
        # 2026-12-13：符合计数改为「判定后归属有效」的候选数——
        # candidate_count只代表查到订单，不含归属判定结果，导致"符合131实为死单"。
        final_fit = 0
        try:
            from . import db as _db
            import json as _json
            rows = _db.list_claim_candidates("t-demo", status="eligible", limit=2000)
            for r in rows:
                if str(r.get("created_at") or "") < job_started:
                    continue
                ev = r.get("evidence") or {}
                if isinstance(ev, str):
                    try: ev = _json.loads(ev)
                    except Exception: ev = {}
                if (ev.get("attribution") or {}).get("valid"):
                    final_fit += 1
        except Exception:
            final_fit = min(len(devices), int(result.get("candidate_count") or 0))
        patch(fit=final_fit,
              unfit=max(0, len(devices) - final_fit),
              checked=len(devices))
        patch(import_result=result,
              status="done" if result.get("ok") else "failed",
              message=result.get("error") or f"捡单完成：提交 {result.get('submitted', 0)} 单",
              finished_at=datetime.now().isoformat(timespec="seconds"))
    except Exception as exc:  # noqa: BLE001
        patch(status="failed", message=f"捡单异常：{type(exc).__name__}: {exc}",
              finished_at=datetime.now().isoformat(timespec="seconds"))
    finally:
        # 恢复巡检到捡单前的状态（execute 内部已恢复过一次，这里确保查询阶段的暂停也撤销）
        try:
            settings.save({"paused": original_paused})
        except Exception:
            pass


def job_status(job_id: str) -> dict[str, Any]:
    with _JOB_LOCK:
        job = _PICKUP_JOBS.get(str(job_id or ""))
        if not job:
            return {"ok": False, "error": "任务不存在或已过期"}
        snap = dict(job)
    # 2026-12-08：「符合」以 DB 本轮候选为准，实时校准（事件机制可能丢fit事件）
    if snap.get("status") == "running" or snap.get("candidates"):
        try:
            from . import db as _db
            started = str(snap.get("started_at") or "")
            rows = _db.list_claim_candidates("t-demo", status="eligible", limit=2000)
            db_fit = sum(1 for r in rows if str(r.get("status") or "") == "eligible"
                         and (not started or str(r.get("created_at") or "") >= started))
            if db_fit > int(snap.get("fit") or 0):
                snap["fit"] = db_fit
                snap["unfit"] = max(0, int(snap.get("checked") or 0) - db_fit)
        except Exception:
            pass
    return {"ok": True, **snap}
