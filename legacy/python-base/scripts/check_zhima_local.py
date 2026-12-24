"""只读检查芝麻桌面端（客服小助手/芝麻工作台）本地 API。

用法：
    .venv/Scripts/python.exe python/scripts/check_zhima_local.py
    .venv/Scripts/python.exe python/scripts/check_zhima_local.py --device-no 55041277 --orders
    .venv/Scripts/python.exe python/scripts/check_zhima_local.py --device-no 55041277 --json > report.json

只读：不会调用任何业绩登记、退款或其他写入接口。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.connectors import ZhimaLocalConnector, load_connector_config  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="检查芝麻桌面端本地只读 API")
    parser.add_argument("--device-no", default="", help="可选：查询指定设备号")
    parser.add_argument("--orders", action="store_true", help="同时查询该设备的订单")
    parser.add_argument("--json", action="store_true", help="只输出 JSON")
    args = parser.parse_args()

    connector = ZhimaLocalConnector(load_connector_config().get("zhima_local") or {})
    report: dict[str, Any] = {
        "health": connector.health(),
        "sessions": connector.sessions(),
    }
    if args.device_no:
        report["device"] = connector.query_device(args.device_no)
        if args.orders:
            report["orders"] = connector.query_orders(args.device_no)

    if not args.json:
        health = report["health"]
        sessions = report["sessions"]
        print(f"本地服务: {'可用' if health.get('ok') else '不可用'} ({health.get('base_url', '')})")
        print(f"令牌来源: {health.get('token_source') or sessions.get('token_source') or '未找到'}")
        print(
            "会话: 奇成=%s, 售后=%s"
            % (
                "已登录" if sessions.get("qicheng", {}).get("logged_in") else "未登录",
                "已登录" if sessions.get("aftersales", {}).get("logged_in") else "未登录",
            )
        )
        if "device" in report:
            print(f"设备查询: {'成功' if report['device'].get('ok') else report['device'].get('error', '失败')}")
        if "orders" in report:
            print(f"订单查询: {'成功' if report['orders'].get('ok') else report['orders'].get('error', '失败')}")
        print("详细结果请加 --json。")
    else:
        print(json.dumps(report, ensure_ascii=False, indent=2))

    return 0 if report["health"].get("ok") and report["sessions"].get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
