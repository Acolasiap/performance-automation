#!/usr/bin/env python
"""把 1.1.27 之前没记操作人的历史业绩，补上账号（默认只预演）。

背景：1.1.27 起「已提交/失败」列表按当前登录售后账号过滤。老记录没有 `operator_username`，
默认视图就看不到它们。这些单实际上是当年用 `.env` 里那个售后账号提交的（当时还没有会话认证），
所以可以按配置账号回填。

用法：
    # 预演（只看会改多少条，不写库）
    python python/scripts/backfill_registration_operator.py

    # 真写
    python python/scripts/backfill_registration_operator.py --yes

    # 指定账号（不给就像上面那样用 connectors.yaml / .env 里的账号）
    python python/scripts/backfill_registration_operator.py --account 16620771302 --name 历史账号 --yes

注意：脚本只改 `operator_username=''` 的行，已记录账号的不会被动。
"""
from __future__ import annotations

import argparse
import os
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def db_path() -> Path:
    env = os.environ.get("WORKBENCH_DATA_DIR")
    base = Path(env) if env else ROOT.parent / "data"
    return base / "workbench.sqlite3"


def configured_account() -> str:
    from app.connectors.config import load_connector_config

    try:
        return str((load_connector_config().get("aftersales") or {}).get("username") or "")
    except Exception:
        return ""


def main() -> int:
    parser = argparse.ArgumentParser(description="回填历史业绩的操作人账号")
    parser.add_argument("--account", default="", help="要回填的售后账号（默认读配置）")
    parser.add_argument("--name", default="历史（配置账号）", help="显示用的名字，默认「历史（配置账号）」")
    parser.add_argument("--yes", action="store_true", help="确认写库；不加只预演")
    args = parser.parse_args()

    account = args.account.strip() or configured_account()
    if not account:
        print("✗ 拿不到账号：请用 --account 指定，或在 .env 里配 AFTERSALES_USERNAME")
        return 2

    path = db_path()
    if not path.exists():
        print(f"✗ 数据库不存在：{path}")
        return 2

    conn = sqlite3.connect(path)
    rows = conn.execute(
        """
        SELECT status, COUNT(*) FROM claim_registrations
        WHERE target_system='aftersales' AND mode='submit' AND COALESCE(operator_username, '')=''
        GROUP BY status
        """
    ).fetchall()
    total = sum(int(r[1]) for r in rows)
    print(f"库：{path}")
    print(f"待回填：{total} 条  →  账号 {account}")
    for status, count in rows:
        print(f"  - {status}: {count}")

    if not total:
        print("没有需要回填的记录。")
        return 0

    if not args.yes:
        print("\n预演结束，未写库。确认无误后加 --yes 重跑。")
        return 0

    cur = conn.execute(
        """
        UPDATE claim_registrations
        SET operator_username=?, operator_name=?
        WHERE target_system='aftersales' AND mode='submit' AND COALESCE(operator_username, '')=''
        """,
        (account, args.name),
    )
    conn.commit()
    print(f"\n✓ 已回填 {cur.rowcount} 条")
    conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
