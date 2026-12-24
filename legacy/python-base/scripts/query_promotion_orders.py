#!/usr/bin/env python
"""查询售后系统推广订单（只读）。

用法：
    .venv/Scripts/python.exe python/scripts/query_promotion_orders.py --keyword 8986062468002558144
    .venv/Scripts/python.exe python/scripts/query_promotion_orders.py --keyword 53358144 --json
    .venv/Scripts/python.exe python/scripts/query_promotion_orders.py --keyword 8986062468002558144 --mh-only

本地 HTTP 接口（仅监听 127.0.0.1）：
    .venv/Scripts/python.exe python/scripts/query_promotion_orders.py --serve --port 8768
    curl "http://127.0.0.1:8768/api/promotion-orders?keyword=8986062468002558144"

只查询，不写入任何外部系统。
"""
from __future__ import annotations

import argparse
import json
import sys
import urllib.parse
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.connectors import AftersalesConnector, load_connector_config  # noqa: E402


def _first(item: dict[str, Any], *keys: str, default: Any = "") -> Any:
    for key in keys:
        value = item.get(key)
        if value is not None and value != "":
            return value
    return default


def _claim_state(item: dict[str, Any]) -> tuple[str, bool]:
    """返回 (业绩申请状态, 是否已申请过单业绩)。"""
    flags = item.get("claimFlags") if isinstance(item.get("claimFlags"), dict) else {}
    status = str(item.get("applicationStatus") or "")
    if item.get("hasDisputedClaim"):
        return (status or "disputed") + "|争议", True
    if item.get("hasApprovedClaim") or flags.get("hasApprovedClaim"):
        return (status or "approved") + "|已通过", True
    if item.get("hasPendingClaim") or flags.get("hasPendingClaim"):
        return (status or "pending") + "|审核中", True
    if item.get("hasSingleClaimApplied") or item.get("hasDoubleClaimApplied"):
        return (status or "applied") + "|已申请", True
    return (status or "none") + "|未申请", False


def query_promotion_orders(keyword: str, page: int = 1, page_size: int = 15, wait: int = 35) -> dict[str, Any]:
    keyword = (keyword or "").strip()
    if not keyword:
        return {"ok": False, "error": "缺少 keyword（设备号 / ICCID / 手机号）"}

    connector = AftersalesConnector(load_connector_config().get("aftersales"))
    if connector.mode == "mock":
        return {
            "ok": False,
            "error": "售后连接器当前为 mock 模式，查不到真实订单；请检查 .env 中 AFTERSALES_MODE=http",
        }

    auth = connector.authenticate()
    if not auth.get("ok"):
        return {"ok": False, "error": f"售后认证失败：{auth.get('error', '')}"}

    result = connector.query_promotion_orders(keyword, page, page_size, max_wait_seconds=wait)
    if not result.get("ok"):
        return {"ok": False, "error": result.get("error") or "推广订单查询失败"}

    orders = []
    for item in result.get("items") or []:
        state, applied = _claim_state(item)
        orders.append(
            {
                "orderNo": str(_first(item, "orderNo", "merchantOrderNo", "id")),
                "merchantOrderNo": str(_first(item, "merchantOrderNo", "orderNo")),
                "deviceNo": str(_first(item, "deviceNo", "device", "iccid")),
                "productName": str(_first(item, "productName")),
                "orderAmount": _first(item, "orderAmount", default=None),
                "orderStatus": str(_first(item, "orderStatus")),
                "payMethod": str(_first(item, "payMethod")),
                "paidAt": str(_first(item, "paidAt")),
                "applicationStatus": state,
                "alreadyApplied": applied,
                "isRefunded": bool(item.get("isRefunded")),
            }
        )

    return {
        "ok": True,
        "keyword": keyword,
        "total": result.get("total"),
        "page": result.get("page", page),
        "pageSize": result.get("pageSize", page_size),
        "queriedAt": result.get("queriedAt") or datetime.now().isoformat(timespec="seconds"),
        "originAvailable": result.get("originAvailable"),
        "count": len(orders),
        "orders": orders,
    }


def print_table(payload: dict[str, Any], mh_only: bool) -> None:
    print(f"关键词: {payload['keyword']}  总数: {payload.get('total')}  "
          f"第 {payload.get('page')} 页 / 每页 {payload.get('pageSize')}  返回: {payload['count']}")
    orders = payload["orders"]
    if mh_only:
        orders = [o for o in orders if o["orderNo"].startswith("MH")]
        print(f"仅显示 MH 开头订单: {len(orders)} 条")
    if not orders:
        print("没有匹配的推广订单。")
        return
    print()
    print(f"{'订单号':<24} {'设备号':<12} {'金额':>8}  {'支付时间':<22} {'业绩申请':<22} 商品")
    print("-" * 120)
    for o in orders:
        amount = "" if o["orderAmount"] is None else f"{float(o['orderAmount']):.2f}"
        print(
            f"{o['orderNo']:<24} {o['deviceNo']:<12} {amount:>8}  "
            f"{o['paidAt']:<22} {o['applicationStatus']:<22} {o['productName'][:28]}"
        )
    print()
    print("提示：MH 开头为售后推广订单号，可用于业绩登记；已申请过的订单不要重复提交。")


def make_handler(wait: int) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def _send(self, status: int, payload: dict[str, Any]) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            params = urllib.parse.parse_qs(parsed.query)
            if parsed.path == "/api/health":
                self._send(200, {"ok": True, "service": "promotion-order-query"})
                return
            if parsed.path != "/api/promotion-orders":
                self._send(404, {"ok": False, "error": "not found"})
                return
            keyword = (params.get("keyword") or [""])[0]
            try:
                page = int((params.get("page") or ["1"])[0])
                page_size = int((params.get("pageSize") or ["15"])[0])
            except ValueError:
                self._send(400, {"ok": False, "error": "page/pageSize 必须是整数"})
                return
            page = max(1, min(page, 100))
            page_size = max(1, min(page_size, 100))
            payload = query_promotion_orders(keyword, page, page_size, wait)
            self._send(200 if payload.get("ok") else 502, payload)

        def log_message(self, fmt: str, *args: Any) -> None:
            sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    return Handler


def main() -> int:
    parser = argparse.ArgumentParser(description="查询售后系统推广订单（只读）")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--keyword", help="设备号 / ICCID / 手机号")
    mode.add_argument("--serve", action="store_true", help="启动本地 HTTP 查询接口")
    parser.add_argument("--page", type=int, default=1)
    parser.add_argument("--page-size", type=int, default=15)
    parser.add_argument("--wait", type=int, default=35, help="异步查询最长等待秒数")
    parser.add_argument("--json", action="store_true", help="以 JSON 输出")
    parser.add_argument("--mh-only", action="store_true", help="仅显示 MH 开头的推广订单")
    parser.add_argument("--port", type=int, default=8768, help="--serve 模式监听端口")
    args = parser.parse_args()

    if args.serve:
        server = ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(args.wait))
        print(f"本地查询接口已启动: http://127.0.0.1:{args.port}/api/promotion-orders?keyword=设备号")
        print("按 Ctrl+C 停止。")
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            server.server_close()
        return 0

    payload = query_promotion_orders(args.keyword, args.page, args.page_size, args.wait)
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    elif not payload.get("ok"):
        print(f"查询失败：{payload.get('error')}", file=sys.stderr)
    else:
        print_table(payload, args.mh_only)
    return 0 if payload.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
