"""待提交业绩处理：补截图 / 批量提交。

2026-12-08：捡单「仅预演」时只建 eligible 候选不截图，导致这些候选
无法提交（提交强制要截图证据）。本模块复用 run_evidence_auto 的截图流程
给指定候选补截图，再走 registration.submit_registration 真实提交。

流程分两步（用户确认后）：
  1. 只补截图：backfill(candidate_ids, dry_run=True)  → 截图落库，不提交
  2. 补截图并提交：submit(candidate_ids) → 先补截图（有则跳过），再逐条提交
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from . import db

TENANT = "t-demo"


def _current_month() -> tuple[int, int]:
    n = datetime.now()
    return n.year, n.month

# 后台 job（与 pickup 同样的内存快照模式）
_JOBS: dict[str, dict[str, Any]] = {}
_LOCK = threading.Lock()


def _thumb(relative: str) -> str:
    """截图缩略图 base64（供行内「预览」）。"""
    if not relative:
        return ""
    try:
        import base64
        import io
        from PIL import Image
        from .claim.screenshots import screenshot_path
        img = Image.open(screenshot_path(relative))
        img.thumbnail((480, 480))
        buf = io.BytesIO()
        img.convert("RGB").save(buf, format="JPEG", quality=72)
        return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
    except (OSError, ValueError):
        return ""


def list_pending(tenant_id: str = TENANT, all_months: bool = False,
                 include_starred: bool = False,
                 submittable_only: bool = True) -> dict[str, Any]:
    """列出 eligible 候选，默认只当前月付款、且排除星标巡检候选（处理捡单只看正常捡单/导入的）。

    2026-12-13：submittable_only 默认开启——只保留「真正能提交」的候选，
    过滤掉归属无效/售后已申请/补差升级按普通订单等死单，避免弹窗误导。
    """
    rows = db.list_claim_candidates(tenant_id, status="eligible", limit=2000)
    cur_y, cur_m = _current_month()
    # —— 可提交性预过滤（不查截图：缺截图的活单要保留以便补图）——
    if submittable_only:
        from concurrent.futures import ThreadPoolExecutor
        from .claim.registration import _active_claims
        from .connectors.aftersales import AftersalesConnector
        from .connectors.config import load_connector_config

        def _local_ok(cand: dict[str, Any]) -> bool:
            ev = cand.get("evidence") or {}
            facts0 = cand.get("facts") or {}
            attr = ev.get("attribution") or {}
            # 归属判定无效/缺失 → 死单
            if not attr.get("valid"):
                return False
            # 2026-12-14：run()阶段已判定的拦截（非本人/无新来信/无引导/无支付卡）→ 死单
            if ev.get("block_reason"):
                return False
            # 补差升级/订购套餐收款却按普通订单 → 死单
            if ev.get("chat_payment_type") == "custom_collection" and "自定义" not in str(
                    facts0.get("source_label") or ""):
                return False
            # 2026-12-14：余额支付 → 售后硬拒绝，弹窗不显示。
            # 判据：aftersales_order.payMethodStr/payMethod 或 facts.pay_method。
            ao = ev.get("aftersales_order") or {}
            pay_val = str(ao.get("payMethodStr") or facts0.get("pay_method") or "")
            if "余额支付" in pay_val or str(ao.get("payMethod") or "") == "余额支付":
                return False
            return True

        rows = [c for c in rows if _local_ok(c)]
        # 售后已申请判断（并发查，登录失效时 fail-open 不误杀）
        after = AftersalesConnector(load_connector_config().get("aftersales"))
        auth_ok = bool(after.authenticate().get("ok"))
        if auth_ok and rows:
            def _no_active_claim(cand: dict[str, Any]) -> bool:
                facts0 = cand.get("facts") or {}
                ono = str(facts0.get("order_no") or cand.get("order_no") or "")
                if not ono:
                    return True
                try:
                    return not _active_claims(after.query_registration_state(ono))
                except Exception:
                    return True  # 查询失败 fail-open，保留候选
            with ThreadPoolExecutor(max_workers=16) as ex:
                alive = list(ex.map(_no_active_claim, rows))
            rows = [c for c, ok in zip(rows, alive) if ok]
    items = []
    for cand in rows:
        facts0 = cand.get("facts") or {}
        paid = str(facts0.get("order_time") or facts0.get("paid_at") or "")
        if not all_months:
            # 只保留当前年月付款的订单；无付款时间的候选也排除（无法确定月份）
            if not (paid.startswith(f"{cur_y:04d}-{cur_m:02d}")):
                continue
        evidence = cand.get("evidence") or {}
        # 2026-12-09：排除星标巡检建的候选（evidence.star）——处理捡单只处理正常捡单/导入的。
        # 星标巡检候选本就是星标客户，会出现在「处理捡单」里造成困惑。
        if not include_starred and evidence.get("star"):
            continue
        shots = evidence.get("screenshots") or []
        facts = cand.get("facts") or {}
        attr = evidence.get("attribution") or {}
        thumb_list = [{"label": str(s.get("label") or f"截图 {i+1}"),
                       "thumb": _thumb(str(s.get("file") or ""))}
                      for i, s in enumerate(shots)]
        items.append({
            "candidate_id": cand.get("id"),
            "order_no": cand.get("order_no") or facts.get("order_no") or "",
            "device_no": cand.get("device_no") or facts.get("order_vcode") or "",
            "customer": facts.get("order_phone") or cand.get("device_no") or "",
            "meal": facts.get("meal_name") or "",
            "amount": facts.get("order_amount"),
            "paid_at": facts.get("order_time") or "",
            "created_at": cand.get("created_at") or "",
            "has_shots": bool(shots),
            "shots": len(shots),
            "shot_list": thumb_list,
            "attribution": str(attr.get("reason") or ""),
        })
    return {"ok": True, "items": items, "total": len(items),
            "with_shots": sum(1 for x in items if x["has_shots"])}


def _build_args(candidate_ids: list[str], dry_run: bool) -> argparse.Namespace:
    """构造 run_evidence_auto.run() 需要的 args（等价于命令行参数）。"""
    ap = argparse.ArgumentParser()
    ap.add_argument("--attach", action="store_true")
    ap.add_argument("--starred", action="store_true")
    ap.add_argument("--no-order-panel", action="store_true")
    ap.add_argument("--star-name", default="")
    ap.add_argument("--star-timeout", type=int, default=25)
    ap.add_argument("--round-budget", type=int, default=480)
    ap.add_argument("--star-color", default="")
    ap.add_argument("--from-date", default="")
    ap.add_argument("--to-date", default="")
    ap.add_argument("--force-order", default="")
    ap.add_argument("--candidate-ids", default="")
    ap.add_argument("--port", type=int, default=9223)
    ap.add_argument("--single-page", dest="single_page", action="store_true", default=None)
    ap.add_argument("--multi-page", dest="single_page", action="store_false")
    ap.add_argument("--worker-window", action="store_true")
    ap.add_argument("--worker-index", type=int, default=1)
    ap.add_argument("--profile", default="")
    ap.add_argument("--no-launch", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--reuse", action="store_true")
    ap.add_argument("--shots-only", action="store_true")
    ap.add_argument("--limit", type=int, default=2000)
    ap.add_argument("--recent-minutes", type=int, default=0)
    ap.add_argument("--any-month", action="store_true")
    ap.add_argument("--label", default="聊天记录")
    ap.add_argument("--wait-login", type=int, default=0)
    args = ap.parse_args([])
    args.attach = True          # 接管已登录客服窗口，不新起浏览器
    args.no_launch = True
    args.candidate_ids = ",".join(candidate_ids)
    args.dry_run = dry_run
    args.reuse = False          # 2026-12-08：补截图必须强制重抓，否则已有旧截图会跳过（截错单无法纠正）
    args.shots_only = True      # 2026-12-09：补图快速模式——跳过归属判定重算/多会话消息遍历，只截图
    args.month_only = False     # 历史候选不受当月限制
    args.any_month = True
    # 2026-12-08：limit 必须足够大，否则 list_claim_candidates 只取前N个（按时间倒序），
    # 目标候选不在前N个时经 candidate_ids 过滤后 rows 为空 → 截图0且无skipped。
    args.limit = 5000
    args.label = "聊天记录"
    return args


def _run_backfill(candidate_ids: list[str], dry_run: bool, job_id: str) -> None:
    """后台线程：复用 run_evidence_auto.run() 给指定候选补截图。"""
    def patch(**kw: Any) -> None:
        with _LOCK:
            job = _JOBS.get(job_id)
            if job:
                job.update(kw)

    started = datetime.now()
    try:
        patch(status="running", message="正在补截图…", started_at=started.isoformat(timespec="seconds"))
        # run_evidence_auto 在 scripts/ 下，需要把 scripts 目录加入 sys.path
        scripts_dir = str(Path(__file__).resolve().parents[1] / "scripts")
        if scripts_dir not in sys.path:
            sys.path.insert(0, scripts_dir)

        def progress(payload: dict[str, Any]) -> None:
            ev = str(payload.get("event") or "")
            if ev == "candidate_start":
                patch(current_device=str(payload.get("candidate") or ""))

        # 2026-12-09 提速：6 worker 并行。把候选拆N组，各用独立隐藏页卡
        # (wb-worker-1..6)，与星标巡检同一套已验证机制。单组≤1时退化为单 worker。
        import run_evidence_auto as ev  # noqa: PLC0415
        # 2026-12-11：实测CDP端口9223不支持多worker并发——8页卡同时连全报
        # "WebSocket rejected HTTP 500"，0成功；单worker反而3条全成功且耗时相近(1.5分钟)。
        # 搜索锁无效（连接在更早就被拒），故补图固定单worker串行。
        n_workers = 1
        groups: list[list[str]] = [[] for _ in range(n_workers)]
        for i, cid in enumerate(candidate_ids):
            groups[i % n_workers].append(cid)

        def run_group(gids: list[str], widx: int) -> dict[str, Any]:
            a = _build_args(gids, dry_run)
            a.progress_cb = progress
            a.worker_window = True
            a.worker_index = widx
            # 2026-12-12：补图必须与巡检/导入互斥ROUND_LOCK，否则三方同时操作CDP→导入卡51。
            from app import auto_service
            _runner = auto_service._load_runner()
            waited = 0
            while not _runner.ROUND_LOCK.acquire(blocking=False):
                if waited % 5 == 0:
                    patch(message=f"等待其他任务（巡检/导入）结束… {waited}s")
                time.sleep(1)
                waited += 1
            try:
                return asyncio.run(ev.run(a))
            finally:
                _runner.ROUND_LOCK.release()

        if n_workers == 1:
            report = run_group(groups[0], 1)
        else:
            from concurrent.futures import ThreadPoolExecutor
            with ThreadPoolExecutor(max_workers=n_workers) as pool:
                futs = [pool.submit(run_group, groups[i], i + 1) for i in range(n_workers)]
                reports = [f.result() for f in futs]
            # 合并两组 report
            report = dict(reports[0])
            for key in ("candidates", "screenshotted", "submitted", "previewed", "matched"):
                report[key] = sum(int(r.get(key) or 0) for r in reports)
            for key in ("skipped", "errors", "card_switch"):
                report[key] = [x for r in reports for x in (r.get(key) or [])]
            report["workers"] = n_workers
            report["worker_reports"] = [{"worker": i + 1, "candidates": r.get("candidates"),
                                          "screenshotted": r.get("screenshotted"),
                                          "errors": r.get("errors")} for i, r in enumerate(reports)]
        elapsed = (datetime.now() - started).total_seconds()

        # 2026-12-08：report 落盘，便于诊断「截图0」；2026-12-09：加耗时
        try:
            diag_dir = Path(os.environ.get("APPDATA", "")) / "own-workbench" / "data"
            diag_dir.mkdir(parents=True, exist_ok=True)
            with open(diag_dir / "backfill_last_report.json", "w", encoding="utf-8") as _f:
                json.dump({"job_id": job_id, "candidate_ids": candidate_ids,
                           "started_at": started.isoformat(timespec="seconds"),
                           "elapsed_seconds": round(elapsed, 1),
                           "report": report},
                          _f, ensure_ascii=False, indent=2, default=str)
        except (OSError, ValueError):
            pass
        skipped = report.get("skipped") or []
        mins = elapsed / 60
        base = (f"补截图完成：截图 {report.get('screenshotted', 0)} / 提交 {report.get('submitted', 0)}"
                f" / 候选 {report.get('candidates', 0)} / 耗时 {mins:.1f} 分钟")
        # 2026-12-08：跳过原因直接显示，便于定位「截图0」（如订单面板没匹配到目标单）
        if skipped:
            why = "; ".join(f"{s.get('device') or s.get('candidate', '')[:8]}:{s.get('reason', '')}"
                            for s in skipped[:3])
            base += f" · 跳过{len(skipped)}条（{why}）"
        patch(status="done", message=base, report=report,
              finished_at=datetime.now().isoformat(timespec="seconds"))
    except Exception as exc:  # noqa: BLE001
        el = (datetime.now() - started).total_seconds() / 60
        patch(status="failed", message=f"补截图失败（耗时 {el:.1f} 分钟）：{type(exc).__name__}: {exc}",
              error=f"{type(exc).__name__}: {exc}",
              finished_at=datetime.now().isoformat(timespec="seconds"))


def start_backfill(candidate_ids: list[str], dry_run: bool = True) -> dict[str, Any]:
    """启动补截图后台任务。dry_run=True 只补图不提交。"""
    ids = [str(x).strip() for x in (candidate_ids or []) if str(x).strip()]
    if not ids:
        return {"ok": False, "error": "没有选中候选"}
    job_id = "pend-" + datetime.now().strftime("%Y%m%d%H%M%S") + "-" + str(len(ids))
    with _LOCK:
        _JOBS[job_id] = {
            "job_id": job_id, "status": "running", "message": "准备补截图…",
            "total": len(ids), "current_device": "", "dry_run": bool(dry_run),
            "started_at": datetime.now().isoformat(timespec="seconds"),
        }
    threading.Thread(target=_run_backfill, args=(ids, bool(dry_run), job_id), daemon=True).start()
    return {"ok": True, "job_id": job_id, "total": len(ids)}


def job_status(job_id: str) -> dict[str, Any]:
    with _LOCK:
        job = _JOBS.get(str(job_id or ""))
        if not job:
            return {"ok": False, "error": "任务不存在或已过期"}
        return {"ok": True, **dict(job)}


def submit_selected(candidate_ids: list[str], actor: str = "") -> dict[str, Any]:
    """对已补截图的候选逐条真实提交（同步，单条快）。"""
    from .claim.registration import submit_registration

    ids = [str(x).strip() for x in (candidate_ids or []) if str(x).strip()]
    results = []
    for cid in ids:
        cand = db.get_claim_candidate(TENANT, cid)
        if not cand:
            results.append({"candidate_id": cid, "ok": False, "error": "候选不存在"})
            continue
        evidence = cand.get("evidence") or {}
        shots = evidence.get("screenshots") or []
        if not shots:
            results.append({"candidate_id": cid, "ok": False, "error": "缺截图，先补截图"})
            continue
        # 2026-12-13：归属判定闸门——valid=False（如无人工客服响应）不许提交，
        # 否则批量提交会把不合格业绩错误登记。补图shots_only不重判，这里必须兜底。
        attr = evidence.get("attribution") or {}
        if not attr.get("valid"):  # fail-closed：无归属判定也拦
            results.append({"candidate_id": cid, "ok": False,
                            "error": f"归属判定无效，不提交：{str(attr.get('reason') or '无归属判定记录')[:40]}"})
            continue
        # 2026-12-13：聊天是补差升级/订购套餐收款链接=自定义收款，不能按普通订单登记
        src = str((cand.get("facts") or {}).get("source_label") or "")
        if evidence.get("chat_payment_type") == "custom_collection" and "自定义" not in src:
            results.append({"candidate_id": cid, "ok": False,
                            "error": "聊天为补差升级/订购套餐收款，属自定义收款，不按普通订单提交"})
            continue
        try:
            res = submit_registration(TENANT, cid, actor or "manual", True, False)
            results.append({"candidate_id": cid, "ok": bool(res.get("ok")),
                            "error": res.get("error") or "",
                            "order_no": cand.get("order_no") or ""})
        except Exception as exc:  # noqa: BLE001
            results.append({"candidate_id": cid, "ok": False,
                            "error": f"{type(exc).__name__}: {exc}"})
    ok_n = sum(1 for r in results if r.get("ok"))
    return {"ok": True, "submitted": ok_n, "failed": len(results) - ok_n, "results": results}
