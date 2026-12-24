"""业绩候选的查询与人工标记（原 claim/engine.py 里仅存的两块）。

扫描 ERP 候选、去重、芝麻补全等能力已随功能清理移除：
自动业绩走星标列表 + 售后推广订单，不需要先建 ERP 候选池。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from .. import db


def list_candidates(
    tenant_id: str,
    status: str = "",
    limit: int = 100,
    include_duplicates: bool = False,
) -> dict[str, Any]:
    return {
        "ok": True,
        "items": db.list_claim_candidates(tenant_id, status, limit, include_duplicates),
        "counts": db.claim_candidate_counts(tenant_id),
        "time": datetime.now().isoformat(timespec="seconds"),
    }


def review_candidate(
    tenant_id: str,
    candidate_id: str,
    status: str,
    actor: str,
    note: str = "",
) -> dict[str, Any]:
    allowed = {"manual_registered", "ignored", "needs_review", "register_failed", "eligible"}
    if status not in allowed:
        return {"ok": False, "error": "不支持的复核状态"}
    item = db.get_claim_candidate(tenant_id, candidate_id)
    if not item:
        return {"ok": False, "error": "候选不存在"}
    updated = db.review_claim_candidate(tenant_id, candidate_id, status, actor, note)
    db.add_audit(
        tenant_id,
        actor,
        "claim.review",
        candidate_id,
        status,
        {"status": status, "note": note},
    )
    return {"ok": True, "item": updated}
