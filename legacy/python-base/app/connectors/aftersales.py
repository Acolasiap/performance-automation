from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from .base import BaseConnector
from .mock_data import aftersales_mock_get


class AftersalesConnector(BaseConnector):
    def __init__(self, config: dict[str, Any] | None = None):
        super().__init__("aftersales", config)

    def _mock_get(self, path: str, params: dict[str, Any]) -> dict[str, Any]:
        return aftersales_mock_get(path, params)

    def _query(self, key: str, default: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        path = self.path(key, default)
        if not path:
            return {"ok": False, "error": f"{key} 接口未配置"}
        return self.get(path, params or {})

    def query_current_user(self) -> dict[str, Any]:
        return self._query("current_user", "/api/auth/me/")

    def query_devices(self, limit: int = 50) -> dict[str, Any]:
        return self._query("devices", "/api/devices", {"limit": limit})

    def query_chip_status(self) -> dict[str, Any]:
        return self._query("chip_status", "/api/v4/chip/sf/status")

    def query_resend_status(self) -> dict[str, Any]:
        return self._query("resend_status", "/api/v4/resend/sf-test/status")

    def query_followup_notifications(self, limit: int = 50) -> dict[str, Any]:
        return self._query("followup_notifications", "/api/v4/work-order-follow-up/pending-notifications", {"limit": limit})

    def query_out_province_notifications(self, limit: int = 50) -> dict[str, Any]:
        return self._query("out_province_notifications", "/api/v4/out-province/submit-notifications", {"limit": limit})

    def query_exchanges(self, device_no: str = "", limit: int = 50) -> dict[str, Any]:
        return self.query_followup_notifications(limit)

    def query_resends(self, device_no: str = "", limit: int = 50) -> dict[str, Any]:
        return self.query_resend_status()

    def query_chips(self, device_no: str = "", limit: int = 50) -> dict[str, Any]:
        return self.query_chip_status()

    def _version_headers(self) -> dict[str, str]:
        path = self.path("version", "/api/version")
        req = urllib.request.Request(self.base_url + path, headers=self.headers, method="GET")
        try:
            with self._opener().open(req, timeout=self.timeout) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace") or "{}")
        except Exception:
            return {}
        version = str(data.get("version") or data.get("buildId") or "")
        build_id = str(data.get("buildId") or version)
        if not version:
            return {}
        return {"X-Client-Version": version, "X-Client-Build-Id": build_id}

    def _post_json(self, path: str, payload: dict[str, Any], retry_version: bool = True) -> dict[str, Any]:
        headers = {
            **self.headers,
            "Content-Type": "application/json",
            **self._version_headers(),
        }
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(self.base_url + path, data=body, headers=headers, method="POST")
        try:
            with self._opener().open(req, timeout=self.timeout) as resp:
                return json.loads(resp.read().decode("utf-8", errors="replace") or "{}")
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", errors="replace")
            try:
                data = json.loads(raw or "{}")
            except Exception:
                return {"ok": False, "error": f"HTTP {exc.code}", "raw": raw[:500]}
            if exc.code == 409 and data.get("code") == "CLIENT_VERSION_OUTDATED" and retry_version:
                return self._post_json(path, payload, retry_version=False)
            return {"ok": False, "error": data.get("message") or data.get("error") or f"HTTP {exc.code}", "code": data.get("code")}
        except Exception as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    def operator(self) -> dict[str, Any]:
        me = self.query_current_user()
        user = me.get("user") if isinstance(me, dict) else None
        if not isinstance(user, dict):
            user = {}
        return {
            "id": str(user.get("id", "")),
            "username": str(user.get("username", "")),
            "name": str(user.get("name") or user.get("displayName") or ""),
            "displayName": str(user.get("displayName") or user.get("name") or ""),
            "groupName": str(user.get("groupName", "")),
            "department": str(user.get("department", "")),
            "role": str(user.get("role", "")),
        }

    def query_promotion_orders(
        self,
        device_no: str,
        page: int = 1,
        page_size: int = 15,
        max_wait_seconds: int = 35,
        query_type: str = "promotion_device",
    ) -> dict[str, Any]:
        if self.mode == "mock":
            return {"ok": True, "items": []}
        path = self.path("origin_query", "/api/origin-query")
        payload = {
            "queryType": query_type,
            "keyword": device_no,
            "page": page,
            "pageSize": page_size,
        }
        started: dict[str, Any] = {}
        for attempt in range(3):
            started = self._post_json(path, payload)
            if started.get("success") or started.get("taskId"):
                break
            err = str(started.get("error") or "")
            if "频繁" not in err and "稍后" not in err:
                return {"ok": False, "error": err or "原站查询提交失败"}
            time.sleep(2 + attempt * 2)  # 被限频时退避重试，别直接当成「无单」
        if not started.get("success") and not started.get("taskId"):
            return {"ok": False, "error": started.get("error") or "原站查询提交失败"}
        task_id = str(started.get("taskId") or "")
        if not task_id:
            return {"ok": True, "items": started.get("items") or []}
        deadline = time.time() + max(1, max_wait_seconds)
        while time.time() < deadline:
            req = urllib.request.Request(
                self.base_url + path + "/" + urllib.parse.quote(task_id, safe=""),
                headers=self.headers,
                method="GET",
            )
            try:
                with self._opener().open(req, timeout=self.timeout) as resp:
                    data = json.loads(resp.read().decode("utf-8", errors="replace") or "{}")
            except Exception as exc:
                return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
            status = str(data.get("status") or "")
            if status == "success":
                return {"ok": True, **(data.get("data") or {})}
            if status in {"failed", "timeout", "cancelled"}:
                return {"ok": False, "error": data.get("message") or data.get("error") or "原站查询失败"}
            time.sleep(0.8)
        return {"ok": False, "error": "原站查询超时"}

    def query_custom_collection_orders(
        self,
        device_no: str,
        page: int = 1,
        page_size: int = 15,
        max_wait_seconds: int = 35,
    ) -> dict[str, Any]:
        """自定义收款订单：对应售后「促充 > 登记业绩 > 查询自定义收款」。

        这类订单（微信支付/网卡/自定义收款）不在普通「推广订单」查询结果里，
        必须用 queryType=promotion_custom_collection 单独查。
        """
        return self.query_promotion_orders(
            device_no, page, page_size, max_wait_seconds,
            query_type="promotion_custom_collection",
        )

    def query_registration_state(self, order_no: str) -> dict[str, Any]:
        if self.mode == "mock":
            return {"ok": True, "items": []}
        params = urllib.parse.urlencode(
            {
                "action": "listClaimDetailsByOrder",
                "orderNo": order_no,
                "includeImages": "true",
                "verification": "1",
            }
        )
        path = self.path("performance_read", "/api/performance/") + "?" + params
        return self.get(path, {})

    @staticmethod
    def _creation_succeeded(result: Any) -> bool:
        """售后 createSubmitClaim 成功时直接返回 {id: ...}，没有 success/ok 字段。"""
        if not isinstance(result, dict):
            return False
        if result.get("success") is True or result.get("ok") is True:
            return True
        if result.get("success") is False or result.get("ok") is False or result.get("error"):
            return False
        data = result.get("data") if isinstance(result.get("data"), dict) else {}
        return bool(result.get("id") or data.get("id") or result.get("taskId"))

    def register_performance(self, payload: dict[str, Any], dry_run: bool = True) -> dict[str, Any]:
        action = "createSubmitClaim"
        if dry_run:
            return {
                "ok": True,
                "dry_run": True,
                "target_system": "aftersales",
                "endpoint": self.path("performance_write", "/api/performance/"),
                "action": action,
                "payload": payload,
            }
        path = self.path("performance_write", "/api/performance/")
        try:
            # 记下这次用的是哪个售后账号：列表要按当前登录账号过滤（换人就不该看到前一个人的单）
            operator = self.operator()
        except Exception:
            operator = {}
        result = self._post_json(path, {"action": action, "operator": operator, **payload})
        ok = self._creation_succeeded(result)
        return {
            "ok": ok,
            "dry_run": False,
            "target_system": "aftersales",
            "endpoint": path,
            "action": action,
            "response": result,
            "operator": operator,
            "error": str(result.get("error") or result.get("message") or "") if not ok else "",
        }
