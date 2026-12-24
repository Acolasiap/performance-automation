"""取消星标欠账：入队、查询、续清。

真正的外部取消走 unstar_cdp.py（在已登录的客服页里 fetch starFix）；
原来的 mock IM 连接器已随功能清理移除（它点了什么也不做，只会误导）。
"""
from __future__ import annotations

import os
from datetime import datetime
from typing import Any

from .. import db
from . import unstar_cdp


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def enqueue_after_registration(
    tenant_id: str,
    candidate_id: str,
    order_no: str,
    device_no: str = "",
    actor: str = "",
    openid: str = "",
    app_id: str = "",
    star_color: str = "",
) -> dict[str, Any]:
    """登记成功后入队取消星标欠账。openid/app_id 可稍后补填，不阻断主流程。"""
    sid = db.add_star_pending(
        tenant_id,
        {
            "candidate_id": candidate_id,
            "order_no": order_no,
            "device_no": device_no,
            "openid": openid,
            "app_id": app_id,
            "star_color": star_color,
            "actor": actor,
        },
    )
    db.add_audit(
        tenant_id,
        actor,
        "claim.unstar.enqueue",
        candidate_id,
        "ok",
        {"order_no": order_no, "pending_id": sid, "has_openid": bool(openid)},
    )
    return {"ok": True, "pending_id": sid, "candidate_id": candidate_id, "order_no": order_no}


def list_pending(tenant_id: str, status: str = "", limit: int = 100) -> dict[str, Any]:
    return {
        "ok": True,
        "items": db.list_star_pending(tenant_id, status, limit),
        "counts": db.star_pending_counts(tenant_id),
        "time": _now(),
    }


def retry_all_pending(tenant_id: str, actor: str = "") -> dict[str, Any]:
    """续清所有未完成的星标欠账：复用内嵌客服窗口（CDP），循环清到队列空。

    2026-12-11：原来只调一次 sweep（默认20条），按钮叫"全部"却每次只清20条。
    改为循环直到无进展或队列空；失败项保留，连续两轮无进展即停止避免死循环。
    """
    port = int(os.environ.get("KEFU_CDP_PORT", "9223"))
    total = {"attempted": 0, "removed": 0, "failed": 0, "rounds": 0}
    last = {}
    no_progress = 0
    for _ in range(200):  # 循环清到队列空（20条/轮，200轮=4000条上限防失控）
        r = unstar_cdp.sweep(tenant_id, port=port, no_launch=True)
        last = r
        total["rounds"] += 1
        att, rem = int(r.get("attempted") or 0), int(r.get("removed") or 0)
        total["attempted"] += att
        total["removed"] += rem
        total["failed"] += int(r.get("failed") or 0)
        if not r.get("ok") or r.get("login_required"):
            break
        if rem == 0 and att > 0:
            no_progress += 1
        else:
            no_progress = 0
        if no_progress >= 2:  # 连续两轮0成功=剩下的都失败，停止
            break
        if att == 0:  # 队列空
            break
    result = {**last, **total}
    result["ok"] = bool(last.get("ok", True))
    db.add_audit(
        tenant_id,
        actor or "manual",
        "claim.unstar.retry_all",
        "batch",
        "ok" if result.get("ok") else "failed",
        {k: result.get(k) for k in ("attempted", "removed", "failed", "rounds", "login_required")},
    )
    return result
