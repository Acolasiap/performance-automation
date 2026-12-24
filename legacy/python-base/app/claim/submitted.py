"""已提交业绩的列表与截图预览。

列表以 claim_registrations 的 success 记录为准（真实写入售后的那些），
按候选去重后分页；截图缩略图在返回时实时生成，点开再看原图。
"""
from __future__ import annotations

import base64
import io
from typing import Any

from .. import db
from .screenshots import screenshot_path

THUMB_MAX = 480


def _thumb_b64(relative: str) -> str:
    if not relative:
        return ""
    try:
        from PIL import Image

        image = Image.open(screenshot_path(relative))
        image.thumbnail((THUMB_MAX, THUMB_MAX))
        buffer = io.BytesIO()
        image.convert("RGB").save(buffer, format="JPEG", quality=72)
        return "data:image/jpeg;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")
    except (OSError, ValueError):
        return ""


def list_submitted(
    tenant_id: str, page: int = 1, page_size: int = 10, operator: str = "", source: str = "",
    date_mode: str = "", date_from: str = "", date_to: str = "",
) -> dict[str, Any]:
    data = db.list_submitted_performances(tenant_id, page, page_size,
                                          operator=operator, source=source,
                                          date_mode=date_mode, date_from=date_from, date_to=date_to)
    items: list[dict[str, Any]] = []
    for cand in data["items"]:
        facts = cand.get("facts") or {}
        evidence = cand.get("evidence") or {}
        shots = []
        for index, shot in enumerate(evidence.get("screenshots") or []):
            shots.append({
                "index": index,
                "label": str(shot.get("label") or f"截图 {index + 1}"),
                "thumb": _thumb_b64(str(shot.get("file") or "")),
            })
        items.append({
            "candidate_id": cand.get("id"),
            "order_no": cand.get("order_no") or facts.get("order_no") or "",
            "device_no": cand.get("device_no") or facts.get("order_vcode") or "",
            "customer": facts.get("order_phone") or cand.get("device_no") or "",
            "meal": facts.get("meal_name") or "",
            "amount": facts.get("order_amount"),
            "paid_at": facts.get("order_time") or "",
            "submitted_at": cand.get("submitted_at") or "",
            "operator": cand.get("operator") or "",
            "shots": shots,
        })
    return {
        "ok": True,
        "items": items,
        "total": data["total"],
        "page": data["page"],
        "page_size": data["page_size"],
        "pages": data["pages"],
    }


def list_failed(
    tenant_id: str, page: int = 1, page_size: int = 10, operator: str = "",
    date_mode: str = "", date_from: str = "", date_to: str = "",
) -> dict[str, Any]:
    """提交失败的业绩（与「已提交业绩」同一套展示字段，外加失败原因与尝试次数）。"""
    data = db.list_failed_performances(tenant_id, page, page_size, operator=operator,
                                       date_mode=date_mode, date_from=date_from, date_to=date_to)
    items: list[dict[str, Any]] = []
    for cand in data["items"]:
        facts = cand.get("facts") or {}
        evidence = cand.get("evidence") or {}
        shots = []
        for index, shot in enumerate(evidence.get("screenshots") or []):
            shots.append({
                "index": index,
                "label": str(shot.get("label") or f"截图 {index + 1}"),
                "thumb": _thumb_b64(str(shot.get("file") or "")),
            })
        items.append({
            "candidate_id": cand.get("id"),
            "order_no": cand.get("order_no") or facts.get("order_no") or "",
            "device_no": cand.get("device_no") or facts.get("order_vcode") or "",
            "customer": facts.get("order_phone") or cand.get("device_no") or "",
            "meal": facts.get("meal_name") or "",
            "amount": facts.get("order_amount"),
            "paid_at": facts.get("order_time") or "",
            "failed_at": cand.get("failed_at") or "",
            "error": cand.get("error") or "",
            "attempts": cand.get("attempts") or 1,
            "operator": cand.get("operator") or "",
            "shots": shots,
        })
    return {
        "ok": True,
        "items": items,
        "total": data["total"],
        "page": data["page"],
        "page_size": data["page_size"],
        "pages": data["pages"],
    }


def get_screenshot(tenant_id: str, candidate_id: str, index: int) -> dict[str, Any]:
    candidate = db.get_claim_candidate(tenant_id, candidate_id)
    if not candidate:
        return {"ok": False, "error": "候选不存在"}
    shots = (candidate.get("evidence") or {}).get("screenshots") or []
    if index < 0 or index >= len(shots):
        return {"ok": False, "error": "截图不存在"}
    shot = shots[index]
    try:
        raw = screenshot_path(str(shot.get("file") or "")).read_bytes()
    except (OSError, ValueError) as exc:
        return {"ok": False, "error": f"读取截图失败：{type(exc).__name__}"}
    return {
        "ok": True,
        "label": str(shot.get("label") or ""),
        "image": "data:image/png;base64," + base64.b64encode(raw).decode("ascii"),
    }


def list_preview(
    tenant_id: str, page: int = 1, page_size: int = 10, operator: str = "",
) -> dict[str, Any]:
    """仅预演的候选列表（未提交订单 + 截图），字段与已提交一致，时间改用 preview_at。"""
    data = db.list_preview_performances(tenant_id, page, page_size, operator=operator)
    items: list[dict[str, Any]] = []
    for cand in data["items"]:
        facts = cand.get("facts") or {}
        evidence = cand.get("evidence") or {}
        shots = []
        for index, shot in enumerate(evidence.get("screenshots") or []):
            shots.append({
                "index": index,
                "label": str(shot.get("label") or f"截图 {index + 1}"),
                "thumb": _thumb_b64(str(shot.get("file") or "")),
            })
        items.append({
            "candidate_id": cand.get("id"),
            "order_no": cand.get("order_no") or facts.get("order_no") or "",
            "device_no": cand.get("device_no") or facts.get("order_vcode") or "",
            "customer": facts.get("order_phone") or cand.get("device_no") or "",
            "meal": facts.get("meal_name") or "",
            "amount": facts.get("order_amount"),
            "paid_at": facts.get("order_time") or "",
            "preview_at": cand.get("preview_at") or "",
            "operator": cand.get("preview_by") or "",
            "shots": shots,
        })
    return {
        "ok": True,
        "items": items,
        "total": data["total"],
        "page": data["page"],
        "page_size": data["page_size"],
        "pages": data["pages"],
    }
