"""自动巡检的本地设置（无需重启即可生效）。

存放位置与应用数据目录一致：`%APPDATA%\\own-workbench\\data\\auto_settings.json`。
- `range_from` / `range_to`：抓取客户的时间范围（按会话最后消息时间）。
- `star_color`：界面固定的星标颜色（黄/红/绿/蓝/紫之一），`any` 表示不限。
- `target_batch` / `target_base`：本班次目标与基线。
- `shift_date`：本班核算日。应用启动时才推进到当天；跨零点但窗口没关则保持旧值，
  等用户关闭并重新打开应用（下次启动）才清零，符合「00 点后窗口没关就延后清零」。
"""
from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path
from typing import Any

from .db import DATA_DIR

SETTINGS_PATH = DATA_DIR / "auto_settings.json"

# target_batch：本班次目标单量（0=不限）；target_base：点按钮那一刻的今日已提交数。
# 计数口径只认「成功提交」的业绩，截图/失败/跳过都不计数。
# 达标条件 = 今日已提交 - target_base >= target_batch，
# 所以「50 单」做完之后再点一次「50 单」= 再来 50 单，接着后面的客户继续跑。
DEFAULTS: dict[str, Any] = {"range_from": "", "range_to": "", "cursor": 0,
                            "paused": False, "target_batch": 0, "target_base": 0,
                            "star_color": "#FF9900", "shift_date": "",
                            "browser_mode": "embedded",
                            # 仅预演：勾选后后台巡检也只截图不提交（界面勾选框实时生效）
                            "auto_dry_run": False}
INT_KEYS = {"cursor", "target_batch", "target_base"}


def _as_int(value: Any) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


def load() -> dict[str, Any]:
    data = dict(DEFAULTS)
    try:
        raw = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            # 兼容旧版「今日目标」字段：target_daily 等价于 base=0 的本班次目标，
            # 这样热更到本班次口径时不会把正在跑的目标丢掉
            legacy = "target_batch" not in raw and "target_daily" in raw
            for key in DEFAULTS:
                if legacy and key in ("target_batch", "target_base"):
                    continue
                value = raw.get(key)
                if key == "paused":
                    data[key] = bool(value)
                elif key in INT_KEYS:
                    data[key] = _as_int(value)
                elif isinstance(value, str):
                    data[key] = value.strip()
            if legacy:
                data["target_batch"] = _as_int(raw.get("target_daily"))
                data["target_base"] = 0
    except FileNotFoundError:
        pass
    except Exception:
        # 配置文件损坏时不阻断巡检，按默认（当月）处理
        pass
    return data


def save(patch: dict[str, Any]) -> dict[str, Any]:
    data = load()
    for key in DEFAULTS:
        if key not in patch:
            continue
        value = patch.get(key)
        if key == "paused":
            data[key] = bool(value)
        elif key in INT_KEYS:
            data[key] = _as_int(value)
        else:
            data[key] = str(value or "").strip()
    SETTINGS_PATH.parent.mkdir(parents=True, exist_ok=True)
    SETTINGS_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return data


def rollover_shift_if_needed() -> bool:
    """应用启动时推进班次；窗口没关时不会调用，因此跨零点不清零。

    返回 True 表示发生了换班（计数与目标基线已重置）。
    """
    today = datetime.now().strftime("%Y-%m-%d")
    cfg = load()
    if str(cfg.get("shift_date") or "") == today:
        return False
    save({"shift_date": today, "target_batch": 0, "target_base": 0})
    return True


def range_label(data: dict[str, Any] | None = None) -> str:
    """给日志/界面用的简短描述，例如 `11-25~11-29` 或 `当月`。"""
    item = data or load()
    start = str(item.get("range_from") or "")
    end = str(item.get("range_to") or "")
    if not start and not end:
        return "当月"
    return f"{start[5:] or '不限'}~{end[5:] or '至今'}"
