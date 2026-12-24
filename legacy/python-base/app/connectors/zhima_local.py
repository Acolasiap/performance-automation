from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path
from typing import Any

from .base import BaseConnector, ConnectorError


class ZhimaLocalConnector(BaseConnector):
    """芝麻桌面端本地只读连接器。

    对接 127.0.0.1:9900 的本机业务 API（X-Zhima-Token 鉴权），仅暴露状态、
    会话和设备/订单查询，不包含任何写入能力。令牌优先取运行时安装目录，
    避免把凭据写进项目文件：

      1. %LOCALAPPDATA%/芝麻工作台/api_token.json
      2. %LOCALAPPDATA%/芝麻助手/api_token.json

    取消星标不走这里：starFix 依赖浏览器同源登录态，继续沿用一键 CDP 脚本。
    """

    READ_ONLY_POST_PATHS = {"/api/v2/qicheng/orders"}

    def __init__(self, config: dict[str, Any] | None = None):
        super().__init__("zhima_local", config)
        if not self.base_url:
            self.base_url = "http://127.0.0.1:9900"
        self.headers.setdefault("X-Zhima-Shell", "1")
        self.token = str(self.config.get("token") or "").strip()
        self.token_source = "config" if self.token else ""
        self._token_resolved = bool(self.token)
        self._last_error = ""
        if self.token:
            self.headers["X-Zhima-Token"] = self.token

        local_appdata = str(os.getenv("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
        self.token_candidates = [
            Path(local_appdata) / "芝麻工作台" / "api_token.json",
            Path(local_appdata) / "芝麻助手" / "api_token.json",
        ]

    @staticmethod
    def _read_token_file(path: Path) -> str:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return ""
        token = str(data.get("token") or "").strip() if isinstance(data, dict) else ""
        return token if len(token) >= 16 else ""

    def _all_token_files(self) -> list[tuple[str, str]]:
        """返回 [(token, 来源路径)]，按 mtime 倒序（新授权优先）。"""
        found: list[tuple[float, str, str]] = []
        for candidate in self.token_candidates:
            token = self._read_token_file(candidate)
            if not token:
                continue
            try:
                mtime = candidate.stat().st_mtime
            except OSError:
                mtime = 0.0
            found.append((mtime, token, str(candidate)))
        found.sort(key=lambda x: -x[0])
        return [(t, src) for _, t, src in found]

    def _verify_token(self, token: str, session_path: str) -> tuple[bool, str]:
        """逐个校验 token：9900 失效时返回 HTTP200 + {"ok":false}，必须看 ok 字段。"""
        self.headers["X-Zhima-Token"] = token
        try:
            res = self.get(session_path)
        except ConnectorError as exc:
            return False, str(exc)
        if not res.get("ok", True):
            return False, str(res.get("error") or "本地 API 令牌无效")
        return True, ""

    def _ensure_token(self) -> bool:
        if self.mode == "mock":
            return True
        session_path = self.path("qicheng_session", "/api/v2/qicheng/session")
        used = str(self.headers.get("X-Zhima-Token") or "")
        all_tokens = self._all_token_files()

        # 已解析成功 + 当前用的 token 仍在候选里且校验过 → 复用（避免每次请求都校验）
        if self._token_resolved and used and any(used == t for t, _ in all_tokens):
            return True

        # 逐个验证所有候选，用第一个有效的。
        # 2026-12-07 实测：芝麻助手(8/14)的 token 有效，芝麻工作台(11/27)的失效；
        # 只按 mtime 取最新的会选中失效那个 → 抓不到售后账号。必须逐个试。
        last_error = "未找到可用的本地 API 令牌"
        for token, source in all_tokens:
            ok, err = self._verify_token(token, session_path)
            if ok:
                self.token_source = source
                self._token_resolved = True
                self._last_error = ""
                return True
            last_error = err

        self.headers.pop("X-Zhima-Token", None)
        self._token_resolved = False
        self._last_error = last_error
        return False

    def authenticate(self) -> dict[str, Any]:
        if self.mode == "mock":
            self._authenticated = True
            return {"ok": True, "mode": "mock", "token_source": "mock"}
        ok = self._ensure_token()
        self._authenticated = ok
        if not ok:
            # 令牌失效 → 之前缓存的售后 cookie 也不可信，清掉，
            # 这样用户重新授权后下一次就能立刻拿到新会话（2026-12-07）
            try:
                from .. import local_session
                local_session.invalidate(cookie_only=True)
            except Exception:
                pass
        return {
            "ok": ok,
            "mode": self.mode,
            "token_source": self.token_source if ok else "",
            "error": "" if ok else (self._last_error or "未找到可用的本地 API 令牌"),
        }

    def configured(self) -> bool:
        return bool(self.base_url) and (self.mode == "mock" or self._ensure_token())

    def _mock_get(self, path: str, params: dict[str, Any]) -> dict[str, Any]:
        if path.rstrip("/").endswith("/status"):
            return {"ok": True, "ready": True, "runMode": "offline", "erpAvailable": True, "mock": True}
        if "session" in path:
            return {"ok": True, "logged_in": False, "mock": True}
        if path.rstrip("/").endswith("/query"):
            return {"ok": True, "device": {}, "cards": [], "mock": True, "params": params}
        return {"ok": True, "mock": True, "path": path, "params": params}

    @staticmethod
    def _sanitize_session(raw: dict[str, Any]) -> dict[str, Any]:
        out = dict(raw)
        for key in ("cookies", "cookie", "token", "access_token", "password", "credentials"):
            if key not in out:
                continue
            value = out.pop(key)
            out[f"{key}_count"] = len(value) if isinstance(value, (list, dict, str)) else 0
            out[f"{key}_redacted"] = True
        return out

    def status(self) -> dict[str, Any]:
        return self.get(self.path("status", "/status"))

    def _raw_get(self, path: str) -> dict[str, Any]:
        """原样读本机接口（可能含 cookie）。

        只给 local_session 取会话用：返回值**不要**进日志、不要进 HTTP 响应。
        对外展示一律走下面的 _sanitize_session 版本。
        """
        if self.mode == "mock":
            return {"ok": True, "logged_in": False, "mock": True}
        return self.get(path)

    def _ready(self) -> bool:
        """拿令牌 + 校验；本机接口偶尔慢半拍，失败再来一次，别一次超时就当没登录。"""
        if self.configured():
            return True
        self._token_resolved = False
        self.headers.pop("X-Zhima-Token", None)
        return self.configured()

    def qicheng_account(self) -> dict[str, Any]:
        """本机芝麻账号（客服在线账号）：account 是手机号，display_name 形如「√芝麻在线客服（张三）」。"""
        if not self._ready():
            return {"ok": False, "logged_in": False, "error": self._last_error or "本机芝麻助手未授权"}
        try:
            raw = self._raw_get(self.path("qicheng_session", "/api/v2/qicheng/session"))
        except ConnectorError as exc:
            self._token_resolved = False
            return {"ok": False, "logged_in": False, "error": str(exc)}
        return {
            "ok": bool(raw.get("ok", True)),
            "logged_in": bool(raw.get("logged_in")),
            "account": str(raw.get("account") or ""),
            "display_name": str(raw.get("display_name") or ""),
        }

    def aftersales_cookie_header(self) -> str:
        """本机已登录的售后 web 会话 → Cookie 头；没登录/取不到返回空串。"""
        if not self._ready():
            return ""
        try:
            raw = self._raw_get(self.path("aftersales_session", "/api/v2/aftersales/web-session"))
        except ConnectorError:
            return ""
        if not raw.get("logged_in"):
            return ""
        cookies = raw.get("cookies")
        pairs: list[str] = []
        if isinstance(cookies, dict):
            pairs = [f"{k}={v}" for k, v in cookies.items() if k]
        elif isinstance(cookies, list):
            for item in cookies:
                if isinstance(item, dict) and item.get("name"):
                    pairs.append(f"{item['name']}={item.get('value', '')}")
        return "; ".join(pairs)

    def qicheng_session(self) -> dict[str, Any]:
        return self._sanitize_session(self.get(self.path("qicheng_session", "/api/v2/qicheng/session")))

    def aftersales_session(self) -> dict[str, Any]:
        return self._sanitize_session(self.get(self.path("aftersales_session", "/api/v2/aftersales/web-session")))

    def sessions(self) -> dict[str, Any]:
        if not self.configured():
            return {"ok": False, "error": self._last_error or "本地 API 未配置或未授权"}
        try:
            return {
                "ok": True,
                "qicheng": self.qicheng_session(),
                "aftersales": self.aftersales_session(),
                "token_source": self.token_source,
            }
        except ConnectorError as exc:
            return {"ok": False, "error": str(exc), "token_source": self.token_source}

    def health(self) -> dict[str, Any]:
        report: dict[str, Any] = {
            "ok": False,
            "service": "zhima-local",
            "mode": self.mode,
            "base_url": self.base_url,
            "time": datetime.now().isoformat(timespec="seconds"),
        }
        try:
            service_status = self.status()
        except ConnectorError as exc:
            return {**report, "error": str(exc)}
        auth = self.authenticate()
        report.update(
            {
                "ok": bool(service_status.get("ok")) and bool(auth.get("ok")),
                "service_status": service_status,
                "token_source": auth.get("token_source", ""),
                "error": auth.get("error", ""),
            }
        )
        return report

    def query_device(
        self,
        device_no: str,
        openid: str = "",
        app_id: str = "",
    ) -> dict[str, Any]:
        device_no = str(device_no or "").strip()
        if not device_no:
            return {"ok": False, "error": "缺少 device_no"}
        if self.mode != "mock" and not self.configured():
            return {"ok": False, "error": self._last_error or "本地 API 未授权"}
        params: dict[str, Any] = {"device_no": device_no}
        if str(openid or "").strip():
            params["openid"] = str(openid).strip()
        if str(app_id or "").strip():
            params["app_id"] = str(app_id).strip()
        try:
            raw = self.get(self.path("device_query", "/api/v2/qicheng/query"), params)
        except ConnectorError as exc:
            message = str(exc)
            if "HTTP 401" in message:
                message = "奇成未登录或会话已失效（HTTP 401）"
            return {"ok": False, "error": message}
        return {
            "ok": bool(raw.get("ok")),
            "device_no": device_no,
            "error": str(raw.get("error") or raw.get("message") or ""),
            "response": raw,
        }

    def lookup_order_identity(
        self,
        device_no: str,
        order_no: str = "",
        app_id: str = "",
    ) -> dict[str, Any]:
        """从奇成只读订单里提取登记所需身份：openid / app_id / 卡号。

        - device_no 是查询键；order_no 用于精确匹配（有则用，没有取首单）。
        - app_id 优先用显式参数，其次配置 `app_id`，再退默认 507002（逆向 AR_CONFIG）。
        - 纯只读，不写外部；失败返回 ok=False 并带原因。
        """
        result = self.query_orders(device_no)
        if not result.get("ok"):
            return {"ok": False, "error": result.get("error", "奇成订单查询失败")}
        orders = [o for o in (result.get("orders") or []) if isinstance(o, dict)]
        if not orders:
            return {"ok": False, "error": "奇成未返回订单", "orders_count": 0}
        match: dict[str, Any] | None = None
        target = str(order_no or "").strip()
        if target:
            for row in orders:
                if str(row.get("orderNumber") or row.get("orderNo") or "").strip() == target:
                    match = row
                    break
        if match is None:
            match = orders[0]
        openid = str(match.get("openid") or "").strip()
        resolved_app = str(app_id or self.config.get("app_id") or "507002").strip()
        card_id = str(match.get("cardId") or "").strip()
        return {
            "ok": bool(openid),
            "openid": openid,
            "app_id": resolved_app,
            "card_id": card_id,
            "order_no": str(match.get("orderNumber") or match.get("orderNo") or "").strip(),
            "orders_count": len(orders),
            "source": "zhima_local",
            "error": "" if openid else "奇成订单未返回 openid",
        }

    def query_orders(self, device_no: str) -> dict[str, Any]:
        """只读订单查询；端点必须在 READ_ONLY_POST_PATHS 白名单内。"""
        device_no = str(device_no or "").strip()
        if not device_no:
            return {"ok": False, "error": "缺少 device_no"}
        path = self.path("orders_query", "/api/v2/qicheng/orders")
        if path not in self.READ_ONLY_POST_PATHS:
            return {"ok": False, "error": f"订单查询端点不在只读白名单: {path}"}
        if self.mode != "mock" and not self.configured():
            return {"ok": False, "error": self._last_error or "本地 API 未授权"}
        if self.mode == "mock":
            return {"ok": True, "device_no": device_no, "orders": [], "mock": True}
        result = self.post(path, {"device_no": device_no})
        if not result.get("ok"):
            return {"ok": False, "error": str(result.get("error") or "订单查询失败")}
        data = result.get("data") or {}
        return {
            "ok": bool(data.get("ok")),
            "device_no": device_no,
            "error": str(data.get("error") or data.get("message") or ""),
            "orders": data.get("orders") or [],
        }
