from __future__ import annotations

import base64
import hashlib
import http.cookiejar
import json
import os
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from .mock_data import aftersales_mock_get, erp_mock_get


class ConnectorError(Exception):
    pass


def _evp_bytes_to_key(password: bytes, salt: bytes, key_len: int = 32, iv_len: int = 16) -> tuple[bytes, bytes]:
    derived = b""
    block = b""
    while len(derived) < key_len + iv_len:
        block = hashlib.md5(block + password + salt).digest()
        derived += block
    return derived[:key_len], derived[key_len : key_len + iv_len]


def cryptojs_aes_encrypt(plaintext: str, passphrase: str) -> str:
    salt = os.urandom(8)
    key, iv = _evp_bytes_to_key(passphrase.encode("utf-8"), salt)
    data = plaintext.encode("utf-8")
    padding = 16 - (len(data) % 16)
    data += bytes([padding]) * padding
    encryptor = Cipher(algorithms.AES(key), modes.CBC(iv)).encryptor()
    encrypted = encryptor.update(data) + encryptor.finalize()
    return base64.b64encode(b"Salted__" + salt + encrypted).decode("ascii")


class BaseConnector:
    def __init__(self, name: str, config: dict[str, Any] | None = None):
        self.name = name
        self.config = dict(config or {})
        self.mode = str(self.config.get("mode", "mock")).lower()
        self.base_url = str(self.config.get("base_url", "")).rstrip("/")
        self.headers = {str(k): str(v) for k, v in (self.config.get("headers") or {}).items()}
        self.timeout = float(self.config.get("timeout", 15) or 15)
        self.no_proxy = str(self.config.get("no_proxy", "")).lower() in {"1", "true", "yes"}
        self.login_mode = str(self.config.get("login_mode", "json")).lower()
        self.secret_key = str(self.config.get("secret_key", ""))
        self.default_params = dict(self.config.get("default_params") or {})
        self.cookie_jar = http.cookiejar.CookieJar()
        # 本机登录态（售后 web 会话）：有 cookie 就不走账号密码登录，
        # 这样业绩记在「这台机器当前登录的人」名下，而不是安装包里写死的账号。
        self.cookie_header = str(self.config.get("cookie") or "").strip()
        if self.cookie_header:
            self.headers["Cookie"] = self.cookie_header
        self._authenticated = False

    def path(self, key: str, default: str) -> str:
        paths = self.config.get("paths") or {}
        return str(paths.get(key, default))

    def _opener(self):
        handlers: list[Any] = []
        if self.no_proxy:
            handlers.append(urllib.request.ProxyHandler({}))
        handlers.append(urllib.request.HTTPCookieProcessor(self.cookie_jar))
        return urllib.request.build_opener(*handlers)

    def auth_context(self) -> dict[str, Any]:
        prefix = self.name.upper()
        username = str(self.config.get("username") or os.getenv(f"{prefix}_USERNAME", ""))
        password = str(self.config.get("password") or os.getenv(f"{prefix}_PASSWORD", ""))
        return {"username": username, "password": password, "has_password": bool(password)}

    def authenticate(self) -> dict[str, Any]:
        ctx = self.auth_context()
        if self.mode == "mock":
            self._authenticated = True
            return {"ok": True, "mode": "mock", "user": ctx["username"] or "mock-user"}
        if self.cookie_header:
            # 会话认证：不提交账号密码，直接用浏览器/本机应用已有的 cookie
            self._authenticated = True
            return {
                "ok": True,
                "mode": "cookie",
                "auth_source": str(self.config.get("auth_source") or "session"),
            }
        if str(self.config.get("auth_required") or "") == "session":
            # 只认本机登录态：没会话就明确失败，绝不拿配置里的账号顶上
            return {
                "ok": False,
                "mode": "http",
                "auth_source": "session-missing",
                "error": "本机未登录售后系统（请先在芝麻助手里登录售后账号）",
            }
        if not self.base_url:
            return {"ok": False, "error": "base_url 未配置"}

        login_path = str(self.config.get("login_path", "/login"))
        url = self.base_url + login_path

        if self.login_mode == "aes_form":
            if not self.secret_key:
                return {"ok": False, "error": "secret_key 未配置"}
            encrypted = cryptojs_aes_encrypt(ctx["password"], self.secret_key)
            form = urllib.parse.urlencode(
                {"is_pc": 1, "user_name": ctx["username"], "ps": encrypted}
            ).encode("utf-8")
            req = urllib.request.Request(
                url,
                data=form,
                headers={
                    "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
                    "X-Requested-With": "XMLHttpRequest",
                    **self.headers,
                },
                method="POST",
            )
        elif self.login_mode == "form":
            form = urllib.parse.urlencode(
                {"username": ctx["username"], "password": ctx["password"]}
            ).encode("utf-8")
            req = urllib.request.Request(
                url,
                data=form,
                headers={
                    "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
                    "User-Agent": "Mozilla/5.0",
                    **self.headers,
                },
                method="POST",
            )
        else:
            payload = {"username": ctx["username"], "password": ctx["password"]}
            req = urllib.request.Request(
                url,
                data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                headers={"Content-Type": "application/json", **self.headers},
                method="POST",
            )

        try:
            with self._opener().open(req, timeout=self.timeout) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                final_url = resp.geturl()
        except urllib.error.HTTPError as exc:
            try:
                detail = json.loads(exc.read().decode("utf-8", errors="replace") or "{}")
                msg = detail.get("error") or detail.get("msg") or detail.get("message") or ""
                suffix = f": {msg}" if msg else ""
                return {"ok": False, "error": f"HTTP {exc.code}{suffix}"}
            except Exception:
                return {"ok": False, "error": f"HTTP {exc.code}"}
        except Exception as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

        if self.login_mode == "form":
            landing_path = urllib.parse.urlparse(final_url).path
            if "loginabnormal=1" in final_url or "账号不存在" in raw:
                return {"ok": False, "error": "账号不存在", "mode": "http", "login_mode": "form", "landing_path": landing_path}
            if "loginabnormal=2" in final_url or "密码错误" in raw:
                return {"ok": False, "error": "密码错误", "mode": "http", "login_mode": "form", "landing_path": landing_path}
            ok = "loginabnormal" not in final_url and ("物联网卡管理平台" in raw or "curUser" in raw)
            self._authenticated = ok
            return {
                "ok": ok,
                "mode": "http",
                "login_mode": "form",
                "user": ctx["username"],
                "landing_path": landing_path,
                "cookie_count": len(self.cookie_jar),
            }

        try:
            data = json.loads(raw or "{}")
        except json.JSONDecodeError:
            return {"ok": False, "error": "登录响应不是 JSON"}

        if self.login_mode == "aes_form":
            ok = data.get("res") == 0
            message = str(data.get("msg", ""))
            result = {
                "ok": ok,
                "mode": "http",
                "login_mode": "aes_form",
                "user": ctx["username"],
                "server_message": message,
            }
            if not ok:
                return result
            redirect = (data.get("data") or {}).get("gd_url") or "/app/index"
            result["redirect"] = str(redirect)
            self._authenticated = True
            return result

        token = data.get("token") or data.get("access_token") or ""
        if token:
            self.headers["Authorization"] = f"Bearer {token}"
        user = data.get("user")
        cookie_count = len(self.cookie_jar)
        self._authenticated = bool(token) or bool(user) or cookie_count > 0 or self.config.get("cookie_auth") is True
        return {
            "ok": self._authenticated,
            "mode": "http",
            "login_mode": "json",
            "user": ctx["username"],
            "token_received": bool(token),
            "user_received": bool(user),
            "cookie_count": cookie_count,
        }

    def get(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        if self.mode == "mock":
            return self._mock_get(path, params or {})
        if not self.base_url:
            raise ConnectorError("base_url 未配置")
        merged_params = {**self.default_params, **(params or {})}
        clean_params = {k: v for k, v in merged_params.items() if v is not None}
        url = self.base_url + path
        if clean_params:
            url += ("&" if "?" in url else "?") + urllib.parse.urlencode(clean_params)
        req = urllib.request.Request(url, headers=self.headers, method="GET")
        try:
            with self._opener().open(req, timeout=self.timeout) as resp:
                payload = json.loads(resp.read().decode("utf-8") or "{}")
        except urllib.error.HTTPError as exc:
            raise ConnectorError(f"GET {path} HTTP {exc.code}") from exc
        except Exception as exc:
            raise ConnectorError(f"GET {path} {type(exc).__name__}: {exc}") from exc
        if not isinstance(payload, dict):
            raise ConnectorError(f"GET {path} 返回不是 JSON 对象")
        return payload

    def post(
        self,
        path: str,
        payload: dict[str, Any] | None = None,
        form: bool = False,
        extra_headers: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        """通用 POST：复用登录会话/Cookie。form=True 走表单编码，否则 JSON。"""
        if self.mode == "mock":
            return {"ok": True, "dry_run": True, "mode": "mock", "path": path}
        if not self.base_url:
            raise ConnectorError("base_url 未配置")
        headers: dict[str, str] = {"User-Agent": "Mozilla/5.0", **(self.headers or {}), **(extra_headers or {})}
        if form:
            data = urllib.parse.urlencode(payload or {}).encode("utf-8")
            headers["Content-Type"] = "application/x-www-form-urlencoded; charset=UTF-8"
        else:
            data = json.dumps(payload or {}, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(self.base_url + path, data=data, headers=headers, method="POST")
        try:
            with self._opener().open(req, timeout=self.timeout) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", errors="replace")
            try:
                detail = json.loads(raw or "{}")
                msg = detail.get("message") or detail.get("error") or detail.get("msg") or ""
            except Exception:
                msg = ""
            return {"ok": False, "error": f"HTTP {exc.code}{': ' + msg if msg else ''}", "raw": raw[:500]}
        except Exception as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        try:
            parsed = json.loads(raw or "{}")
            return {"ok": bool(parsed.get("success") or parsed.get("ok") or str(parsed.get("code", "")) == "0" or str(parsed.get("system_result_key", "0")) == "0"), "raw": raw, "data": parsed}
        except json.JSONDecodeError:
            ok = "loginabnormal" not in raw and "error" not in raw[:200].lower()
            return {"ok": ok, "raw": raw, "non_json": True}

    def _mock_get(self, path: str, params: dict[str, Any]) -> dict[str, Any]:
        raise NotImplementedError
