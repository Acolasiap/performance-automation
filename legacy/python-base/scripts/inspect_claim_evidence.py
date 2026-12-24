#!/usr/bin/env python
"""只读：查看售后系统里某订单已提交的业绩申请记录及附件数量/名称。

用法：
    .venv/Scripts/python.exe python/scripts/inspect_claim_evidence.py --order MH26112802184821455
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.connectors import AftersalesConnector, load_connector_config  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--order", required=True)
    args = ap.parse_args()

    c = AftersalesConnector(load_connector_config().get("aftersales"))
    if c.mode == "mock":
        print("connector 为 mock 模式，无法查真实数据")
        return 2
    auth = c.authenticate()
    if not auth.get("ok"):
        print("认证失败:", auth.get("error"))
        return 2

    data = c.query_registration_state(args.order)
    print(json.dumps(data, ensure_ascii=False, indent=2)[:6000])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
