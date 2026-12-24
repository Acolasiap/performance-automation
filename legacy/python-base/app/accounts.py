"""账号识别：双击打开后，直接读这台机器上「已经登录」的芝麻账号和售后账号。

售后账号来源优先级：
1. 本机「芝麻助手/芝麻工作台」的售后 web 会话（cookie）→ GET /api/auth/me/ 拿真实账号；
2. 取不到时退回 connectors.yaml / .env 里配置的账号（并在界面标注「配置文件」）。

这样每台机器显示的都是它自己的登录人，安装包里不再需要带任何账号。
"""
from __future__ import annotations

import os
import threading
import time
from typing import Any

from . import local_session

DETECT_TTL = 60.0
# 没抓全（没登录/芝麻助手没起）时只缓存 10 秒：用户登录完不用等一分钟才显示
FAIL_TTL = 10.0
SOURCE_SESSION = "本机登录"
SOURCE_CONFIG = "配置文件"
SOURCE_KEFU_PAGE = "客服页"
SOURCE_NONE = "未获取"

_lock = threading.Lock()
_cache: dict[str, Any] = {"at": 0.0, "data": None}


def _aftersales_via_cookie(cookie: str) -> dict[str, Any]:
    """用本机会话查售后当前登录人（只读）。失败返回 ok=False，不抛异常。"""
    from .connectors.aftersales import AftersalesConnector
    from .connectors.config import load_connector_config

    try:
        cfg = dict((load_connector_config().get("aftersales") or {}))
    except Exception:
        cfg = {}
    cfg.update({"cookie": cookie, "cookie_auth": True, "auth_source": "session", "timeout": 10})
    try:
        info = AftersalesConnector(cfg).operator()
    except Exception as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    username = str(info.get("username") or "")
    if not username:
        return {"ok": False, "error": "售后会话未返回账号"}
    return {"ok": True, **info}


def _aftersales_via_config() -> dict[str, Any]:
    from .connectors.config import load_connector_config

    try:
        username = str((load_connector_config().get("aftersales") or {}).get("username") or "")
    except Exception:
        username = ""
    if not username:
        return {"ok": False, "error": "未配置售后账号"}
    return {"ok": True, "username": username, "name": "", "groupName": "", "role": "", "displayName": ""}


def detect(force: bool = False) -> dict[str, Any]:
    """返回 {zhima, aftersales}；带 60 秒缓存，界面轮询不会每次打远端。"""
    now = time.time()
    with _lock:
        cached = _cache.get("data")
        if not force and cached:
            ttl = DETECT_TTL if cached.get("resolved") else FAIL_TTL
            if now - float(_cache.get("at") or 0) < ttl:
                return dict(cached)

    # ---- 芝麻（客服在线账号）----
    local = local_session.qicheng_account(force=force)
    zhima: dict[str, Any] = {
        "name": "",
        "user_id": "",
        "source": SOURCE_NONE,
        "logged_in": bool(local.get("logged_in")),
    }
    display = str(local.get("display_name") or "")
    if local.get("logged_in"):
        zhima["name"] = _name_from_display(display)
        zhima["user_id"] = str(local.get("account") or "")
        zhima["source"] = SOURCE_SESSION
        zhima["display_name"] = display

    # ---- 售后 ----
    aftersales: dict[str, Any] = {
        "username": "",
        "name": "",
        "group": "",
        "role": "",
        "source": SOURCE_NONE,
        "logged_in": False,
    }
    cookie = local_session.aftersales_cookie(force=force)
    if cookie:
        info = _aftersales_via_cookie(cookie)
        if info.get("ok"):
            aftersales.update(
                {
                    "username": str(info.get("username") or ""),
                    "name": str(info.get("name") or ""),
                    "group": str(info.get("groupName") or ""),
                    "role": str(info.get("role") or ""),
                    "source": SOURCE_SESSION,
                    "logged_in": True,
                }
            )
        else:
            aftersales["error"] = str(info.get("error") or "")

    if not aftersales["username"]:
        # 默认策略（session）下不再拿配置账号当"当前登录"，没登录就显示未登录
        if str(os.environ.get("AFTERSALES_AUTH") or "session").strip().lower() == "session":
            aftersales["source"] = "未登录"
        else:
            fallback = _aftersales_via_config()
            if fallback.get("ok"):
                aftersales.update(
                    {
                        "username": str(fallback.get("username") or ""),
                        "name": str(fallback.get("name") or ""),
                        "source": SOURCE_CONFIG,
                        "logged_in": False,
                    }
                )

    resolved = bool(zhima.get("name")) and bool(aftersales.get("logged_in"))
    data = {
        "ok": True,
        "zhima": zhima,
        "aftersales": aftersales,
        "resolved": resolved,
        "checked_at": now,
    }
    with _lock:
        _cache["data"] = data
        _cache["at"] = now
    return dict(data)


def _name_from_display(display: str) -> str:
    """「√芝麻在线客服（周小婷）」→ 周小婷；别把整串塞进界面。"""
    text = display.strip()
    if "（" in text and text.endswith("）"):
        return text[text.rfind("（") + 1 : -1].strip()
    if "(" in text and text.endswith(")"):
        return text[text.rfind("(") + 1 : -1].strip()
    return text


def invalidate() -> None:
    with _lock:
        _cache["at"] = 0.0
        _cache["data"] = None
    local_session.invalidate()
