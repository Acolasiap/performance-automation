#!/usr/bin/env python
"""对指定候选执行一次业绩提交（用户确认后使用）。

用法：
    python/scripts/submit_one.py --candidate cc-xxxx [--dry-run]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.claim import registration  # noqa: E402

TENANT = "t-demo"
ACTOR = "auto-evidence"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--candidate", required=True)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    preview = registration.build_registration_preview(TENANT, args.candidate, ACTOR)
    print("ok=", preview.get("ok"), "blockers=", preview.get("blockers"))
    print("device=", preview.get("device_no"), "order=", preview.get("order_no"))
    files = ((preview.get("payload") or {}).get("files")) or []
    print("files=", [f.get("fileName") for f in files], "count=", len(files))
    if not preview.get("ok"):
        print(json.dumps(preview, ensure_ascii=False)[:800])
        return 1
    if args.dry_run:
        print("dry-run 结束，未写入")
        return 0

    result = registration.submit_registration(TENANT, args.candidate, ACTOR, True, False)
    print(json.dumps({k: result.get(k) for k in ("ok", "error", "response", "status")}, ensure_ascii=False, indent=2)[:1200])
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
