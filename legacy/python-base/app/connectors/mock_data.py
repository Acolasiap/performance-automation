from __future__ import annotations

from typing import Any

MOCK_CUSTOMERS = [
    {"id": "c001", "name": "张三", "phone": "13800000001", "openid": "openid-001", "app_id": "506998"},
    {"id": "c002", "name": "李四", "phone": "13800000002", "openid": "openid-002", "app_id": "506998"},
    {"id": "c003", "name": "王五", "phone": "13800000003", "openid": "openid-003", "app_id": "506998"},
]

MOCK_ORDERS = [
    {
        "order_no": "o001",
        "customer_id": "c001",
        "device_no": "D001",
        "amount": 99.0,
        "status": "paid",
        "paid_at": "2026-11-26 10:12:00",
    },
    {
        "order_no": "o002",
        "customer_id": "c002",
        "device_no": "D002",
        "amount": 199.0,
        "status": "paid",
        "paid_at": "2026-11-25 15:30:00",
    },
    {
        "order_no": "o003",
        "customer_id": "c003",
        "device_no": "D003",
        "amount": 59.0,
        "status": "unpaid",
        "paid_at": "",
    },
]

MOCK_REGISTRATIONS = {
    "o001": {"order_no": "o001", "state": "none", "registrant": "", "eligible": True},
    "o002": {"order_no": "o002", "state": "registered", "registrant": "self", "eligible": False},
    "o003": {"order_no": "o003", "state": "none", "registrant": "", "eligible": False},
}

MOCK_EXCHANGES = [
    {"id": "ex001", "device_no": "D001", "status": "待审核", "created_at": "2026-11-20 09:00:00"},
    {"id": "ex002", "device_no": "D002", "status": "已完成", "created_at": "2026-11-18 14:20:00"},
]

MOCK_RESENDS = [
    {"id": "rs001", "device_no": "D001", "status": "已发货", "created_at": "2026-11-21 11:00:00"},
]

MOCK_CHIPS = [
    {"id": "ch001", "device_no": "D003", "status": "待处理", "created_at": "2026-11-22 16:45:00"},
]


def erp_mock_get(path: str, params: dict[str, Any]) -> dict[str, Any]:
    if path == "/customers/search":
        keyword = str(params.get("keyword", "")).strip()
        items = [c for c in MOCK_CUSTOMERS if not keyword or keyword in c["name"] or keyword in c["phone"]]
        return {"ok": True, "mode": "mock", "items": items[: int(params.get("limit", 20) or 20)]}

    if path.startswith("/customers/"):
        customer_id = path.rsplit("/", 1)[-1]
        for item in MOCK_CUSTOMERS:
            if item["id"] == customer_id:
                return {"ok": True, "mode": "mock", "item": item}
        return {"ok": False, "error": "customer not found"}

    if path == "/orders/query":
        customer_id = params.get("customer_id")
        device_no = params.get("device_no")
        items = []
        for order in MOCK_ORDERS:
            if customer_id and order["customer_id"] != customer_id:
                continue
            if device_no and order["device_no"] != device_no:
                continue
            items.append(order)
        return {"ok": True, "mode": "mock", "items": items[: int(params.get("limit", 50) or 50)]}

    if path == "/registrations/query":
        order_no = str(params.get("order_no", ""))
        item = MOCK_REGISTRATIONS.get(order_no)
        if not item:
            return {"ok": True, "mode": "mock", "item": {"order_no": order_no, "state": "none", "eligible": False}}
        return {"ok": True, "mode": "mock", "item": item}

    return {"ok": False, "error": f"unknown mock path: {path}"}


def aftersales_mock_get(path: str, params: dict[str, Any]) -> dict[str, Any]:
    device_no = params.get("device_no")

    def filtered(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        if not device_no:
            return items
        return [item for item in items if item["device_no"] == device_no]

    if path == "/aftersales/exchanges":
        return {"ok": True, "mode": "mock", "items": filtered(MOCK_EXCHANGES)}
    if path == "/aftersales/resends":
        return {"ok": True, "mode": "mock", "items": filtered(MOCK_RESENDS)}
    if path == "/aftersales/chips":
        return {"ok": True, "mode": "mock", "items": filtered(MOCK_CHIPS)}
    return {"ok": False, "error": f"unknown mock path: {path}"}
