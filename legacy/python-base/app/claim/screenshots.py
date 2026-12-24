from __future__ import annotations

import hashlib
import io
import re
import secrets
from datetime import datetime
from pathlib import Path
from typing import Any

from PIL import Image

from .. import db

SCREENSHOT_DIR = db.DATA_DIR / "claim_screenshots"
MAX_UPLOAD_BYTES = 15 * 1024 * 1024


def trim_blank(raw: bytes, pad: int = 16, skip_top: int = 48) -> bytes:
    """裁掉截图四周（特别是右侧）的大片空白，让凭证内容占满画面。

    外部浏览器模式下客服页面是窄布局，整页截图会留下大片白边、字看起来很小。
    这里按内容包围盒裁剪，跳过顶部信息条（它横跨整宽，会把裁剪范围撑满）。
    """
    try:
        im = Image.open(io.BytesIO(raw)).convert("RGB")
    except Exception:
        return raw
    w, h = im.size
    if h <= skip_top + 40:
        return raw
    body = im.crop((0, skip_top, w, h))
    bg = body.getpixel((w - 5, body.size[1] // 2))
    diff = ImageChops.difference(body, Image.new("RGB", body.size, bg)).convert("L")
    box = diff.point(lambda v: 255 if v > 8 else 0).getbbox()
    if not box:
        return raw
    left = max(0, box[0] - pad)
    right = min(w, box[2] + pad)
    bottom = min(h, box[3] + skip_top + pad)
    if right - left < 200 or bottom < 200:
        return raw
    out = im.crop((left, 0, right, bottom))
    buf = io.BytesIO()
    out.save(buf, format="PNG")
    return buf.getvalue()


def looks_like_page_capture(raw: bytes, expect_ratio: float = 1920 / 996) -> tuple[bool, str]:
    """粗判截图是「客服页面」还是「整屏桌面」。

    CDP 只截 webContents，正常一定是 1920×996 或 1904×1022 这类宽屏比例；
    整屏桌面（含任务栏）通常是 16:9（1.78），明显更方。比例不在合理区间就拒收，
    避免把带桌面/其他软件的图当成业绩凭证提交。
    """
    try:
        im = Image.open(io.BytesIO(raw))
        w, h = im.size
    except Exception:
        return True, ""
    if not w or not h:
        return True, ""
    ratio = w / h
    if not (abs(ratio - expect_ratio) <= 0.08 or 1.85 <= ratio <= 2.05):
        return False, f"截图 {w}×{h}（比例 {ratio:.2f}）不像客服页面，疑似截到桌面，已拦下"
    # 2026-12-10：空页面检测。「暂无数据」白屏宽高比正常但聊天区几乎全白，
    # 曾导致 80606350 空白截图被当证据提交。只查右侧聊天区(x>25%)，近白>92% 拒收。
    try:
        rgb = im.convert("RGB")
        crop = rgb.crop((int(w * 0.25), 0, w, h)).resize((160, 84))
        px = list(crop.getdata())
        near_white = sum(1 for r, g, b in px if r > 244 and g > 244 and b > 244)
        ratio_w = near_white / len(px)
        if ratio_w > 0.92:
            return False, f"聊天区近乎全白（{ratio_w:.0%}），疑似「暂无数据」空页面，已拦下"
    except Exception:
        pass
    return True, ""


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _safe(value: Any, fallback: str = "item") -> str:
    text = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(value or "")).strip("_")
    return text[:64] or fallback


def screenshot_path(relative: str) -> Path:
    clean = Path(str(relative or ""))
    if clean.is_absolute() or ".." in clean.parts:
        raise ValueError("非法截图路径")
    return SCREENSHOT_DIR / clean


def _attach(
    tenant_id: str,
    candidate_id: str,
    actor: str,
    source: str,
    label: str,
    relative_name: str,
    raw: bytes,
) -> dict[str, Any]:
    candidate = db.get_claim_candidate(tenant_id, candidate_id)
    if not candidate:
        return {"ok": False, "error": "候选不存在"}
    evidence = dict(candidate.get("evidence") or {})
    screenshots = list(evidence.get("screenshots") or [])
    item = {
        "id": "shot-" + secrets.token_hex(8),
        "label": str(label or f"截图 {len(screenshots) + 1}"),
        "source": source,
        "file": relative_name,
        "mime": "image/png",
        "size": len(raw),
        "sha256": hashlib.sha256(raw).hexdigest(),
        "created_at": _now(),
        "created_by": actor,
    }
    screenshots.append(item)
    evidence["screenshots"] = screenshots
    db.update_claim_candidate_evidence(tenant_id, candidate_id, evidence)
    db.add_audit(
        tenant_id,
        actor,
        "claim.screenshot.add",
        candidate_id,
        "ok",
        {"id": item["id"], "source": source, "file": relative_name, "sha256": item["sha256"]},
    )
    return {"ok": True, "screenshot": item, "count": len(screenshots)}


def save_upload(
    tenant_id: str,
    candidate_id: str,
    actor: str,
    filename: str,
    content: bytes,
    label: str = "",
) -> dict[str, Any]:
    if not content:
        return {"ok": False, "error": "截图内容为空"}
    if len(content) > MAX_UPLOAD_BYTES:
        return {"ok": False, "error": "截图超过 15MB 限制"}
    try:
        image = Image.open(io.BytesIO(content))
        image.verify()
        image = Image.open(io.BytesIO(content)).convert("RGB")
    except Exception as exc:
        return {"ok": False, "error": f"图片格式无效：{type(exc).__name__}"}
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    raw = buffer.getvalue()
    SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)
    relative = f"{_safe(candidate_id)}/{_safe(_now())}-{secrets.token_hex(4)}.png"
    path = SCREENSHOT_DIR / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(raw)
    source = f"upload:{_safe(filename, 'screenshot.png')}"
    return _attach(tenant_id, candidate_id, actor, source, label, relative, raw)


def list_screenshots(tenant_id: str, candidate_id: str) -> dict[str, Any]:
    candidate = db.get_claim_candidate(tenant_id, candidate_id)
    if not candidate:
        return {"ok": False, "error": "候选不存在"}
    evidence = candidate.get("evidence") or {}
    return {"ok": True, "items": list(evidence.get("screenshots") or [])}
