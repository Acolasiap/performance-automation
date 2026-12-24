"""本机登录态：读「芝麻助手 / 芝麻工作台」暴露的本地只读接口。

为什么单独一层：
- 打包后每台机器的客服账号不同，安装包里写死的售后账号没有意义；
- 本机应用（127.0.0.1:9900）已经暴露了「当前登录的芝麻账号」和「售后 web 会话」，
  直接拿来用，就不需要把账号密码随包分发，也不会把别人的账号显示在自己机器上。

安全约定：
- cookie 只在内存里传给连接器，**不落盘、不写日志、不进 HTTP 响应**；
- 对外的会话展示仍然走 `_sanitize_session`（只有数量，没有值）。
"""
from __future__ import annotations

import threading
import time
from typing import Any

# 本机接口很快（毫秒级），但 accounts() 会被界面每 3 秒轮询一次，缓存一下别打爆
ACCOUNT_TTL = 60.0
COOKIE_TTL = 300.0
LOCAL_BASE_URL = "http://127.0.0.1:9900"

_lock = threading.Lock()
_cache: dict[str, Any] = {
    "account_at": 0.0,
    "account": None,
    "cookie_at": 0.0,
    "cookie": "",
}


def _client():
    """轻量构造连接器：只连本机，不读 connectors.yaml（避免与 config 循环引用）。"""
    from .connectors.zhima_local import ZhimaLocalConnector

    return ZhimaLocalConnector(
        {
            "mode": "http",
            "base_url": LOCAL_BASE_URL,
            # 本机接口平时毫秒级，但芝麻助手在做重活时会卡几秒，别用 5 秒硬卡
            "timeout": 8,
            "no_proxy": True,
        }
    )


def qicheng_account(force: bool = False) -> dict[str, Any]:
    """本机当前登录的芝麻账号。取不到时 ok=False，调用方自己决定怎么兜底。"""
    now = time.time()
    with _lock:
        cached = _cache.get("account")
        if not force and cached and now - float(_cache.get("account_at") or 0) < ACCOUNT_TTL:
            return dict(cached)

    try:
        result = _client().qicheng_account()
    except Exception as exc:  # 本机应用没启动 / 端口占用 / 令牌失效
        result = {"ok": False, "logged_in": False, "error": f"{type(exc).__name__}: {exc}"}

    with _lock:
        _cache["account"] = result
        _cache["account_at"] = now
    return dict(result)


def aftersales_cookie(force: bool = False) -> str:
    """本机售后 web 会话的 Cookie 头；没登录返回空串。"""
    now = time.time()
    with _lock:
        if not force and now - float(_cache.get("cookie_at") or 0) < COOKIE_TTL:
            return str(_cache.get("cookie") or "")

    try:
        cookie = _client().aftersales_cookie_header()
    except Exception:
        cookie = ""

    with _lock:
        _cache["cookie"] = cookie
        _cache["cookie_at"] = now
    return cookie


def invalidate(cookie_only: bool = False) -> None:
    """cookie 失效时强制下次重读；账号缓存一起清也可以。"""
    with _lock:
        _cache["cookie_at"] = 0.0
        _cache["cookie"] = ""
        if not cookie_only:
            _cache["account_at"] = 0.0
            _cache["account"] = None
