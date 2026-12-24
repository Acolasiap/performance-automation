from __future__ import annotations

import base64
from datetime import datetime
from typing import Any

from .. import db
from ..connectors import AftersalesConnector, load_connector_config
from .screenshots import screenshot_path
from .unstar import enqueue_after_registration


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _text(value: Any) -> str:
    return str(value or "").strip()


def _infer_custom_recharge_type(
    candidate: dict[str, Any],
    item: dict[str, Any],
    evidence: dict[str, Any],
) -> str:
    """自定义收款单的「升档 / 续费」判定（售后必填 customCollectionRechargeType）。

    用户 2026-12-05 确认的识别规则：收款链接文本含「补差升级」=升档，
    含「订购套餐」=续费。优先用已落库的聊天/截图文本，其次用订单自带字段；
    普通推广单不返回（售后只对自定义收款强制该项）。
    """
    source_label = _text(item.get("sourceLabel") or item.get("sourceChannel"))
    if "自定义收款" not in source_label:
        return ""

    # 显式指定优先（facts/evidence 里可手动写入 custom_recharge_type）
    explicit = _text((candidate.get("facts") or {}).get("custom_recharge_type")
                     or evidence.get("custom_recharge_type"))
    if explicit in ("升档", "续费"):
        return explicit

    # 汇总可能含收款链接文案的文本：候选 facts + 证据里的聊天字段
    texts: list[str] = [str(candidate.get("facts") or {})]
    for key in ("messages", "chat", "chat_text", "last_message", "note"):
        value = evidence.get(key)
        if value:
            texts.append(str(value))
    for shot in evidence.get("screenshots") or []:
        if isinstance(shot, dict):
            texts.append(_text(shot.get("label")) + " " + _text(shot.get("ocr_text")))
    blob = " ".join(texts)

    if "补差升级" in blob or "补差" in blob and "升级" in blob:
        return "升档"
    if "订购套餐" in blob or "购买套餐" in blob or "订购" in blob:
        return "续费"

    # 兜底：订单自带 rechargeType（自定义收款单一般标「续费」）
    recharge = _text(item.get("rechargeType") or (candidate.get("facts") or {}).get("recharge_type"))
    if "升档" in recharge or "升级" in recharge:
        return "升档"
    if "续费" in recharge or "续订" in recharge:
        return "续费"
    return "续费"  # 自定义收款必须给值，默认按续费，避免再次报「请选择升档或续费」


def _order_payload(item: dict[str, Any]) -> dict[str, Any]:
    keys = [
        "deviceNo", "orderNo", "merchantOrderNo", "customerName", "productName",
        "rechargeType", "vipPrice", "servicePrice", "orderAmount", "orderStatus",
        "payMethod", "billType", "billTypeText", "ownerStaffName", "paidAt",
        "isRefunded", "refundStatus", "sourceChannel", "sourceType", "sourceLabel",
        "agentName", "carrierName", "supplierName", "cardLabel", "cardBatch",
    ]
    return {key: item.get(key, "" if key not in {"vipPrice", "servicePrice", "orderAmount"} else 0) for key in keys}


def _screenshot_files(evidence: dict[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    all_files: list[dict[str, Any]] = []
    payment: list[dict[str, Any]] = []
    chat: list[dict[str, Any]] = []
    for shot in evidence.get("screenshots") or []:
        relative = str(shot.get("file") or "")
        if not relative:
            continue
        try:
            raw = screenshot_path(relative).read_bytes()
        except (OSError, ValueError):
            continue
        label = _text(shot.get("label"))
        file_item = {
            "fileName": relative.split("/")[-1],
            "fileExt": ".png",
            "fileSize": f"{max(1, round(len(raw) / 1024))}KB",
            "previewUrl": "data:image/png;base64," + base64.b64encode(raw).decode("ascii"),
            "ocrPreviewUrl": None,
        }
        all_files.append(file_item)
        # 单张综合截图（聊天记录 + 充值订单支付详情同框）同时充当两类证据
        if "综合" in label or ("聊天" in label and ("支付" in label or "账单" in label)):
            payment.append(file_item)
            chat.append(file_item)
        elif "支付" in label or "账单" in label or "payment" in label.lower():
            payment.append(file_item)
        else:
            chat.append(file_item)
    if not payment and len(all_files) >= 2:
        payment, chat = all_files[:1], all_files[1:]
    return all_files, payment, chat


def _active_claims(state: dict[str, Any]) -> list[dict[str, Any]]:
    items = state.get("items") if isinstance(state, dict) else []
    if not isinstance(items, list):
        return []
    return [
        item for item in items
        if isinstance(item, dict) and str(item.get("status", "")) in {"draft", "pending", "approved"}
    ]


def build_registration_preview(tenant_id: str, candidate_id: str, actor: str = "") -> dict[str, Any]:
    candidate = db.get_claim_candidate(tenant_id, candidate_id)
    if not candidate:
        return {"ok": False, "error": "候选不存在"}
    facts = candidate.get("facts") or {}
    evidence = candidate.get("evidence") or {}
    device_no = _text(facts.get("order_iccid")) or _text(candidate.get("device_no"))
    if not device_no:
        return {"ok": False, "error": "候选缺少设备号，无法查询售后订单"}

    cfg = load_connector_config()
    aftersales = AftersalesConnector(cfg.get("aftersales"))
    auth = aftersales.authenticate()
    if not auth.get("ok"):
        return {"ok": False, "error": f"售后认证失败：{auth.get('error', '未知错误')}"}

    # 多笔登记：候选已绑定具体订单号（facts.order_no），这里按订单号定位，
    # 不能每次预览都重新选第一笔——同一客户有多笔候选时会被登记成同一单。
    # 自定义收款（微信/网卡收款）不在普通推广订单里，两类都要查。
    custom = aftersales.query_custom_collection_orders(device_no, 1, 15)
    custom_items = [
        item for item in (custom.get("items") or []) if isinstance(item, dict)
    ] if custom.get("ok") else []
    normal = aftersales.query_promotion_orders(device_no, 1, 15)
    normal_items = [
        row for row in (normal.get("items") or []) if isinstance(row, dict)
    ] if normal.get("ok") else []
    if not custom.get("ok") and not normal.get("ok"):
        return {"ok": False,
                "error": custom.get("error") or normal.get("error") or "售后订单查询失败"}

    def _unregistered(rows: list[dict[str, Any]]) -> dict[str, Any] | None:
        for row in rows:
            flags = row.get("claimFlags") or {}
            if not (flags.get("hasPendingClaim") or flags.get("hasApprovedClaim")):
                return row
        return None

    target_no = _text(facts.get("order_no"))
    item: dict[str, Any] | None = None
    if target_no:
        for row in custom_items + normal_items:
            if target_no in (_text(row.get("orderNo")), _text(row.get("merchantOrderNo"))):
                item = row
                break
    if item is None and not target_no:
        # 兼容旧候选（facts 没记订单号）：自定义收款未登记优先，再回落普通订单
        item = _unregistered(custom_items) or _unregistered(normal_items) or (custom_items or normal_items or [None])[0]
    elif item is None and target_no:
        # 2026-12-13：候选记了订单号但售后查不到，禁止回落选别的订单——
        # 回落会提交完全不同的一单（如12月单回落成11月7元单→跨月超期/错单）。
        return {"ok": False,
                "error": f"候选订单 {target_no} 在售后系统查不到，禁止改投其它订单"}
    if not item:
        return {"ok": False, "error": "售后系统未查到该设备订单"}
    order_no = _text(item.get("orderNo")) or _text(item.get("merchantOrderNo"))
    if not order_no:
        return {"ok": False, "error": "售后订单缺少订单号"}

    state = aftersales.query_registration_state(order_no)
    active = _active_claims(state)
    files, payment, chat = _screenshot_files(evidence)

    # 自定义收款单：售后登记表单要求选「升档 / 续费」（字段 customCollectionRechargeType），
    # 不传会报「请选择升档或续费」，即使 order.rechargeType 已填「续费」也无效。
    # 识别规则（用户 2026-12-05 确认）：收款链接文本「补差升级」=升档，「订购套餐」=续费。
    custom_recharge = _infer_custom_recharge_type(candidate, item, evidence)

    payload = {
        "order": _order_payload(item),
        "record": {
            "orderNo": order_no,
            "merchantOrderNo": _text(item.get("merchantOrderNo")) or order_no,
            "submitSource": "zhima",
            "performanceMode": "single",
            "isDisputed": False,
        },
        "files": files,
    }
    if custom_recharge:
        payload["customCollectionRechargeType"] = custom_recharge

    warnings: list[str] = []
    blockers: list[str] = []
    # 2026-12-13：归属判定闸门——valid=False（如无人工客服响应/同事的单）禁止提交。
    # 补图shots_only不重判归属，这里是所有提交路径的最后防线。
    _attr = evidence.get("attribution") or {}
    # fail-closed：没有归属判定记录也不许提交（老数据/异常数据兜底）
    if not _attr.get("valid"):
        blockers.append(f"归属判定无效：{str(_attr.get('reason') or '无归属判定记录')[:40]}")
    # 聊天补差升级/订购套餐收款=自定义收款，不按普通订单登记
    if evidence.get("chat_payment_type") == "custom_collection" and "自定义" not in str(
            (candidate.get("facts") or {}).get("source_label") or ""):
        blockers.append("聊天为补差升级/订购套餐收款，属自定义收款，不按普通订单提交")
    if active:
        blockers.append("售后系统已存在有效业绩申请")
    # 售后系统明确拒绝余额支付订单（退回「余额支付订单不允许登记」），预览阶段就拦下
    if str(item.get("payMethod") or "") == "余额支付":
        blockers.append("余额支付订单不允许登记")
    if not files:
        blockers.append("候选没有截图证据")
    # 2026-12-11：用户规则——普通订单不需要单独的支付账单截图，
    # 单张聊天截图即可（聊天引导+充值订单已能证明业绩）。
    # 自定义收款单仍需 payment 校验（售后表单要支付凭证）。
    is_custom = str((candidate.get("facts") or {}).get("source_label") or "") == "自定义收款"
    if not payment and is_custom:
        blockers.append("缺少支付账单截图")
    if not chat:
        blockers.append("缺少聊天截图")
    # 定稿标准：只允许一张综合截图（聊天+充值订单同框），防止历史残留多图被一并上传
    if len(files) > 1:
        blockers.append(f"证据截图必须为 1 张，当前 {len(files)} 张：{', '.join(f['fileName'] for f in files)}")

    idempotency_key = f"{candidate_id}:{order_no}"

    # 双目标：售后写入业绩；客服侧取消星标走 CDP（复用已登录页面），不走连接器。
    targets = [
        {
            "system": "aftersales",
            "label": "售后系统（业绩登记主目标）",
            "endpoint": "/api/performance/",
            "action": "createSubmitClaim",
            "configured": True,
            "skipped": False,
        },
        {
            "system": "im",
            "label": "客服系统（登记成功后取消星标）",
            "endpoint": "/customer/starFix",
            "action": "removeStar",
            "configured": True,
            "skipped": False,
            "note": "提交成功后入队，由巡检收尾在已登录客服页内取消",
        },
    ]
    targets_label = " + ".join(
        t["label"] for t in targets if not t.get("skipped")
    ) or "无可用目标"

    result = {
        "ok": True,
        "dry_run": True,
        "candidate_id": candidate_id,
        "device_no": device_no,
        "order_no": order_no,
        "idempotency_key": idempotency_key,
        "endpoint": "/api/performance/",
        "action": "createSubmitClaim",
        "targets": targets,
        "targets_label": targets_label,
        # 取消星标身份：优先「聊天侧身份」（星标列表里的 openid + wechatapp_id，能精确对上
        # 界面上那条星标），其次候选 facts，最后芝麻只读订单补的 o-format 身份。
        # 实测：芝麻 o-format 身份可能指向同一客户的另一条记录，取消后界面星标仍在。
        "openid": (_text((evidence.get("star") or {}).get("openid"))
                   or _text((evidence.get("attribution") or {}).get("openid"))
                   or _text(facts.get("openid"))
                   or _text((evidence.get("zhima_identity") or {}).get("openid"))
                   or _text(item.get("openid"))),
        "app_id": (_text((evidence.get("star") or {}).get("wechatapp_id"))
                   or _text((evidence.get("attribution") or {}).get("app_id"))
                   or _text(facts.get("app_id"))
                   or _text((evidence.get("zhima_identity") or {}).get("app_id"))),
        "star_color": _text(facts.get("star_color")),
        "payload": payload,
        "payload_summary": {
            "order_no": order_no,
            "merchant_order_no": _text(item.get("merchantOrderNo")),
            "device_no": _text(item.get("deviceNo")),
            "order_amount": item.get("orderAmount"),
            "paid_at": item.get("paidAt"),
            "screenshots": len(files),
            "payment_screenshots": len(payment),
            "chat_screenshots": len(chat),
            "active_claims": len(active),
        },
        "warnings": warnings,
        "blockers": blockers,
        "can_submit": not blockers,
    }
    db.save_claim_registration(
        tenant_id,
        {
            "candidate_id": candidate_id,
            "idempotency_key": idempotency_key,
            "mode": "preview",
            "status": "preview",
            "action": "createSubmitClaim",
            "request_payload": result,
            "actor": actor,
        },
    )
    db.add_audit(
        tenant_id,
        actor,
        "claim.register.preview",
        candidate_id,
        "ok",
        {"order_no": order_no, "screenshots": len(files), "blockers": blockers},
    )
    return result


def submit_registration(
    tenant_id: str,
    candidate_id: str,
    actor: str,
    confirmed: bool,
    dry_run: bool,
) -> dict[str, Any]:
    if not confirmed:
        return {"ok": False, "error": "未确认，不执行写入"}
    preview = build_registration_preview(tenant_id, candidate_id, actor)
    if not preview.get("ok"):
        return preview
    if dry_run:
        return preview
    blockers = preview.get("blockers") or []
    if blockers:
        return {"ok": False, "error": "；".join(blockers), "preview": preview}
    idempotency_key = str(preview.get("idempotency_key") or "")
    if db.has_successful_registration(tenant_id, idempotency_key):
        return {"ok": False, "error": "该订单已有成功登记记录，避免重复提交", "preview": preview}

    cfg = load_connector_config()
    aftersales = AftersalesConnector(cfg.get("aftersales"))
    auth = aftersales.authenticate()
    if not auth.get("ok"):
        return {"ok": False, "error": f"售后认证失败：{auth.get('error', '未知错误')}"}

    result = aftersales.register_performance(preview.get("payload") or {}, dry_run=False)
    status = "success" if result.get("ok") else "failed"
    operator = result.get("operator") if isinstance(result.get("operator"), dict) else {}

    db.save_claim_registration(
        tenant_id,
        {
            "candidate_id": candidate_id,
            "idempotency_key": idempotency_key,
            "mode": "submit",
            "status": status,
            "target_system": "aftersales",
            "action": "createSubmitClaim",
            "request_payload": preview.get("payload") or {},
            "response": result.get("response") or {},
            "error": str(result.get("error") or ""),
            "actor": actor,
            "operator_username": str(operator.get("username") or ""),
            "operator_name": str(operator.get("name") or operator.get("displayName") or ""),
            "finished_at": _now(),
        },
    )
    db.review_claim_candidate(
        tenant_id,
        candidate_id,
        "manual_registered" if result.get("ok") else "register_failed",
        actor,
        "自动提交业绩登记",
    )
    db.add_audit(
        tenant_id,
        actor,
        "claim.register.submit",
        candidate_id,
        status,
        {
            "order_no": preview.get("order_no"),
            "error": result.get("error", ""),
            "response_keys": sorted((result.get("response") or {}).keys()),
        },
    )

    # 最后一环：登记成功后入队取消星标（欠账式，失败不阻断、可续清）
    unstar_result: dict[str, Any] = {"ok": True, "skipped": True, "enqueued": False}
    if result.get("ok"):
        unstar_result = enqueue_after_registration(
            tenant_id,
            candidate_id,
            str(preview.get("order_no") or ""),
            str(preview.get("device_no") or ""),
            actor,
            openid=str(preview.get("openid") or ""),
            app_id=str(preview.get("app_id") or ""),
            star_color=str(preview.get("star_color") or ""),
        )
        unstar_result["enqueued"] = True

    return {
        "ok": bool(result.get("ok")),
        **result,
        "unstar_result": unstar_result,
        "preview": preview,
    }
