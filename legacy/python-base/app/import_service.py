"""文件导入：从 txt/csv/xlsx 抓取设备号 → 查售后续费单 → 搜索聊天 → 规则提交。

导入期间强制暂停后台巡检，结束后恢复原状态；只处理本次导入建的候选。
"""
from __future__ import annotations

import base64
import binascii
import io
import re
import threading
import time
import zipfile
from datetime import datetime
from typing import Any
from uuid import uuid4
from xml.etree import ElementTree as ET

from . import auto_service, db, settings

TENANT = "t-demo"
ACTOR = "import"
MAX_BYTES = 5 * 1024 * 1024
MAX_DEVICES = 1000
TOKEN_RE = re.compile(r"(?<![A-Za-z0-9])[A-Za-z0-9]{6,24}(?![A-Za-z0-9])")
HEADER_WORDS = {
    "设备号", "设备编号", "设备", "号码", "手机号", "序号", "编号", "订单号", "客户",
    "device", "deviceno", "deviceid", "iccid", "phone", "mobile", "order", "orderno", "no",
}
SHEET_RE = re.compile(r"xl/worksheets/sheet\d+\.xml$")

# 订单类型由「文件名」决定：含「自定义」按自定义收款查，其余按普通推广订单查。
ORDER_TYPE_CUSTOM = "custom"
ORDER_TYPE_NORMAL = "normal"
ORDER_TYPE_LABELS = {
    ORDER_TYPE_CUSTOM: "自定义订单",
    ORDER_TYPE_NORMAL: "普通订单",
}
CUSTOM_NAME_HINTS = ("自定义收款", "自定义订单", "自定义")
NORMAL_NAME_HINTS = ("普通订单", "普通")
NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"

# 导入任务注册表：接口只负责启动/查询，真正跑在后台线程，避免 IPC 长时间阻塞。
_JOBS: dict[str, dict[str, Any]] = {}
_JOB_LOCK = threading.Lock()


def detect_order_type(filename: str) -> str:
    """按文件名判断订单类型：含「自定义」→ 自定义收款，其余（含「普通」/无关键词）→ 普通订单。"""
    name = str(filename or "")
    if any(hint in name for hint in CUSTOM_NAME_HINTS):
        return ORDER_TYPE_CUSTOM
    return ORDER_TYPE_NORMAL


def order_type_label(order_type: str) -> str:
    return ORDER_TYPE_LABELS.get(order_type, ORDER_TYPE_LABELS[ORDER_TYPE_NORMAL])


def _device_like(token: str) -> bool:
    t = token.strip()
    if not t or t.lower() in HEADER_WORDS or t in HEADER_WORDS:
        return False
    if not re.fullmatch(r"[A-Za-z0-9]{6,24}", t):
        return False
    if not any(ch.isdigit() for ch in t):
        return False
    if re.fullmatch(r"20\d{6}", t):  # 20261201 这类日期不当设备号
        return False
    if re.fullmatch(r"\d{6,24}", t):
        return True
    return bool(re.fullmatch(r"[A-Za-z]{1,2}\d{5,22}", t, re.I))


def _xlsx_values(raw: bytes) -> list[str]:
    """只用标准库读 xlsx：sharedStrings + sheet*.xml，避免新增 openpyxl 依赖。"""
    out: list[str] = []
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        names = z.namelist()
        shared: list[str] = []
        if "xl/sharedStrings.xml" in names:
            root = ET.fromstring(z.read("xl/sharedStrings.xml"))
            for si in root.findall(NS + "si"):
                shared.append("".join(t.text or "" for t in si.iter(NS + "t")))
        for name in names:
            if not SHEET_RE.match(name):
                continue
            root = ET.fromstring(z.read(name))
            for cell in root.iter(NS + "c"):
                ctype = cell.get("t") or ""
                if ctype == "inlineStr":
                    out.extend(t.text or "" for t in cell.iter(NS + "t"))
                    continue
                v = cell.find(NS + "v")
                if v is None or not v.text:
                    continue
                if ctype == "s":
                    try:
                        out.append(shared[int(v.text)])
                    except (ValueError, IndexError):
                        continue
                else:
                    out.append(v.text)
    return out


def parse_file(filename: str, content_b64: str) -> dict[str, Any]:
    """解析上传文件（base64），返回去重后的设备号列表。"""
    try:
        raw = base64.b64decode(content_b64 or "")
    except (binascii.Error, ValueError):
        return {"ok": False, "error": "文件内容不是有效的 base64"}
    if not raw:
        return {"ok": False, "error": "文件为空"}
    if len(raw) > MAX_BYTES:
        return {"ok": False, "error": f"文件过大（上限 {MAX_BYTES // 1024 // 1024} MB）"}

    name = str(filename or "").lower()
    try:
        if name.endswith(".xlsx"):
            text = "\n".join(_xlsx_values(raw))
        else:
            # txt/csv：常见中文 Excel 导出编码都试一遍
            for enc in ("utf-8-sig", "utf-8", "gbk", "gb18030"):
                try:
                    text = raw.decode(enc)
                    break
                except UnicodeDecodeError:
                    continue
            else:
                return {"ok": False, "error": "文本编码无法识别（请用 UTF-8 或 GBK 保存）"}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"文件解析失败：{type(exc).__name__}: {exc}"}

    devices: list[str] = []
    seen: set[str] = set()
    for token in TOKEN_RE.findall(text):
        if not _device_like(token):
            continue
        if token in seen:
            continue
        seen.add(token)
        if len(devices) < MAX_DEVICES:
            devices.append(token)
    order_type = detect_order_type(filename)
    return {"ok": True, "devices": devices, "count": len(devices),
            "truncated": len(seen) > len(devices), "filename": filename,
            "order_type": order_type, "order_type_label": order_type_label(order_type)}


def _usable_orders(res: dict[str, Any], custom: bool = False) -> list[dict[str, Any]]:
    """筛出可登记订单。

    自定义收款单的字段和普通推广单不完全一致（有的没有 orderStatus / rechargeType），
    所以放开这两项：缺字段不拦，有值时才校验，避免把正常订单全过滤掉。
    """
    orders = res.get("orders") or res.get("items") or []
    usable: list[dict[str, Any]] = []
    for order in orders:
        if not isinstance(order, dict):
            continue
        flags = order.get("claimFlags") or {}
        if flags.get("hasPendingClaim") or flags.get("hasApprovedClaim"):
            continue
        recharge = str(order.get("rechargeType") or "")
        status = str(order.get("orderStatus") or "")
        if custom:
            if recharge and recharge != "续费":
                continue
            if status and status != "已支付":
                continue
        else:
            if recharge != "续费" or status != "已支付":
                continue
        usable.append(order)
    # 2026-12-06 用户规则：自定义/普通订单导入都只检索「当前月份」订单。
    # 星标客户（run_evidence_auto 巡检路径）不受此限制。
    now = datetime.now()
    cur_y, cur_m = now.year, now.month
    monthly = []
    for order in usable:
        dt = _parse_paid_at(order.get("paidAt"))
        if dt and dt.year == cur_y and dt.month == cur_m:
            monthly.append(order)
    return monthly


def _parse_paid_at(value: Any):
    """解析售后订单付款时间，供自定义导入的当月过滤使用。"""
    if not value:
        return None
    s = str(value).strip()
    for fmt in ("%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(s[:26] if "%f" in fmt else s[:19], fmt)
        except Exception:
            continue
    return None


def prepare(devices: list[str], progress: Any = None,
            order_type: str = ORDER_TYPE_NORMAL,
            openid_map: dict[str, str] | None = None) -> dict[str, Any]:
    """按设备号只读查售后订单（普通推广单 / 自定义收款单），为可用单建 eligible 候选。"""
    from .connectors.aftersales import AftersalesConnector
    from .connectors.config import load_connector_config

    after = AftersalesConnector(load_connector_config().get("aftersales"))
    if not after.authenticate().get("ok"):
        return {"ok": False, "error": "售后接口未登录，无法查询业绩"}
    custom = order_type == ORDER_TYPE_CUSTOM
    query = after.query_custom_collection_orders if custom else after.query_promotion_orders
    type_label = order_type_label(order_type)

    # 2026-12-07：9900 本机接口（0.8s/单、无限频）优先，售后原站（5s/单限速）兜底。
    # 捡单动辄上千客户，全走售后原站要几小时；先走 9900 可大幅提速。
    from .connectors.zhima_local import ZhimaLocalConnector
    zl = ZhimaLocalConnector(load_connector_config().get("zhima_local"))
    zl_ok = bool(not custom and zl.authenticate().get("ok"))

    def _normalize_local(order: dict[str, Any]) -> dict[str, Any]:
        """9900 原始字段 → _usable_orders/facts 期望的字段名。"""
        out = dict(order)
        if not out.get("orderNo"):
            out["orderNo"] = str(out.get("orderNumber") or "")
        if not out.get("orderStatus"):
            out["orderStatus"] = str(out.get("payStatusStr") or "")
        if not out.get("rechargeType"):
            fr = str(out.get("isFirstRechargeStr") or "")
            out["rechargeType"] = "续费" if fr == "续费充值" else fr
        if not out.get("paidAt"):
            out["paidAt"] = str(out.get("createTime") or "")
        if not out.get("payMethod"):
            out["payMethod"] = str(out.get("payMethodStr") or "")
        if not out.get("productName"):
            out["productName"] = str(out.get("mealName") or "")
        if not out.get("deviceNo"):
            out["deviceNo"] = str(out.get("vcode") or "")
        return out

    def _query_one(device: str) -> dict[str, Any]:
        """先 9900 后售后原站；返回统一 res。"""
        if zl_ok:
            try:
                r = zl.query_orders(device)
                if r.get("ok") and (r.get("orders") or []):
                    return {"ok": True, "orders": [_normalize_local(o) for o in r["orders"]]}
            except Exception:
                pass
        return query(device)
    ids: list[str] = []
    mapping: dict[str, str] = {}
    skipped: list[dict[str, str]] = []

    def skip(device: str, reason: str) -> None:
        item = {"device": device, "reason": reason}
        skipped.append(item)
        if callable(progress):
            progress("result", {"device": device, "status": "跳过", "reason": reason})

    for device in devices:
        # 2026-12-07：查单阶段实时上报「正在处理哪个客户」，让界面能监测当前进度
        if callable(progress):
            progress("result", {"device": device, "status": "处理中", "reason": "查售后订单"})
        try:
            res = _query_one(device)
        except Exception as exc:  # noqa: BLE001
            skip(device, f"售后查询失败：{type(exc).__name__}")
            continue
        if not res.get("ok"):
            skip(device, str(res.get("error") or "售后查询失败"))
            continue
        usable = _usable_orders(res, custom)
        if not usable:
            skip(device, f"无已支付且未申请的{type_label}")
            continue
        # 2026-12-06 用户规则：自定义/普通订单导入「当前月份多笔订单都要」，
        # 逐笔由聊天归属判定筛出「我的」那笔；星标巡检路径不受此限制。
        orders_to_add = sorted(usable, key=lambda o: str(o.get("paidAt") or ""), reverse=True)
        # 2026-12-08：查到可登记订单→实时上报「符合」，让界面 fit 不是恒0
        if callable(progress) and orders_to_add:
            progress("fit", {"device": device, "count": 1})
        for order in orders_to_add:
            order_no = str(order.get("orderNo") or "")
            facts = {
                "order_no": order_no,
                "order_time": str(order.get("paidAt") or ""),
                "order_vcode": str(order.get("deviceNo") or device),
                "order_phone": device,
                "order_account": str(order.get("agentName") or ""),
                "meal_name": str(order.get("productName") or ""),
                "recharge_type": str(order.get("rechargeType") or ""),
                "is_renewal": True,
                "order_amount": order.get("orderAmount"),
                "source_label": str(order.get("sourceLabel") or ("自定义收款" if custom else "")),
                "pay_method": str(order.get("payMethod") or ""),
            }
            candidate = {
                "candidate_key": "import:" + order_no,
                "order_no": order_no,
                "device_no": str(order.get("deviceNo") or device),
                "status": "eligible", "decision": "eligible",
                "title": f"导入{type_label} {order_no}",
                "message": f"文件导入（{type_label}，只读）",
                "reason_codes": ["import_device", "renewal_paid"],
                "confidence": 0.8,
                "facts": facts,
                "evidence": {
                    "aftersales_order": order, "import_device": device,
                    # 2026-12-07 捡单：搜索页拿到的 wm-format openid（客服系统认这个，
                    # zhima_local 查到的是 o-format，直接拿来搜会话会搜不到）
                    **({"zhima_identity": {"openid": openid_map[device],
                                            "app_id": "", "source": "pickup_search"}}
                        if openid_map and openid_map.get(device) else {}),
                },
            }
            cid = db.save_claim_candidate(TENANT, candidate)
            ids.append(cid)
            mapping[cid] = device
    return {"ok": True, "ids": ids, "mapping": mapping, "skipped": skipped}


def _annotate(prepared: dict[str, Any], report: dict[str, Any], dry_run: bool) -> list[dict[str, Any]]:
    mapping: dict[str, str] = prepared.get("mapping") or {}
    results = [{"device": x["device"], "status": "跳过", "reason": x["reason"]}
               for x in (prepared.get("skipped") or [])]
    # run() 的报告不一定带 ok 字段（预演/无提交时就是如此），只在明确失败时才判「执行失败」，
    # 否则会把「预演跑通、只是没提交」误标成失败。
    explicit_fail = report.get("ok") is False or bool(report.get("error"))
    if explicit_fail and not report.get("submitted_ids"):
        reason = report.get("message") or report.get("error") or "导入执行失败"
        for cid, device in mapping.items():
            results.append({"device": device, "status": "跳过", "reason": reason})
        return results

    submitted = set(report.get("submitted_ids") or [])
    skipped = {str(x.get("candidate")): str(x.get("reason") or "规则未通过")
               for x in (report.get("skipped") or []) if x.get("candidate")}
    errors = {str(x.get("candidate")): str(x.get("error") or "执行异常")
              for x in (report.get("errors") or []) if x.get("candidate")}
    shots_count: dict[str, int] = {}
    for cid in mapping:
        try:
            cand = db.get_claim_candidate(TENANT, cid) or {}
            shots_count[cid] = len((cand.get("evidence") or {}).get("screenshots") or [])
        except Exception:  # noqa: BLE001
            shots_count[cid] = 0

    def row(cid: str, device: str, status: str, reason: str) -> dict[str, Any]:
        return {"device": device, "status": status, "reason": reason,
                "candidate": cid, "shots": shots_count.get(cid, 0)}

    for cid, device in mapping.items():
        if cid in submitted:
            results.append(row(cid, device, "已提交", ""))
        elif cid in skipped:
            results.append(row(cid, device, "跳过", skipped[cid]))
        elif cid in errors:
            results.append(row(cid, device, "失败", errors[cid]))
        elif dry_run:
            results.append(row(cid, device, "跳过", "预演未提交"))
        else:
            results.append(row(cid, device, "跳过", "规则未通过"))
    return results


def execute(filename: str, content_b64: str, dry_run: bool = False,
            progress: Any = None, devices: list[str] | None = None,
            order_type: str | None = None,
            openid_map: dict[str, str] | None = None) -> dict[str, Any]:
    """导入全流程：解析 → 查单建候选 → 暂停巡检 → 搜索/判定/提交 → 恢复巡检。"""
    if order_type is None:
        order_type = detect_order_type(filename)
    if devices is None:
        parsed = parse_file(filename, content_b64)
        if not parsed.get("ok"):
            return parsed
        devices = parsed.get("devices") or []
    if not devices:
        return {"ok": False, "error": "文件里没找到设备号", "devices": []}

    cfg = settings.load()
    original_paused = bool(cfg.get("paused"))
    settings.save({"paused": True})  # 导入期间不碰客服页面
    try:
        prepared = prepare(devices, progress, order_type, openid_map=openid_map)
        if not prepared.get("ok"):
            return {"ok": False, "error": prepared.get("error"), "results": []}
        if not prepared.get("ids"):
            report: dict[str, Any] = {"ok": True, "candidates": 0, "submitted": 0,
                                      "submitted_ids": [], "skipped": [], "errors": []}
        else:
            mapping = prepared.get("mapping") or {}

            def run_progress(payload: dict[str, Any]) -> None:
                if not callable(progress):
                    return
                if payload.get("event") == "lock_wait":
                    progress("message",
                             f"等待补图/巡检任务结束（已等 {payload.get('waited', 0)}s），"
                             f"导入排队中…"
                             f"稍候自动开始导入…")
                    return
                if payload.get("event") != "candidate_start":
                    return
                cid = str(payload.get("candidate") or "")
                device = mapping.get(cid)
                if device:
                    progress("result", {"device": device, "status": "处理中",
                                        "reason": "正在搜索聊天记录…"})

            report = auto_service.run_import(dry_run=dry_run,
                                             candidate_ids=",".join(prepared["ids"]),
                                             progress_cb=run_progress, lock_wait=60)
        results = _annotate(prepared, report, dry_run)
        if callable(progress):
            progress("results", results)

        # 售后接口限频（"查询太频繁"）：跑完这一批后自动重试，用户不用手工重导。
        # 间隔 3 秒、最多 4 轮（服务端窗口较长时仍可能限频，此时保留跳过原因）。
        for attempt in range(4):
            rate_limited = [r for r in results
                            if r.get("status") == "跳过" and "频繁" in str(r.get("reason") or "")]
            if not rate_limited:
                break
            wait_s = 3
            retry_devices = [str(r.get("device") or "") for r in rate_limited if r.get("device")]
            if not retry_devices:
                break
            if callable(progress):
                progress("result", {"device": "-", "status": "等待",
                                    "reason": f"售后查询限频 {len(retry_devices)} 单，{wait_s} 秒后自动重试"})
            time.sleep(wait_s)
            try:
                prep2 = prepare(retry_devices, progress, order_type)
            except Exception:  # noqa: BLE001
                break
            if not prep2.get("ok") or not prep2.get("ids"):
                continue
            report2 = auto_service.run_import(dry_run=dry_run,
                                              candidate_ids=",".join(prep2["ids"]),
                                              progress_cb=None, lock_wait=60)
            retry_rows = _annotate(prep2, report2, dry_run)
            by_device = {str(x.get("device") or ""): x for x in retry_rows}
            results = [by_device.get(str(r.get("device") or ""), r) for r in results]
            recovered = sum(1 for r in results if str(r.get("reason") or "") == "预演未提交"
                            or r.get("status") == "已提交")
            if callable(progress):
                progress("results", results)
                progress("result", {"device": "-", "status": "重试完成",
                                    "reason": f"限频重试完成，当前有效 {recovered} 单"})
            if not any("频繁" in str(r.get("reason") or "") for r in results):
                break
        submitted = sum(1 for x in results if x["status"] == "已提交")
        report_failed = report.get("ok") is False or bool(report.get("error"))
        out = {
            "ok": not report_failed or bool(report.get("submitted_ids") or submitted),
            "filename": filename, "devices": devices, "device_count": len(devices),
            "candidate_count": len(prepared.get("ids") or []),
            "submitted": submitted, "dry_run": bool(dry_run),
            "results": results, "paused_during_import": True,
            "order_type": order_type, "order_type_label": order_type_label(order_type),
        }
        if report.get("busy") or report.get("message"):
            out["message"] = report.get("message") or report.get("error")
        db.add_audit(TENANT, ACTOR, "claim.import", "batch",
                     "ok" if out["ok"] else "failed",
                     {"devices": len(devices), "candidates": out["candidate_count"],
                      "submitted": submitted, "dry_run": bool(dry_run)})
        return out
    finally:
        settings.save({"paused": original_paused})


def _job_update(job_id: str, **patch: Any) -> None:
    with _JOB_LOCK:
        job = _JOBS.get(job_id)
        if job is not None:
            job.update(patch)


def _job_progress(job_id: str, event: str, payload: Any) -> None:
    """把执行期的事件合并到任务快照；同名设备后写覆盖先写。"""
    with _JOB_LOCK:
        job = _JOBS.get(job_id)
        if job is None:
            return
        if event == "result":
            seen = {str(x.get("device")): x for x in (job.get("results") or [])}
            seen[str((payload or {}).get("device"))] = dict(payload or {})
            items = list(seen.values())
            job["results"] = items
            job["done"] = sum(1 for x in items if x.get("status") != "处理中")
            job["submitted"] = sum(1 for x in items if x.get("status") == "已提交")
            job["skipped"] = sum(1 for x in items if x.get("status") == "跳过")
            job["failed"] = sum(1 for x in items if x.get("status") == "失败")
        elif event == "results":
            job["results"] = list(payload or [])
            items = job["results"]
            job["done"] = len(items)
            job["submitted"] = sum(1 for x in items if x.get("status") == "已提交")
            job["skipped"] = sum(1 for x in items if x.get("status") == "跳过")
            job["failed"] = sum(1 for x in items if x.get("status") == "失败")
        elif event == "message":
            job["message"] = str(payload or "")


def _worker(job_id: str, filename: str, content_b64: str,
            dry_run: bool, devices: list[str], order_type: str) -> None:
    def progress(event: str, payload: Any) -> None:
        _job_progress(job_id, event, payload)

    try:
        out = execute(filename, content_b64, dry_run, progress=progress,
                      devices=devices, order_type=order_type)
        _job_update(job_id, status="done" if out.get("ok") else "failed",
                    ok=bool(out.get("ok")), output=out,
                    message=out.get("message") or out.get("error") or "导入完成",
                    finished_at=datetime.now().isoformat(timespec="seconds"),
                    paused_after_import=bool(settings.load().get("paused")))
    except Exception as exc:  # noqa: BLE001
        _job_update(job_id, status="failed", ok=False,
                    message=f"导入异常：{type(exc).__name__}: {exc}",
                    finished_at=datetime.now().isoformat(timespec="seconds"))


def start_job(filename: str, content_b64: str, dry_run: bool = False) -> dict[str, Any]:
    """启动后台导入任务，立即返回 job_id；界面靠 status 接口轮询进度。"""
    parsed = parse_file(filename, content_b64)
    if not parsed.get("ok"):
        return parsed
    devices = parsed.get("devices") or []
    order_type = str(parsed.get("order_type") or ORDER_TYPE_NORMAL)
    if not devices:
        return {"ok": False, "error": "文件里没找到设备号"}
    with _JOB_LOCK:
        if any(j.get("status") == "running" for j in _JOBS.values()):
            return {"ok": False, "error": "已有导入任务正在运行，请等它结束"}
        # 只保留最近 20 个任务快照，避免长驻进程内存无限增长
        if len(_JOBS) > 20:
            expired = sorted(_JOBS, key=lambda k: _JOBS[k].get("started_at", ""))[:len(_JOBS) - 20]
            for key in expired:
                _JOBS.pop(key, None)
        job_id = "imp-" + datetime.now().strftime("%Y%m%d%H%M%S") + "-" + uuid4().hex[:6]
        _JOBS[job_id] = {
            "job_id": job_id, "status": "running", "ok": None,
            "filename": filename, "dry_run": bool(dry_run),
            "order_type": order_type,
            "order_type_label": order_type_label(order_type),
            "total": len(devices), "done": 0,
            "submitted": 0, "skipped": 0, "failed": 0,
            "results": [], "message": "已启动，正在查询售后订单…",
            "started_at": datetime.now().isoformat(timespec="seconds"),
            "finished_at": "",
        }
    threading.Thread(target=_worker,
                     args=(job_id, filename, content_b64, dry_run, devices, order_type),
                     daemon=True, name="import-job-" + job_id).start()
    return {"ok": True, "job_id": job_id, "total": len(devices),
            "order_type": order_type, "order_type_label": order_type_label(order_type)}


def job_status(job_id: str) -> dict[str, Any]:
    with _JOB_LOCK:
        job = _JOBS.get(str(job_id or ""))
        if job is None:
            return {"ok": False, "error": "任务不存在或已过期"}
        snapshot = dict(job)
        snapshot["results"] = list(job.get("results") or [])
        snapshot.pop("output", None)
        # 快照里的 ok 是「任务执行结果」（运行中为 None），直接展开会把外层 ok 覆盖成 None，
        # 前端因此把每一次轮询都当成失败。改名后再合并，保证响应始终 ok=True。
        snapshot["result_ok"] = snapshot.pop("ok", None)
        return {"ok": True, **snapshot}
