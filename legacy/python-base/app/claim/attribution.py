"""业绩时间窗与归属判定（纯函数，无 IO）。

口径（用户 2026-11-28 确认，对齐新版 claim_verify）：
1. 有效：客服最后一句人工响应 → 次日 23:59:59.999 前完成充值（付款）。
2. 无效：付款晚于次日 23:59:59.999。
3. 归属：多条对话时，最后人工响应越接近付款时间的客服，业绩归属他。
4. 跟踪：关闭接待后 48h 内重新发起聊天（跟踪续费），以新的最后响应重新计算窗口。
5. 自动回复不算：MsgType/type 以 system 开头的系统通知、自动回复不计入响应。

示例：
- 10-20 01:00 最后响应 → 10-21 23:59 前充值 = 有效
- 10-20 01:00 最后响应 → 10-22 00:00 充值 = 无效
- 10-20 16:00 关闭接待 → 48h 内 10-22 发起跟踪 → 10-22 23:59 最后响应 → 10-23 23:59 前充值 = 有效
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

CLOSE_HOUR = 23
CLOSE_MINUTE = 59
TRACK_REOPEN_HOURS = 48

# 2026-12-09 用户规则：只有「引导性内容」才算引导，纯答疑不算。
# 动作词表与 scripts/run_evidence_auto.py 的 GUIDE_ACTION_WORDS 保持一致。
GUIDE_ACTION_WORDS = (
    "购买", "订购", "下单", "续费", "续订", "续期", "升级", "更换", "办理",
    "开通", "缴费", "充值", "补差", "换套餐", "选购", "拍下",
    "重新订", "再订", "订个", "订套", "续上", "续个", "补个", "补差价",
    "换新", "换个", "改套餐", "转套餐", "加套餐", "订一", "订购套餐",
)

# 2026-12-14 用户确认：否定/解释语境里含动作词不算引导。
# 例："不能解除的，要您在对应的店铺下单，因为个人微信下单操作无法识别到归属"
# 这句含"下单"但是解释为什么不行，不是引导动作 → 不算引导。
NEGATION_CONTEXT_WORDS = ("不能", "无法", "不支持", "没办法", "不行", "不可以", "解除")
POSITIVE_GUIDE_OVERRIDE = (
    "可以帮您", "可以帮你", "帮您办理", "帮你办理", "帮您登记", "帮您续",
    "请下单", "请购买", "去下单", "去购买", "给您办理", "给您登记",
)


def is_guide_message(message: dict[str, Any]) -> bool:
    """引导性内容判定：消息文本含引导动作词（购买/订购/续费/办理/升级等）。

    只有「套餐/流量」名词或纯答疑（如"最多支持8台设备"）不算引导。
    """
    text = str(message.get("content") or message.get("Content") or "")
    if not text:
        return False
    if not any(w in text for w in GUIDE_ACTION_WORDS):
        return False
    # 否定/解释语境不算引导（除非有明确正向引导词覆盖）
    if any(n in text for n in NEGATION_CONTEXT_WORDS) and not any(p in text for p in POSITIVE_GUIDE_OVERRIDE):
        return False
    return True


def parse_time(value: Any) -> datetime | None:
    """解析常见时间：datetime / 毫秒 / 秒 / 'YYYY-MM-DD HH:MM:SS(.fff)'。"""
    if isinstance(value, datetime):
        return value
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        n = float(value)
        if n <= 0:
            return None
        if n > 10_000_000_000:  # ms
            n /= 1000
        try:
            return datetime.fromtimestamp(n)
        except Exception:
            return None
    text = str(value or "").strip()
    if not text:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d %H:%M:%S", "%Y/%m/%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


def is_auto_reply(message: dict[str, Any]) -> bool:
    """自动回复/系统通知不计。判据：MsgType/type 以 system/auto 开头，或显式标记。"""
    mtype = str(message.get("MsgType") or message.get("type") or message.get("msg_type") or "").lower()
    if mtype.startswith(("system", "auto", "robot")):
        return True
    if message.get("is_system") is True or message.get("auto_reply") is True:
        return True
    return False


def is_staff_message(message: dict[str, Any], staff_id: str = "") -> bool:
    """客服归属：FromUserName === 当前客服（不用 mine，同事也算 mine）；非自动回复。"""
    if is_auto_reply(message):
        return False
    sender = str(message.get("FromUserName") or message.get("from") or message.get("sender") or "")
    if not staff_id:
        return bool(sender) and not str(message.get("MsgType") or "").startswith("system")
    return sender == str(staff_id)


def guide_deadline(message_time: datetime) -> datetime:
    """消息日的次日 23:59:59.999（本地时区）。"""
    next_day = message_time.date() + timedelta(days=1)
    return datetime(next_day.year, next_day.month, next_day.day, CLOSE_HOUR, CLOSE_MINUTE, 59, 999000)


def last_staff_response(messages: list[dict[str, Any]], staff_id: str = "", since_ms: float | None = None) -> dict[str, Any] | None:
    """取最后一条人工客服响应（排除自动回复）。可按 since_ms 过滤（跟踪重启后）。"""
    candidates = []
    for msg in messages:
        if not isinstance(msg, dict) or not is_staff_message(msg, staff_id):
            continue
        t = parse_time(msg.get("create_time_msec") or msg.get("create_time") or msg.get("time") or msg.get("timestamp"))
        if not t:
            continue
        if since_ms is not None and t.timestamp() * 1000 < since_ms:
            continue
        candidates.append((t, msg))
    if not candidates:
        return None
    t, msg = max(candidates, key=lambda x: x[0])
    return {"time": t, "message": msg, "sender": str(msg.get("FromUserName") or msg.get("from") or "")}


def find_track_reopen(events: list[dict[str, Any]]) -> dict[str, Any] | None:
    """跟踪场景：关闭接待后 48h 内重新发起聊天，返回重启点（用于重新计算窗口）。"""
    closes = [parse_time(e.get("time") or e.get("at")) for e in events if str(e.get("event") or e.get("action") or "").lower() in {"close", "close_reception", "关闭接待", "end"}]
    reopens = [parse_time(e.get("time") or e.get("at")) for e in events if str(e.get("event") or e.get("action") or "").lower() in {"open", "reopen", "start", "重新发起", "发起聊天"}]
    closes = [c for c in closes if c]
    reopens = [r for r in reopens if r]
    if not closes or not reopens:
        return None
    for close in sorted(closes, reverse=True):
        for reopen in sorted(reopens):
            delta = (reopen - close).total_seconds()
            if 0 <= delta <= TRACK_REOPEN_HOURS * 3600:
                return {"close": close, "reopen": reopen, "hours": delta / 3600}
    return None


def judge_attribution(
    payment_time: Any,
    messages: list[dict[str, Any]],
    staff_id: str = "",
    events: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """判定业绩有效性与归属。

    return: {
      ok, valid, reason, code, deadline, payment_time, last_response,
      owner, owner_distance_seconds, excluded_auto_replies, track_reopen
    }
    """
    payment = parse_time(payment_time)
    result: dict[str, Any] = {
        "ok": True, "valid": False, "reason": "", "code": "",
        "payment_time": payment.isoformat(timespec="seconds") if payment else "",
        "last_response": "", "deadline": "", "owner": "",
        "owner_distance_seconds": None, "excluded_auto_replies": 0,
        "track_reopen": None,
    }
    result["excluded_auto_replies"] = sum(1 for m in messages if isinstance(m, dict) and is_auto_reply(m))
    if not payment:
        result.update(reason="缺少付款时间", code="no_payment_time")
        return result

    # 引导必须发生在付款之前：付款后的客服回复（如"已同步、稍后查询"）
    # 不是引导动作，不能拿来当"最后人工响应"，否则所有付款都会被误判为付款早于响应。
    prior_messages: list[dict[str, Any]] = []
    for m in messages:
        if not isinstance(m, dict):
            continue
        mt = parse_time(m.get("create_time_msec") or m.get("create_time") or m.get("time") or m.get("timestamp"))
        # 2026-12-09 用户规则：引导性内容才算，且必须在付款前。纯答疑/非引导消息不算。
        if mt is not None and mt <= payment and is_guide_message(m):
            prior_messages.append(m)
    result["prior_message_count"] = len(prior_messages)

    track = find_track_reopen(events or [])
    since_ms = track["reopen"].timestamp() * 1000 if track else None
    result["track_reopen"] = {
        "close": track["close"].isoformat(timespec="seconds"),
        "reopen": track["reopen"].isoformat(timespec="seconds"),
    } if track else None

    last = last_staff_response(prior_messages, staff_id, since_ms=since_ms)
    if not last:
        result.update(reason="没有人工客服响应（自动回复不算）", code="no_staff_response")
        return result

    deadline = guide_deadline(last["time"])
    result["last_response"] = last["time"].isoformat(timespec="seconds")
    result["deadline"] = deadline.isoformat(timespec="seconds")
    result["owner"] = last["sender"]
    result["owner_distance_seconds"] = round((payment - last["time"]).total_seconds(), 3)

    if payment <= last["time"]:
        result.update(reason="付款早于最后人工响应，不计入该引导", code="payment_before_response")
        return result
    if payment > deadline:
        result.update(reason=f"付款晚于次日 23:59 截止（{deadline.isoformat(timespec='seconds')}）", code="window_expired")
        return result

    # 归属：所有有效引导消息里，取离付款最近的客服（用户口径：沟通时间越接近付款时间，归属谁）
    valid_owners: list[tuple[float, str]] = []
    for m in prior_messages:
        if not isinstance(m, dict) or not is_staff_message(m, staff_id):
            continue
        mt = parse_time(m.get("create_time_msec") or m.get("create_time") or m.get("time") or m.get("timestamp"))
        if not mt or mt > payment or payment > guide_deadline(mt):
            continue
        sender = str(m.get("FromUserName") or m.get("from") or "")
        if sender:
            valid_owners.append(((payment - mt).total_seconds(), sender))
    if valid_owners:
        distance, owner = min(valid_owners, key=lambda x: x[0])
        result["owner"] = owner
        result["owner_distance_seconds"] = round(distance, 3)

    result.update(valid=True, reason="付款前有引导性内容，且在最后引导的次日 23:59 前，计入有效业绩", code="valid")
    return result
