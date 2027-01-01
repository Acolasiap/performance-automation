#!/usr/bin/env python3
"""Read-only reconciliation of paid orders against aftersales registrations."""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import re
import sqlite3
import sys
import unicodedata
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

SCRIPT_VERSION = "1.1.379-audit-p0"
CN_TZ = timezone(timedelta(hours=8))

ALIASES = {
    "order_no": ("order_no", "orderno", "ordernumber", "订单号", "订单编号"),
    "pay_status": ("pay_status", "paystatus", "orderstatus", "支付状态", "订单状态"),
    "paid_at": ("paid_at", "paidat", "createtime", "支付时间", "付款时间", "下单时间"),
    "device_no": ("device_no", "deviceno", "vcode", "设备号", "充值号", "iccid"),
    "customer_name": ("customer_name", "customername", "nickname", "客户名称", "客户昵称"),
    "source_type": ("source_type", "sourcetype", "sourcelabel", "订单类型", "订单来源"),
    "refund_status": ("refund_status", "refundstatus", "isrefunded", "退款状态", "是否退款"),
    "status": ("status", "claimstatus", "申请状态", "登记状态", "审核状态"),
    "updated_at": ("updated_at", "updatedat", "申请时间", "更新时间"),
}

PAID_VALUES = {
    "paid", "success", "paid_success", "已支付", "支付成功", "已付款", "已完成",
}
ACTIVE_REGISTRATION_VALUES = {
    "draft", "pending", "approved", "success", "processing", "accepted", "submitted",
    "待提交", "待审核", "审核中", "审核通过", "已受理", "已通过", "已登记", "已提交",
    "已保存", "处理中", "登记成功",
}
INACTIVE_REGISTRATION_VALUES = {
    "rejected", "withdrawn", "cancelled", "canceled", "void", "invalid", "failed",
    "已驳回", "驳回", "已撤回", "撤回", "已作废", "作废", "已取消", "无效", "失败",
}
REFUND_VALUES = {
    "1", "true", "yes", "refunded", "refund", "cancelled", "canceled",
    "是", "已退款", "退款中", "退款成功", "已退费", "已取消", "已撤销", "退回费用",
}
# Order matters: negation wins over any refund keyword in the same field.
NEGATIVE_REFUND_MARKERS = (
    "未退款", "无退款", "非退款", "没有退款", "未退费", "无退费", "未申请退款",
    "退款失败", "退费失败", "未取消", "未撤销", "notrefunded", "norefund",
)
POSITIVE_REFUND_MARKERS = (
    "退款", "退费", "退回费用", "refund", "cancelled", "canceled",
    "已取消", "已撤销",
)
ZERO_WIDTH = dict.fromkeys(map(ord, "\u200b\u200c\u200d\u2060\ufeff"), None)


def _key(value: str) -> str:
    return "".join(ch for ch in value.strip().lower() if ch.isalnum() or "\u4e00" <= ch <= "\u9fff")


def _canonical_headers(headers: list[str]) -> dict[str, str]:
    aliases = {_key(alias): canonical for canonical, values in ALIASES.items() for alias in values}
    return {header: aliases[_key(header)] for header in headers if _key(header) in aliases}


def _read_csv(path: Path, required: set[str]) -> tuple[list[dict[str, str]], dict[str, Any]]:
    raw = path.read_bytes()
    text = None
    encoding_used = ""
    for encoding in ("utf-8-sig", "gb18030"):
        try:
            text = raw.decode(encoding)
            encoding_used = encoding
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        raise ValueError(f"{path}: 无法按 UTF-8 或 GB18030 解码")

    reader = csv.DictReader(io.StringIO(text, newline=""))
    if not reader.fieldnames:
        raise ValueError(f"{path}: CSV 为空或缺少表头")
    header_map = _canonical_headers(reader.fieldnames)
    missing = required - set(header_map.values())
    if missing:
        raise ValueError(f"{path}: 缺少必需列 {', '.join(sorted(missing))}")

    result = []
    for line_no, row in enumerate(reader, start=2):
        item = {canonical: str(row.get(original) or "").strip()
                for original, canonical in header_map.items()}
        if not any(item.values()):
            continue
        item["_line"] = str(line_no)
        result.append(item)
    meta = {
        "path": str(path.resolve()),
        "sha256": hashlib.sha256(raw).hexdigest(),
        "bytes": len(raw),
        "encoding": encoding_used,
        "headers": reader.fieldnames,
        "column_map": header_map,
        "data_rows": len(result),
        "duplicate_headers": [h for h, n in Counter(reader.fieldnames).items() if n > 1],
        "duplicate_canonical": [c for c, n in Counter(header_map.values()).items() if n > 1],
    }
    return result, meta


def _norm(value: str) -> str:
    return value.strip().lower().replace(" ", "").replace("-", "_")


def _norm_order_no(value: str) -> tuple[str, str]:
    """Normalize an order number for matching; return (key, anomaly_reason)."""
    cleaned = unicodedata.normalize("NFKC", str(value or "")).translate(ZERO_WIDTH)
    cleaned = re.sub(r"\s+", "", cleaned).strip().upper()
    if not cleaned:
        return "", "EMPTY"
    if re.fullmatch(r"\d+(?:\.\d+)?[E][+-]?\d+", cleaned):
        return "", "SCIENTIFIC_NOTATION"
    if re.fullmatch(r"\d+\.0+", cleaned):
        cleaned = cleaned.split(".", 1)[0]
    return cleaned, ""


def _parse_paid_at(value: str) -> datetime | None:
    value = str(value or "").strip()
    if not value:
        return None
    month_only = re.fullmatch(r"(\d{4})[-/.年](\d{1,2})(?:月)?", value)
    if month_only:
        year, month = int(month_only.group(1)), int(month_only.group(2))
        if 1 <= month <= 12:
            return datetime(year, month, 1, tzinfo=CN_TZ)
        return None
    if re.fullmatch(r"\d{10}", value):
        return datetime.fromtimestamp(int(value), CN_TZ)
    if re.fullmatch(r"\d{13}", value):
        return datetime.fromtimestamp(int(value) / 1000, CN_TZ)
    if re.fullmatch(r"\d{8}", value):
        try:
            return datetime.strptime(value, "%Y%m%d").replace(tzinfo=CN_TZ)
        except ValueError:
            return None
    if re.fullmatch(r"\d{5}", value) and 20000 <= int(value) <= 60000:
        return datetime(1899, 12, 30, tzinfo=CN_TZ) + timedelta(days=int(value))
    for fmt in (
        "%Y-%m-%d", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M:%S.%f",
        "%Y/%m/%d", "%Y/%m/%d %H:%M:%S", "%Y/%m/%d %H:%M:%S.%f",
        "%Y.%m.%d", "%Y年%m月%d日", "%Y年%m月%d日 %H:%M:%S",
        "%m/%d/%Y", "%m/%d/%Y %H:%M:%S",
    ):
        try:
            return datetime.strptime(value, fmt).replace(tzinfo=CN_TZ)
        except ValueError:
            continue
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return dt.astimezone(CN_TZ) if dt.tzinfo else dt.replace(tzinfo=CN_TZ)
    except ValueError:
        return None


def _month_of(value: str) -> str:
    dt = _parse_paid_at(value)
    return dt.strftime("%Y-%m") if dt else ""


def _previous_month(today: date | None = None) -> str:
    current = today or date.today()
    return (current.replace(day=1) - timedelta(days=1)).strftime("%Y-%m")


def _is_refund(row: dict[str, str]) -> bool:
    for field in ("refund_status", "pay_status"):
        value = _norm(row.get(field, ""))
        if not value or any(neg in value for neg in NEGATIVE_REFUND_MARKERS):
            continue
        if value in REFUND_VALUES or any(pos in value for pos in POSITIVE_REFUND_MARKERS):
            return True
    return False


def _load_local_candidates(
    db_path: Path, tenant: str
) -> tuple[dict[str, list[str]], dict[str, Any], list[str]]:
    warnings: list[str] = []
    if not db_path.is_file():
        raise FileNotFoundError(f"本地数据库不存在: {db_path}")
    uri = db_path.resolve().as_uri() + "?mode=ro"
    read_mode = "mode=ro"
    try:
        conn = sqlite3.connect(uri, uri=True)
        conn.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone()
    except sqlite3.OperationalError:
        uri = db_path.resolve().as_uri() + "?mode=ro&immutable=1"
        read_mode = "mode=ro&immutable=1"
        warnings.append("本地数据库以 immutable 只读快照打开，可能不含未 checkpoint 的 WAL 数据")
        conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    try:
        exists = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='claim_candidates'"
        ).fetchone()
        if not exists:
            raise ValueError(f"{db_path}: 缺少 claim_candidates 表")
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(claim_candidates)")}
        required = {"id", "tenant_id", "order_no", "status", "facts"}
        if not required <= columns:
            raise ValueError(f"claim_candidates 缺少字段: {', '.join(sorted(required - columns))}")
        rows = conn.execute(
            "SELECT id, order_no, status, facts FROM claim_candidates WHERE tenant_id=?",
            (tenant,),
        ).fetchall()
    finally:
        conn.close()

    by_order: dict[str, list[str]] = defaultdict(list)
    bad_facts = 0
    for row in rows:
        facts: dict[str, Any] = {}
        try:
            parsed = json.loads(row["facts"] or "{}")
            if isinstance(parsed, dict):
                facts = parsed
            else:
                bad_facts += 1
        except (TypeError, json.JSONDecodeError):
            bad_facts += 1
        raw_no = str(row["order_no"] or facts.get("order_no") or facts.get("orderNo") or "")
        order_no, _ = _norm_order_no(raw_no)
        if order_no:
            by_order[order_no].append(f'{row["id"]}:{row["status"]}')
    if bad_facts:
        warnings.append(f"本地候选库有 {bad_facts} 条 facts 非对象或 JSON 解析失败，已仅按 order_no 列关联")
    digest = hashlib.sha256()
    with db_path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    meta = {
        "path": str(db_path.resolve()),
        "sha256": digest.hexdigest(),
        "bytes": db_path.stat().st_size,
        "read_mode": read_mode,
        "tenant": tenant,
        "rows_loaded": len(rows),
        "orders_matched": len(by_order),
    }
    return by_order, meta, warnings


def _write_csv(path: Path, rows: list[dict[str, Any]], fields: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def audit(args: argparse.Namespace) -> int:
    target_month = args.month or _previous_month()
    if not re.fullmatch(r"\d{4}-\d{2}", target_month):
        raise ValueError("--month 必须使用 YYYY-MM 格式")
    try:
        datetime.strptime(target_month, "%Y-%m")
    except ValueError as exc:
        raise ValueError("--month 不是有效自然月") from exc

    out = Path(args.out)
    input_paths = {Path(args.orders).resolve(), Path(args.registrations).resolve()}
    if args.db:
        input_paths.add(Path(args.db).resolve())
    if out.resolve() in input_paths:
        raise ValueError("--out 不能与输入文件或数据库路径相同，避免覆盖源数据")

    order_rows, order_meta = _read_csv(Path(args.orders), {"order_no", "pay_status", "paid_at"})
    reg_rows, reg_meta = _read_csv(Path(args.registrations), {"order_no", "status"})
    warnings: list[str] = []
    for name, meta in (("orders", order_meta), ("registrations", reg_meta)):
        if meta["duplicate_headers"]:
            warnings.append(f"{name} 存在重复列名: {', '.join(meta['duplicate_headers'])}")
        if meta["duplicate_canonical"]:
            warnings.append(f"{name} 存在重复语义列，后出现的列会覆盖前者: {', '.join(meta['duplicate_canonical'])}")

    registrations: dict[str, list[str]] = defaultdict(list)
    reg_anomalies = 0
    for row in reg_rows:
        key, anomaly = _norm_order_no(row["order_no"])
        if anomaly:
            reg_anomalies += 1
            continue
        registrations[key].append(row["status"] or "(状态为空)")

    candidates: dict[str, list[str]] = {}
    db_meta: dict[str, Any] | None = None
    if args.db:
        candidates, db_meta, db_warnings = _load_local_candidates(Path(args.db), args.tenant)
        warnings.extend(db_warnings)

    grouped: dict[str, list[dict[str, str]]] = defaultdict(list)
    excluded: list[dict[str, str]] = []
    raw_order_nos: dict[str, set[str]] = defaultdict(set)
    order_anomalies: Counter[str] = Counter()
    for row in order_rows:
        key, anomaly = _norm_order_no(row.get("order_no", ""))
        if anomaly:
            order_anomalies[anomaly] += 1
            excluded.append({"line": row["_line"], "reason": f"订单号{anomaly}", **row})
            continue
        grouped[key].append(row)
        raw_order_nos[key].add(str(row["order_no"]).strip())

    report: list[dict[str, Any]] = []
    for order_no, rows in sorted(grouped.items()):
        parsed = [(row, _parse_paid_at(row.get("paid_at", ""))) for row in rows]
        target_pairs = [(row, dt) for row, dt in parsed if dt and dt.strftime("%Y-%m") == target_month]
        known_months = {dt.strftime("%Y-%m") for _, dt in parsed if dt}
        status_pairs = target_pairs or parsed
        status_rows = [row for row, _ in status_pairs]

        # Prefer the latest parsed payment time in the status row set, not CSV row order.
        def _sort_key(pair: tuple[dict[str, str], datetime | None]) -> tuple[int, float, int]:
            row, dt = pair
            return (1 if dt else 0, dt.timestamp() if dt else 0.0, -int(row["_line"]))

        first = max(status_pairs, key=_sort_key)[0]
        statuses = sorted({_norm(row["pay_status"]) for row in status_rows if row.get("pay_status")})
        refund_flags = [_is_refund(row) for row, _ in target_pairs] if target_pairs else []
        reg_statuses = registrations.get(order_no, [])
        norm_reg_statuses = [_norm(s) for s in reg_statuses]

        if not target_pairs and not known_months:
            classification = "SOURCE_DATE_UNKNOWN_REVIEW"
        elif not target_pairs:
            classification = "SOURCE_OUT_OF_SCOPE_MONTH"
        elif len(refund_flags) > 1 and any(refund_flags) and not all(refund_flags):
            classification = "SOURCE_CONFLICT_REVIEW"
        elif any(refund_flags):
            classification = "SOURCE_REFUND_OR_CANCEL"
        elif not any(status in PAID_VALUES for status in statuses):
            classification = "SOURCE_NOT_CONFIRMED_PAID"
        elif any(status in ACTIVE_REGISTRATION_VALUES for status in norm_reg_statuses):
            classification = "BACKEND_HAS_ACTIVE_REGISTRATION"
        elif any(status not in INACTIVE_REGISTRATION_VALUES for status in norm_reg_statuses):
            classification = "REGISTRATION_STATUS_UNKNOWN_REVIEW"
        elif reg_statuses:
            classification = "BACKEND_HAS_OTHER_HISTORY_REVIEW"
        else:
            classification = "NO_BACKEND_REGISTRATION_REVIEW"

        conflict_fields = []
        for field in ("paid_at", "device_no", "customer_name", "source_type"):
            values = sorted({row.get(field, "") for row in rows if row.get(field, "")})
            if len(values) > 1:
                conflict_fields.append(field)
        if len(known_months) > 1:
            conflict_fields.append("cross_month_rows")

        report.append({
            "order_no": str(rows[0]["order_no"]).strip(),
            "raw_order_nos": " | ".join(sorted(raw_order_nos[order_no])),
            "scope_month": target_month,
            "pay_status": " | ".join(sorted({row.get("pay_status", "") for row in status_rows})),
            "paid_at": first.get("paid_at", ""),
            "device_no": first.get("device_no", ""),
            "customer_name": first.get("customer_name", ""),
            "source_type": first.get("source_type", ""),
            "refund_status": " | ".join(sorted({row.get("refund_status", "") for row in status_rows})),
            "source_rows": len(rows),
            "source_conflict": ",".join(conflict_fields),
            "registration_count": len(reg_statuses),
            "registration_statuses": " | ".join(reg_statuses),
            "local_candidates": " | ".join(candidates.get(order_no, [])),
            "review_class": classification,
            "action": (
                "逐笔核对聊天引导/付款时间/证据/退款后再决定"
                if classification in {"NO_BACKEND_REGISTRATION_REVIEW", "BACKEND_HAS_OTHER_HISTORY_REVIEW"}
                else "登记状态未识别，核实售后状态与历史申请后再决定"
                if classification == "REGISTRATION_STATUS_UNKNOWN_REVIEW"
                else "源端支付/退款状态冲突，先核清源数据再决定"
                if classification == "SOURCE_CONFLICT_REVIEW"
                else "核实支付时间；月份无法确认，不纳入上月漏登记候选"
                if classification == "SOURCE_DATE_UNKNOWN_REVIEW"
                else "不属于目标自然月，不纳入本次漏登记核验"
                if classification == "SOURCE_OUT_OF_SCOPE_MONTH"
                else "无需作为漏登记候选；核对源数据与登记状态"
            ),
        })

    fields = [
        "order_no", "raw_order_nos", "scope_month", "pay_status", "paid_at", "device_no",
        "customer_name", "source_type", "refund_status", "source_rows", "source_conflict",
        "registration_count", "registration_statuses", "local_candidates", "review_class", "action",
    ]
    _write_csv(out, report, fields)
    priority_classes = {"NO_BACKEND_REGISTRATION_REVIEW", "BACKEND_HAS_OTHER_HISTORY_REVIEW"}
    candidates_path = out.with_name(out.stem + "_candidates.csv")
    _write_csv(candidates_path, [r for r in report if r["review_class"] in priority_classes], fields)
    if excluded:
        _write_csv(out.with_name(out.stem + "_excluded.csv"), excluded,
                   ["line", "reason", "order_no", "pay_status", "paid_at", "device_no",
                    "customer_name", "source_type", "refund_status"])

    counts: dict[str, int] = defaultdict(int)
    for row in report:
        counts[row["review_class"]] += 1

    paid_months = Counter(_month_of(r.get("paid_at", "")) for r in order_rows)
    paid_months.pop("", None)
    paid_dates = [dt for _, dt in ((r, _parse_paid_at(r.get("paid_at", ""))) for r in order_rows) if dt]
    reg_status_counts = Counter(r.get("status", "") or "(状态为空)" for r in reg_rows)
    order_meta["month_distribution"] = dict(sorted(paid_months.items()))
    order_meta["paid_at_min"] = min(paid_dates).isoformat() if paid_dates else ""
    order_meta["paid_at_max"] = max(paid_dates).isoformat() if paid_dates else ""
    order_meta["pay_status_distribution"] = dict(Counter(r.get("pay_status", "") for r in order_rows))
    order_meta["refund_status_distribution"] = dict(Counter(r.get("refund_status", "") for r in order_rows))
    reg_meta["status_distribution"] = dict(reg_status_counts)
    reg_meta["empty_or_anomalous_order_no"] = reg_anomalies

    month_start = datetime.strptime(target_month, "%Y-%m").replace(tzinfo=CN_TZ)
    next_month = (month_start.replace(day=1) + timedelta(days=32)).replace(day=1)
    month_end = next_month - timedelta(seconds=1)
    if not paid_months or target_month not in paid_months:
        warnings.append(f"源导出不含目标自然月 {target_month} 的订单，请核对导出范围是否完整")
    elif paid_dates and (min(paid_dates) > month_start or max(paid_dates) < month_end):
        warnings.append(f"源导出支付时间范围 {order_meta['paid_at_min']} ~ {order_meta['paid_at_max']} 未完整覆盖 {target_month}")
    active_like = {s for s in reg_status_counts if _norm(s) in ACTIVE_REGISTRATION_VALUES}
    if reg_rows and len(active_like) == len(reg_status_counts):
        warnings.append("登记导出仅含有效/待审状态，可能漏掉驳回、撤回等历史申请")
    if order_anomalies:
        warnings.append(f"源导出有 {sum(order_anomalies.values())} 行订单号异常，已写入 excluded: {dict(order_anomalies)}")
    if any("," in r["source_conflict"] for r in report):
        warnings.append("存在同一订单多行字段冲突或跨月重复行，请先核清源导出")
    if not reg_rows:
        warnings.append("售后登记导出为空；若该月确无登记请确认导出筛选条件，避免误判全量漏登记")

    script_path = Path(__file__).resolve()
    summary = {
        "script_version": SCRIPT_VERSION,
        "script_sha256": hashlib.sha256(script_path.read_bytes()).hexdigest(),
        "generated_at": datetime.now(CN_TZ).isoformat(timespec="seconds"),
        "target_month": target_month,
        "inputs": {"orders": order_meta, "registrations": reg_meta, "db": db_meta},
        "outputs": {
            "report": str(out.resolve()),
            "priority_candidates": str(candidates_path.resolve()),
            "excluded": str(out.with_name(out.stem + "_excluded.csv").resolve()) if excluded else "",
        },
        "counts": dict(sorted(counts.items())),
        "priority_candidates_count": sum(counts[c] for c in priority_classes),
        "excluded_count": len(excluded),
        "warnings": warnings,
        "notice": "本报告只做只读对拍，不判定业绩可提交，也不会修改数据库或提交登记。",
    }
    summary_path = out.with_name(out.stem + "_summary.json")
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"核验自然月: {target_month}")
    print(f"订单数: {len(report)}")
    for label, count in sorted(counts.items()):
        print(f"{label}: {count}")
    print(f"无登记记录待核验: {counts['NO_BACKEND_REGISTRATION_REVIEW']}")
    print(f"有其他登记历史待核验: {counts['BACKEND_HAS_OTHER_HISTORY_REVIEW']}")
    print(f"优先核验清单: {candidates_path.resolve()} ({summary['priority_candidates_count']})")
    print(f"报告: {out.resolve()}")
    print(f"运行摘要: {summary_path.resolve()}")
    if excluded:
        print(f"订单号异常行: {out.with_name(out.stem + '_excluded.csv').resolve()}")
    for warning in warnings:
        print(f"提示: {warning}")
    print("注意: 本报告只做对拍，不判定业绩可提交，也不会修改数据库或提交登记。")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(
        description="只读对拍已支付订单与售后登记，生成漏登记候选核验 CSV"
    )
    parser.add_argument("--orders", required=True, help="源端订单 CSV（导出全部状态，至少含订单号、支付状态、支付时间）")
    parser.add_argument("--registrations", required=True, help="售后登记 CSV（导出全部申请状态，至少含订单号、登记状态）")
    parser.add_argument("--out", required=True, help="输出审计 CSV 路径（同目录另出 _candidates.csv 与 _summary.json）")
    parser.add_argument("--db", default="", help="可选：本地 claim_automation.sqlite，只读关联候选状态")
    parser.add_argument("--tenant", default="t-demo", help="本地候选库 tenant_id，默认 t-demo")
    parser.add_argument("--month", default="", help="核验自然月 YYYY-MM；默认自动核验上一自然月")
    args = parser.parse_args()
    try:
        return audit(args)
    except (OSError, ValueError, sqlite3.Error, csv.Error) as exc:
        print(f"审计失败: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
