#!/usr/bin/env python3
"""Read-only reconciliation of paid orders against aftersales registrations."""

from __future__ import annotations

import argparse
import csv
import io
import json
import re
import sqlite3
import sys
from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any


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
    "draft", "pending", "approved", "success", "processing",
    "待提交", "待审核", "审核中", "已通过", "已登记", "已提交", "处理中",
}
REFUND_VALUES = {
    "1", "true", "yes", "refunded", "refund", "cancelled", "canceled",
    "是", "已退款", "退款中", "退款成功", "已退费", "已取消", "已撤销", "退回费用",
}


def _key(value: str) -> str:
    return "".join(ch for ch in value.strip().lower() if ch.isalnum() or "\u4e00" <= ch <= "\u9fff")


def _canonical_headers(headers: list[str]) -> dict[str, str]:
    aliases = {_key(alias): canonical for canonical, values in ALIASES.items() for alias in values}
    return {header: aliases[_key(header)] for header in headers if _key(header) in aliases}


def _read_csv(path: Path, required: set[str]) -> list[dict[str, str]]:
    raw = path.read_bytes()
    text = None
    for encoding in ("utf-8-sig", "gb18030"):
        try:
            text = raw.decode(encoding)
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
    return result


def _norm(value: str) -> str:
    return value.strip().lower().replace(" ", "").replace("-", "_")


def _previous_month(today: date | None = None) -> str:
    current = today or date.today()
    return (current.replace(day=1) - timedelta(days=1)).strftime("%Y-%m")


def _month_of(value: str) -> str:
    value = value.strip()
    month_only = re.fullmatch(r"(\d{4})[-/.年](\d{1,2})(?:月)?", value)
    if month_only:
        year, month = int(month_only.group(1)), int(month_only.group(2))
        return f"{year:04d}-{month:02d}" if 1 <= month <= 12 else ""
    for fmt in (
        "%Y-%m-%d", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M:%S.%f",
        "%Y/%m/%d", "%Y/%m/%d %H:%M:%S", "%Y/%m/%d %H:%M:%S.%f",
        "%Y.%m.%d", "%Y年%m月%d日", "%Y年%m月%d日 %H:%M:%S",
    ):
        try:
            return datetime.strptime(value, fmt).strftime("%Y-%m")
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).strftime("%Y-%m")
    except ValueError:
        return ""


def _is_refund(row: dict[str, str]) -> bool:
    for field in ("refund_status", "pay_status"):
        value = _norm(row.get(field, ""))
        if value in REFUND_VALUES:
            return True
        if any(word in value for word in ("refund", "退款", "退费", "已取消", "已撤销")):
            return True
    return False


def _load_local_candidates(db_path: Path, tenant: str) -> dict[str, list[str]]:
    if not db_path.is_file():
        raise FileNotFoundError(f"本地数据库不存在: {db_path}")
    uri = db_path.resolve().as_uri() + "?mode=ro"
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
    for row in rows:
        facts: dict[str, Any] = {}
        try:
            facts = json.loads(row["facts"] or "{}")
        except (TypeError, json.JSONDecodeError):
            pass
        order_no = str(row["order_no"] or facts.get("order_no") or facts.get("orderNo") or "").strip()
        if order_no:
            by_order[order_no].append(f'{row["id"]}:{row["status"]}')
    return by_order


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

    order_rows = _read_csv(Path(args.orders), {"order_no", "pay_status", "paid_at"})
    reg_rows = _read_csv(Path(args.registrations), {"order_no", "status"})
    registrations: dict[str, list[str]] = defaultdict(list)
    for row in reg_rows:
        if row["order_no"]:
            registrations[row["order_no"]].append(row["status"] or "(状态为空)")

    candidates: dict[str, list[str]] = {}
    if args.db:
        candidates = _load_local_candidates(Path(args.db), args.tenant)

    grouped: dict[str, list[dict[str, str]]] = defaultdict(list)
    excluded: list[dict[str, str]] = []
    for row in order_rows:
        if not row.get("order_no"):
            excluded.append({"line": row["_line"], "reason": "订单号为空", **row})
            continue
        grouped[row["order_no"]].append(row)

    report: list[dict[str, Any]] = []
    for order_no, rows in sorted(grouped.items()):
        target_rows = [row for row in rows if _month_of(row.get("paid_at", "")) == target_month]
        known_months = {_month_of(row.get("paid_at", "")) for row in rows}
        known_months.discard("")
        first = (target_rows or rows)[0]
        status_rows = target_rows or rows
        statuses = sorted({_norm(row["pay_status"]) for row in status_rows if row.get("pay_status")})
        if not target_rows and not known_months:
            classification = "SOURCE_DATE_UNKNOWN_REVIEW"
        elif not target_rows:
            classification = "SOURCE_OUT_OF_SCOPE_MONTH"
        elif any(_is_refund(row) for row in target_rows):
            classification = "SOURCE_REFUND_OR_CANCEL"
        elif not any(status in PAID_VALUES for status in statuses):
            classification = "SOURCE_NOT_CONFIRMED_PAID"
        elif any(status in ACTIVE_REGISTRATION_VALUES for status in
                 (_norm(s) for s in registrations.get(order_no, []))):
            classification = "BACKEND_HAS_ACTIVE_REGISTRATION"
        elif registrations.get(order_no):
            classification = "BACKEND_HAS_OTHER_HISTORY_REVIEW"
        else:
            classification = "NO_BACKEND_REGISTRATION_REVIEW"

        conflict_fields = []
        for field in ("paid_at", "device_no", "customer_name", "source_type"):
            values = sorted({row.get(field, "") for row in rows if row.get(field, "")})
            if len(values) > 1:
                conflict_fields.append(field)

        report.append({
            "order_no": order_no,
            "scope_month": target_month,
            "pay_status": " | ".join(sorted({row.get("pay_status", "") for row in rows})),
            "paid_at": first.get("paid_at", ""),
            "device_no": first.get("device_no", ""),
            "customer_name": first.get("customer_name", ""),
            "source_type": first.get("source_type", ""),
            "refund_status": " | ".join(sorted({row.get("refund_status", "") for row in rows})),
            "source_rows": len(rows),
            "source_conflict": ",".join(conflict_fields),
            "registration_count": len(registrations.get(order_no, [])),
            "registration_statuses": " | ".join(registrations.get(order_no, [])),
            "local_candidates": " | ".join(candidates.get(order_no, [])),
            "review_class": classification,
            "action": (
                "逐笔核对聊天引导/付款时间/证据/退款后再决定"
                if classification in {"NO_BACKEND_REGISTRATION_REVIEW", "BACKEND_HAS_OTHER_HISTORY_REVIEW"}
                else "核实支付时间；月份无法确认，不纳入上月漏登记候选"
                if classification == "SOURCE_DATE_UNKNOWN_REVIEW"
                else "不属于目标自然月，不纳入本次漏登记核验"
                if classification == "SOURCE_OUT_OF_SCOPE_MONTH"
                else "无需作为漏登记候选；核对源数据与登记状态"
            ),
        })

    out = Path(args.out)
    fields = [
        "order_no", "scope_month", "pay_status", "paid_at", "device_no", "customer_name", "source_type",
        "refund_status", "source_rows", "source_conflict", "registration_count",
        "registration_statuses", "local_candidates", "review_class", "action",
    ]
    _write_csv(out, report, fields)
    if excluded:
        _write_csv(out.with_name(out.stem + "_excluded.csv"), excluded,
                   ["line", "reason", "order_no", "pay_status", "paid_at", "device_no",
                    "customer_name", "source_type", "refund_status"])

    counts: dict[str, int] = defaultdict(int)
    for row in report:
        counts[row["review_class"]] += 1
    print(f"核验自然月: {target_month}")
    print(f"订单数: {len(report)}")
    for label, count in sorted(counts.items()):
        print(f"{label}: {count}")
    print(f"无登记记录待核验: {counts['NO_BACKEND_REGISTRATION_REVIEW']}")
    print(f"有其他登记历史待核验: {counts['BACKEND_HAS_OTHER_HISTORY_REVIEW']}")
    print(f"报告: {out.resolve()}")
    if excluded:
        print(f"源数据异常/未确认付款: {out.with_name(out.stem + '_excluded.csv').resolve()}")
    print("注意: 本报告只做对拍，不判定业绩可提交，也不会修改数据库或提交登记。")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(
        description="只读对拍已支付订单与售后登记，生成漏登记候选核验 CSV"
    )
    parser.add_argument("--orders", required=True, help="源端已支付订单 CSV（导出全部状态，至少含订单号、支付状态）")
    parser.add_argument("--registrations", required=True, help="售后登记 CSV（导出全部申请状态，至少含订单号、登记状态）")
    parser.add_argument("--out", required=True, help="输出审计 CSV 路径")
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
