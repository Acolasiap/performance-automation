"""版本号来源：优先 python/VERSION（热更包与部署包都带），再回退 package.json。

打包后 PROJECT_ROOT 是 code 目录，没有 package.json；只读 package.json 会让
health 永远显示壳版本，和热更后的真实代码版本对不上。
"""
from __future__ import annotations

import json
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def read_app_version() -> str:
    version_file = PROJECT_ROOT / "python" / "VERSION"
    try:
        version = version_file.read_text(encoding="utf-8").strip()
        if version:
            return version
    except OSError:
        pass
    try:
        payload = json.loads((PROJECT_ROOT / "package.json").read_text(encoding="utf-8"))
        version = str(payload.get("version", "")).strip()
        if version:
            return version
    except (OSError, ValueError):
        pass
    return "0.0.0"


APP_VERSION = read_app_version()
