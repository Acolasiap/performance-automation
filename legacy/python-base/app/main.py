"""本地服务：只保留「自动业绩」闭环需要的接口。

保留：登录态、健康检查、巡检状态、业绩候选/证据/登记、取消星标欠账、审计查询。
已移除（与自动业绩无关）：规则引擎、Agent 建议、租户/角色/用户管理、
更新与完整性、ERP 候选扫描/去重/证据包导出、zhima-local 查询接口。
"""
from __future__ import annotations

import json
import os
import secrets
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from pydantic import BaseModel

from . import db
from . import version
from .connectors.config import load_connector_config
from .claim import (
    build_registration_preview,
    get_screenshot,
    list_candidates,
    list_failed,
    list_pending,
    list_preview,
    list_screenshots,
    list_submitted,
    retry_all_pending,
    submit_registration,
)

DEFAULT_DATA_DIR = Path(__file__).resolve().parents[2] / "data"
DATA_DIR = Path(os.getenv("WORKBENCH_DATA_DIR", str(DEFAULT_DATA_DIR)))
DATA_DIR.mkdir(parents=True, exist_ok=True)
RENDERER_DIR = Path(os.getenv("WORKBENCH_RENDERER_DIR", str(Path(__file__).resolve().parents[2] / "webroot")))

TOKEN_FILE = DATA_DIR / "token.json"
if not TOKEN_FILE.exists():
    TOKEN_FILE.write_text(
        json.dumps({"token": secrets.token_urlsafe(32)}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
LOCAL_TOKEN = str(json.loads(TOKEN_FILE.read_text(encoding="utf-8")).get("token", ""))

db.init_db()

app = FastAPI(title="Own Workbench", version=version.APP_VERSION)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.on_event("startup")
def _startup_auto_runner() -> None:
    """启动只做班次复位，不自动开巡检：由界面「开始巡检」按钮手动触发。

    这样双击打开应用不会立刻抓客户/提交，避免误操作；需要巡检时点一次按钮即可。
    """
    try:
        from . import settings as app_settings

        if app_settings.rollover_shift_if_needed():
            print("[auto] 新班次：提交计数与目标基线已清零", flush=True)
        print("[auto] 巡检未自动启动，等待界面手动开始", flush=True)
    except Exception as exc:  # noqa: BLE001
        print(f"[auto] 启动初始化失败：{type(exc).__name__}: {exc}", flush=True)

    # 双击打开就抓一次本机登录态：不等界面第一次轮询，抓到什么直接打到日志
    threading.Thread(target=_warm_accounts, name="accounts-warmup", daemon=True).start()


def _warm_accounts() -> None:
    """启动预热：读本机芝麻助手登录的账号 + 售后 web 会话（后台线程，失败不影响启动）。"""
    try:
        from .accounts import detect

        info = detect(force=True)
        zhima = info.get("zhima") or {}
        after = info.get("aftersales") or {}
        zhima_text = zhima.get("name") or "未获取"
        after_text = after.get("name") or after.get("username") or "未获取"
        print(
            f"[accounts] 本机登录：芝麻 {zhima_text}({zhima.get('user_id') or '-'}) · "
            f"售后 {after_text}({after.get('username') or '-'}) [{after.get('source')}]",
            flush=True,
        )
    except Exception as exc:  # noqa: BLE001
        print(f"[accounts] 抓取本机登录态失败：{type(exc).__name__}: {exc}", flush=True)


class LoginRequest(BaseModel):
    username: str
    password: str


class RegisterRequest(BaseModel):
    confirmed: bool = False
    dry_run: bool = True


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def bearer_token(request: Request) -> str:
    header = request.headers.get("Authorization", "")
    if header.lower().startswith("bearer "):
        return header[7:].strip()
    return ""


def check_local_token(request: Request) -> bool:
    return bool(LOCAL_TOKEN) and request.headers.get("X-Workbench-Token", "") == LOCAL_TOKEN


def unauthorized(message: str, status: int = 401) -> JSONResponse:
    return JSONResponse({"ok": False, "error": message}, status_code=status)


def current_user(request: Request) -> dict[str, Any] | JSONResponse:
    profile = db.resolve_session(bearer_token(request))
    if not profile:
        return unauthorized("登录已失效，请重新登录")
    return profile


def actor_of(profile: dict[str, Any]) -> str:
    return str(profile.get("username", "unknown"))


def tenant_of(profile: dict[str, Any]) -> str:
    return str(profile.get("tenant_id", "t-demo"))


@app.get("/api/v1/health")
def health() -> dict[str, object]:
    return {
        "ok": True,
        "service": "own-workbench-local",
        "version": version.APP_VERSION,
        "time": now(),
        # 便于确认后端实际加载的是哪份业务代码（随包基线还是热更副本）
        "code_dir": os.environ.get("WORKBENCH_CODE_DIR", ""),
    }


@app.get("/api/v1/ping")
def ping() -> dict[str, str]:
    return {"message": "pong"}


# 客服账号（CDP 读内嵌窗口）短缓存：界面每 3 秒轮询，避免每次都连 CDP 卡住
_KEFU_ACCOUNT_CACHE: dict[str, Any] = {"at": 0.0, "data": None}
KEFU_ACCOUNT_TTL = 10.0

JS_LOGIN_ACCOUNT = r"""(() => {
  const st = document.querySelector('#app')?.__vue__?.$store?.state || {};
  const u = st.user || {};
  return JSON.stringify({
    name: String(u.user_name || u.name || ''),
    user_id: String(u.user_id || '')
  });
})()"""


@app.post("/api/v1/auth/local-auto")
def local_auto_login(request: Request) -> object:
    """本机桌面端专用：凭本地令牌自动换会话，界面无需手输 admin 密码。

    只有带 X-Workbench-Token（应用自己持有的随机令牌）的请求才能调用；
    外部浏览器访问不到，安全边界与原来的本地登录一致。
    """
    if not check_local_token(request):
        return unauthorized("本地令牌无效")
    user = db.get_user("admin")
    if not user:
        return unauthorized("本地账号不存在")
    token = db.create_session(user["id"])
    return {"ok": True, "session_token": token, "user": db.get_user_profile(user["id"])}


@app.get("/api/v1/accounts")
def accounts(force: bool = False) -> dict[str, Any]:
    """界面展示：这**台机器**上已登录的芝麻账号 + 售后账号（只返回账号名，不含密码/令牌）。

    来源优先级：
      芝麻 —— 本机芝麻助手接口（127.0.0.1:9900）→ 客服页 store.state.user（老兜底）
      售后 —— 本机售后 web 会话 → 配置文件账号（界面会标注是「配置文件」，不是本机登录）

    force=1 跳过缓存（点「刷新」时用）：换了登录人不用等 60 秒。
    """
    detected: dict[str, Any] = {}
    try:
        from .accounts import detect

        if force:
            from . import local_session

            local_session.invalidate()
        detected = detect(force=force)
    except Exception:
        detected = {}

    zhima = dict(detected.get("zhima") or {})
    aftersales = dict(detected.get("aftersales") or {})

    # 客服账号（芝麻）以「内嵌客服窗口当前登录态」为准：
    # 客服系统同账号只允许一处在线，在客服窗口登录后会把 9900 芝麻助手里的会话顶掉。
    # 9900 那份只读会话经常显示「账号在另一个地方登录」，但它不参与任何业务，
    # 界面显示应跟随实际在用的客服窗口，避免误报掉线。取不到时才回退 9900 会话。
    kefu_cached = _KEFU_ACCOUNT_CACHE.get("data")
    kefu_fresh = (not force and kefu_cached is not None
                  and time.time() - float(_KEFU_ACCOUNT_CACHE.get("at") or 0) < KEFU_ACCOUNT_TTL)
    if not kefu_fresh:
        try:
            import asyncio
            from . import cdp
            ws = cdp.get_page_ws(9223, url_contains="im.xiaokefu.com.cn", timeout=4)
            client = cdp.CDP(ws)
            # 客服页冷加载时 evaluate 会卡住（CDP 默认 60s×2 次重试）；
            # 这里只等 2 秒，读不到就用 9900 会话兜底，不阻塞界面。
            raw = asyncio.run(asyncio.wait_for(client.evaluate(JS_LOGIN_ACCOUNT), timeout=2.0))
            data = json.loads(raw) if isinstance(raw, str) else (raw or {})
            name = str(data.get("name") or "")
            kefu_cached = {
                "name": name,
                "user_id": str(data.get("user_id") or ""),
                "source": "客服窗口",
                "logged_in": True,
            } if name else None
        except Exception:
            kefu_cached = None
        _KEFU_ACCOUNT_CACHE["data"] = kefu_cached
        _KEFU_ACCOUNT_CACHE["at"] = time.time()
    if kefu_cached:
        zhima = dict(kefu_cached)

    zhima.setdefault("name", "")
    zhima.setdefault("user_id", "")
    zhima.setdefault("source", "未获取")
    zhima.setdefault("logged_in", False)
    aftersales.setdefault("username", "")
    aftersales.setdefault("name", "")
    aftersales.setdefault("source", "未获取")
    aftersales.setdefault("logged_in", False)

    return {"ok": True, "zhima": zhima, "aftersales": aftersales, "time": now()}


@app.get("/api/v1/state")
def legacy_state(request: Request) -> object:
    if not check_local_token(request):
        return unauthorized("本地令牌无效")
    return {
        "app": "自主管理版工作台",
        "version": version.APP_VERSION,
        "mode": "p6",
        "token_ready": True,
        "time": now(),
    }


@app.post("/api/v1/auth/login")
def login(payload: LoginRequest) -> object:
    user = db.get_user(payload.username.strip())
    if not user or not db.verify_password(payload.password, user["password_hash"]):
        return unauthorized("账号或密码错误")
    token = db.create_session(user["id"])
    profile = db.get_user_profile(user["id"])
    return {
        "ok": True,
        "session_token": token,
        "user": profile,
        "time": now(),
    }


@app.get("/api/v1/auth/state")
def auth_state(request: Request) -> object:
    profile = current_user(request)
    if isinstance(profile, JSONResponse):
        return profile
    return {
        "ok": True,
        "authorized": True,
        "user": profile,
        "time": now(),
    }


@app.post("/api/v1/auth/logout")
def logout(request: Request) -> object:
    token = bearer_token(request)
    if token:
        db.delete_session(token)
    return {"ok": True, "time": now()}


@app.get("/api/v1/audit/logs")
def audit_logs(request: Request) -> object:
    profile = current_user(request)
    if isinstance(profile, JSONResponse):
        return profile
    return {"ok": True, "items": db.list_audit(tenant_of(profile))}


@app.get("/auto-performance.js", response_class=PlainTextResponse)
def auto_performance_js() -> object:
    """注入到客服小助手"自动业绩"弹窗的脚本：在客服登录态内采集会话数据。"""
    import pathlib as _pl
    _cands = [
        _pl.Path(__file__).resolve().parent / "auto_performance_injected.js",
        _pl.Path(DATA_DIR).parent / "code" / "python" / "auto_performance_injected.js",
        _pl.Path(r"C://Users//Administrator//AppData//Roaming//own-workbench//code//python//auto_performance_injected.js"),
        _pl.Path(r"C://Users//Administrator//AppData//Local//Programs//own-workbench//resources//code//python//auto_performance_injected.js"),
    ]
    for _f in _cands:
        try:
            if _f.exists():
                return _f.read_text(encoding="utf-8")
        except Exception:
            pass
    return "console.warn('[AR_perf] 注入脚本不存在');"


@app.post("/api/v1/auto/perf-report")
async def auto_perf_report(request: Request) -> object:
    """接收客服弹窗注入脚本上报的会话数据。"""
    try:
        payload = await request.json()
    except Exception:
        return {"ok": False, "error": "invalid json"}
    _log = __import__("pathlib").Path(DATA_DIR) / "auto_perf_report.log"
    with open(_log, "a", encoding="utf-8") as _fh:
        _fh.write(__import__("datetime").datetime.now().isoformat() + " " +
                  __import__("json").dumps(payload, ensure_ascii=False)[:500] + "\n")
    return {"ok": True}


_PERF_COMMANDS: dict = {}

@app.get("/api/v1/auto/perf-command")
def auto_perf_command(staff: str = "") -> object:
    """注入脚本轮询命令；返回待执行命令并消费。"""
    key = staff or "_all"
    cmd = _PERF_COMMANDS.pop(key, None) or _PERF_COMMANDS.pop("_all", None)
    return {"cmd": cmd or ""}


@app.post("/api/v1/auto/perf-command/queue")
async def auto_perf_command_queue(request: Request) -> object:
    """外部下发命令给注入脚本（如 open_perf_window）。"""
    try:
        body = await request.json()
    except Exception:
        return {"ok": False, "error": "invalid json"}
    _PERF_COMMANDS[str(body.get("staff") or "_all")] = str(body.get("cmd") or "")
    return {"ok": True, "queued": body.get("cmd")}


@app.post("/api/v1/auto/perf-command-ack")
async def auto_perf_command_ack(request: Request) -> object:
    try:
        body = await request.json()
    except Exception:
        return {"ok": False}
    from pathlib import Path
    with open(Path(DATA_DIR) / "auto_perf_ack.log", "a", encoding="utf-8") as _fh:
        _fh.write(__import__("datetime").datetime.now().isoformat() + " " +
                  __import__("json").dumps(body, ensure_ascii=False) + "\n")
    return {"ok": True}


@app.get("/api/v1/auto/perf/tasks")
def auto_perf_tasks() -> object:
    """供客服小助手注入脚本拉取待判定任务（eligible 且未判定的候选）。"""
    import json as _j
    rows = db.list_claim_candidates("t-demo", status="eligible", limit=20)
    tasks = []
    for r in rows:
        facts = r.get("facts") or {}
        ev = r.get("evidence") or {}
        # 只给还没成功判定、且有设备号和付款时间的候选
        if (ev.get("attribution") or {}).get("valid"):
            continue
        dev = str(facts.get("order_vcode") or r.get("device_no") or "")
        paid = str(facts.get("order_time") or "")
        if not dev or not paid:
            continue
        tasks.append({"cid": r.get("id"), "device": dev, "paid": paid})
    return {"ok": True, "tasks": tasks}


@app.post("/api/v1/auto/perf/messages")
async def auto_perf_messages(request: Request) -> object:
    """注入脚本上报某客户的会话消息 → core 做归属判定并写回候选。"""
    import json as _j
    from .claim import attribution as _attr
    try:
        body = await request.json()
    except Exception:
        return {"ok": False, "error": "invalid json"}
    cid = str(body.get("cid") or "")
    messages = body.get("messages") or []
    staff_id = str(body.get("staff_id") or "")
    cand = db.get_claim_candidate("t-demo", cid)
    if not cand:
        return {"ok": False, "error": "candidate not found"}
    facts = cand.get("facts") or {}
    paid = facts.get("order_time") or facts.get("paid_at") or ""
    verdict = _attr.judge_attribution(paid, messages, staff_id)
    ev = dict(cand.get("evidence") or {})
    ev["attribution"] = verdict
    ev["attribution"]["source"] = "injected_kefu_assistant"
    db.update_claim_candidate_evidence("t-demo", cid, ev)
    _log = __import__("pathlib").Path(DATA_DIR) / "auto_perf_judge.log"
    with open(_log, "a", encoding="utf-8") as _fh:
        _fh.write(__import__("datetime").datetime.now().isoformat() + " " +
                  _j.dumps({"cid": cid[:16], "device": body.get("device"),
                            "msgs": len(messages), "valid": verdict.get("valid"),
                            "code": verdict.get("code")}, ensure_ascii=False) + "\n")
    return {"ok": True, "valid": verdict.get("valid"), "code": verdict.get("code")}


@app.get("/api/v1/auto/status")
def auto_status(request: Request) -> object:
    """自动巡检的运行状态：是否在跑、跑了几轮、最近一轮结果。"""
    profile = current_user(request)
    if isinstance(profile, JSONResponse):
        return profile
    from . import auto_service

    return {"ok": True, **auto_service.status()}


@app.post("/api/v1/auto/start")
def auto_start(request: Request) -> object:
    profile = current_user(request)
    if isinstance(profile, JSONResponse):
        return profile
    from . import auto_service, settings as app_settings

    # 手动开始 = 明确要巡检：先清掉上次的软暂停标记，否则线程起来也会每轮跳过
    app_settings.save({"paused": False})
    info = auto_service.maybe_start()
    db.add_audit(tenant_of(profile), actor_of(profile), "auto.start", "runner", "ok", info)
    return {"ok": True, **info}


@app.get("/api/v1/auto/range")
def auto_range_get(request: Request) -> object:
    """抓取客户的时间范围设置（按会话最后消息时间）。"""
    profile = current_user(request)
    if isinstance(profile, JSONResponse):
        return profile
    from . import auto_service, settings as app_settings

    cfg = app_settings.load()
    return {"ok": True, "from_date": cfg.get("range_from", ""), "to_date": cfg.get("range_to", ""),
            "label": app_settings.range_label(cfg),
            "config": (auto_service.status() or {}).get("config", {})}


@app.post("/api/v1/auto/range")
def auto_range_set(request: Request, payload: dict[str, Any] | None = None) -> object:
    """保存抓取范围。空字符串=不限制该端，两端都空则回到「当月」。"""
    profile = current_user(request)
    if isinstance(profile, JSONResponse):
        return profile
    from . import settings as app_settings

    body = payload or {}
    raw_from = str(body.get("from_date") or "").strip()
    raw_to = str(body.get("to_date") or "").strip()
    parsed: dict[str, str] = {}
    for key, value in (("from_date", raw_from), ("to_date", raw_to)):
        if not value:
            parsed[key] = ""
            continue
        text = value.replace("/", "-")
        fmt = "%Y-%m-%d" if text.count("-") == 2 else "%m-%d"
        try:
            dt = datetime.strptime(text, fmt)
        except ValueError:
            return JSONResponse(status_code=400,
                                content={"ok": False, "error": f"日期格式不对：{value}（用 2026-11-25 或 11-25）"})
        if fmt == "%m-%d":
            dt = dt.replace(year=datetime.now().year)
        parsed[key] = dt.strftime("%Y-%m-%d")
    if parsed["from_date"] and parsed["to_date"] and parsed["from_date"] > parsed["to_date"]:
        return JSONResponse(status_code=400, content={"ok": False, "error": "起始日期不能晚于结束日期"})

    cfg = app_settings.save({"range_from": parsed["from_date"], "range_to": parsed["to_date"]})
    label = app_settings.range_label(cfg)
    db.add_audit(tenant_of(profile), actor_of(profile), "auto.range.set", "runner", "ok",
                 {"from": cfg.get("range_from"), "to": cfg.get("range_to")})
    return {"ok": True, "from_date": cfg.get("range_from", ""), "to_date": cfg.get("range_to", ""),
            "label": label}


@app.get("/api/v1/auto/target")
def auto_target_get(request: Request) -> object:
    """本班次目标单量（0=不限）与进度。只统计成功提交的业绩。"""
    profile = current_user(request)
    if isinstance(profile, JSONResponse):
        return profile
    from . import auto_service, settings as app_settings

    cfg = app_settings.load()
    status = auto_service.status() or {}
    return {"ok": True,
            "target_batch": int(cfg.get("target_batch") or 0),
            "target_base": int(cfg.get("target_base") or 0),
            "today_submitted": status.get("today_submitted"),
            "done": status.get("target_done"),
            "target_reached": bool(status.get("target_reached")),
            "target_left": status.get("target_left")}


@app.post("/api/v1/auto/target")
def auto_target_set(request: Request, payload: dict[str, Any] | None = None) -> object:
    """设置本班次目标单量：界面「50 单 / 100 单」按钮调用，0=取消目标。

    计数口径固定为「成功提交」的业绩（claim_registrations: mode=submit & status=success），
    并且以**点按钮那一刻的今日已提交数**为基线：
    - 已达标后再点同一个数字 = 再来一批（基线重设），接着后面的客户继续跑；
    - 未达标时重复点同一个数字 = 幂等，不会把进度清零。
    """
    profile = current_user(request)
    if isinstance(profile, JSONResponse):
        return profile
    from . import auto_service, settings as app_settings

    body = payload or {}
    raw = body.get("batch", body.get("target_batch", body.get("target_daily", body.get("target", 0))))
    try:
        batch = max(0, int(raw or 0))
    except (TypeError, ValueError):
        return JSONResponse(status_code=400, content={"ok": False, "error": f"目标单量必须是整数：{raw}"})
    if batch > 2000:
        return JSONResponse(status_code=400, content={"ok": False, "error": "目标单量过大（最多 2000）"})

    cfg = app_settings.load()
    status = auto_service.status() or {}
    submitted = int(status.get("today_submitted") or 0)
    cur_batch = int(cfg.get("target_batch") or 0)
    cur_base = int(cfg.get("target_base") or 0)
    cur_done = max(0, submitted - cur_base)
    if batch > 0 and batch == cur_batch and cur_done < cur_batch:
        patch = {"target_batch": batch}            # 同一批进行中：幂等，基线不动
    elif batch > 0:
        patch = {"target_batch": batch, "target_base": submitted}   # 新一批：从当前计数起算
    else:
        patch = {"target_batch": 0, "target_base": 0}               # 取消目标

    cfg = app_settings.save(patch)
    status = auto_service.status() or {}
    db.add_audit(tenant_of(profile), actor_of(profile), "auto.target.set", "runner", "ok",
                 {"batch": batch, "base": cfg.get("target_base"), "today_submitted": submitted})
    return {"ok": True,
            "target_batch": int(cfg.get("target_batch") or 0),
            "target_base": int(cfg.get("target_base") or 0),
            "today_submitted": status.get("today_submitted"),
            "done": status.get("target_done"),
            "target_reached": bool(status.get("target_reached")),
            "target_left": status.get("target_left")}


@app.get("/api/v1/auto/star-colors")
def auto_star_colors_get(request: Request) -> object:
    """界面可选的星标颜色：只列客服列表当前实际出现的颜色。"""
    profile = current_user(request)
    if isinstance(profile, JSONResponse):
        return profile
    from . import star_colors, settings as app_settings

    colors = star_colors.available()
    current = str(app_settings.load().get("star_color") or "#FF9900")
    return {"ok": True, "colors": colors, "current": current,
            "current_label": star_colors.label(current),
            "current_text_color": star_colors.text_color(current)}


@app.post("/api/v1/auto/star-color")
def auto_star_color_set(request: Request, payload: dict[str, Any] | None = None) -> object:
    """固定星标颜色；只接受当前星标列表里有的颜色，any 表示不限（兼容旧用法）。"""
    profile = current_user(request)
    if isinstance(profile, JSONResponse):
        return profile
    from . import star_colors, settings as app_settings

    body = payload or {}
    raw = str(body.get("color", body.get("star_color", "")) or "").strip()
    want = star_colors.normalize(raw)
    if want in ("", "ANY", "*"):
        value = "any"
    else:
        value = next((c["value"] for c in star_colors.available()
                      if star_colors.normalize(c["value"]) == want), "")
        if not value:
            return JSONResponse(
                status_code=400,
                content={"ok": False, "error": f"只能固定当前星标列表里有的颜色：{raw}"})

    cfg = app_settings.save({"star_color": value})
    db.add_audit(tenant_of(profile), actor_of(profile), "auto.star_color.set", "runner", "ok",
                 {"color": value, "label": star_colors.label(value)})
    return {"ok": True, "star_color": value, "label": star_colors.label(value),
            "text_color": star_colors.text_color(value)}


@app.post("/api/v1/auto/import/preview")
def auto_import_preview(request: Request, payload: dict[str, Any] | None = None) -> object:
    """解析导入文件里的设备号，只预览不写库。"""
    profile = current_user(request)
    if isinstance(profile, JSONResponse):
        return profile
    from . import import_service

    body = payload or {}
    return import_service.parse_file(str(body.get("filename") or ""),
                                     str(body.get("content") or ""))


@app.post("/api/v1/auto/import/run")
def auto_import_run(request: Request, payload: dict[str, Any] | None = None) -> object:
    """启动后台导入任务，立即返回 job_id；导入期间暂停巡检，结束后恢复。"""
    profile = current_user(request)
    if isinstance(profile, JSONResponse):
        return profile
    from . import import_service

    body = payload or {}
    dry_run = bool(body.get("dry_run", False))
    return import_service.start_job(str(body.get("filename") or ""),
                                    str(body.get("content") or ""), dry_run)


@app.get("/api/v1/auto/import/status")
def auto_import_status(request: Request) -> object:
    """查询导入任务进度：done/total、逐设备结果、是否完成。"""
    profile = current_user(request)
    if isinstance(profile, JSONResponse):
        return profile
    from . import import_service

    return import_service.job_status(request.query_params.get("job_id", ""))


@app.post("/api/v1/auto/pickup/run")
def auto_pickup_run(request: Request, payload: dict[str, Any] | None = None) -> object:
    """启动捡单：检索当前客服+当月「有订购但未标星」客户并提交业绩（后台任务）。"""
    profile = current_user(request)
    if isinstance(profile, JSONResponse):
        return profile
    from . import pickup

    body = payload or {}
    return pickup.start_pickup(dry_run=bool(body.get("dry_run", False)))


@app.get("/api/v1/auto/pickup/status")
def auto_pickup_status(request: Request) -> object:
    """查询捡单任务进度。"""
    profile = current_user(request)
    if isinstance(profile, JSONResponse):
        return profile
    from . import pickup

    return pickup.job_status(request.query_params.get("job_id", ""))


@app.post("/api/v1/auto/browser-mode")
def auto_browser_mode(request: Request, payload: dict[str, Any] | None = None) -> object:
    """浏览器模式：外部 Edge 已移除，固定内嵌窗口 9223。接口保留供老客户端兼容。"""
    profile = current_user(request)
    if isinstance(profile, JSONResponse):
        return profile
    from . import settings as app_settings

    body = payload or {}
    mode = str(body.get("mode") or "").strip().lower()
    if mode == "external":
        return {"ok": False, "error": "外部浏览器模式已移除，当前固定使用内嵌窗口"}
    if mode not in {"", "embedded"}:
        return {"ok": False, "error": "浏览器模式固定为内嵌窗口"}
    # 清掉老配置残留，保证下次启动不再读外部模式
    app_settings.save({"browser_mode": "embedded"})
    db.add_audit(tenant_of(profile), actor_of(profile), "auto.browser.mode", "runner", "ok",
                 {"mode": "embedded"})
    return {"ok": True, "mode": "embedded", "restart_required": False}


@app.post("/api/v1/auto/pause")
def auto_pause(request: Request, payload: dict[str, Any] | None = None) -> object:
    """暂停/恢复自动巡检：人工核实、定向重跑时先暂停，避免抢占客服页面。"""
    profile = current_user(request)
    if isinstance(profile, JSONResponse):
        return profile
    from . import settings as app_settings

    body = payload or {}
    paused = bool(body.get("paused", True))
    cfg = app_settings.save({"paused": paused})
    db.add_audit(tenant_of(profile), actor_of(profile),
                 "auto.pause" if paused else "auto.resume", "runner", "ok", {})
    return {"ok": True, "paused": bool(cfg.get("paused"))}


@app.post("/api/v1/auto/dry-run")
def auto_dry_run(request: Request, payload: dict[str, Any] | None = None) -> object:
    """仅预演开关：后台巡检每轮重读，正在跑的轮次在提交前也会重读。"""
    profile = current_user(request)
    if isinstance(profile, JSONResponse):
        return profile
    from . import settings as app_settings

    body = payload or {}
    dry = bool(body.get("dry_run", True))
    cfg = app_settings.save({"auto_dry_run": dry})
    db.add_audit(tenant_of(profile), actor_of(profile),
                 "auto.dry_run.on" if dry else "auto.dry_run.off", "runner", "ok", {})
    return {"ok": True, "dry_run": bool(cfg.get("auto_dry_run"))}


@app.post("/api/v1/claim/evidence-auto")
def claim_evidence_auto(request: Request, payload: dict[str, Any] | None = None) -> object:
    """界面「立即跑一轮」：在进程内跑，打包版也能用。"""
    profile = current_user(request)
    if isinstance(profile, JSONResponse):
        return profile
    from . import auto_service

    body = payload or {}
    dry_run = bool(body.get("dry_run", True))
    limit = max(1, min(int(body.get("limit", 10) or 10), 50))
    try:
        data = auto_service.run_once(dry_run=dry_run, limit=limit)
        if data.get("busy"):
            return {"ok": False, "busy": True, "message": data.get("message"), "dry_run": dry_run}
        db.add_audit(
            tenant_of(profile), actor_of(profile), "claim.evidence.auto.api", "batch", "ok",
            {"dry_run": dry_run, "limit": limit, "submitted": data.get("submitted"),
             "screenshotted": data.get("screenshotted")},
        )
        return {"ok": True, "dry_run": dry_run, **data}
    except Exception as exc:  # noqa: BLE001
        db.add_audit(
            tenant_of(profile), actor_of(profile), "claim.evidence.auto.api", "batch", "failed",
            {"dry_run": dry_run, "limit": limit, "error": str(exc)[:300]},
        )
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


@app.get("/api/v1/claim/candidates")
def claim_candidates(
    request: Request,
    status: str = "",
    limit: int = 100,
    include_duplicates: bool = False,
) -> object:
    profile = current_user(request)
    if isinstance(profile, JSONResponse):
        return profile
    return list_candidates(tenant_of(profile), status, limit, include_duplicates)


def current_operator() -> str:
    """这台机器当前登录的售后账号（手机号）。取不到返回空串。"""
    try:
        from .accounts import detect

        return str((detect().get("aftersales") or {}).get("username") or "")
    except Exception:
        return ""


@app.get("/api/v1/claim/submitted")
def claim_submitted(
    request: Request, page: int = 1, page_size: int = 10, all: bool = False,
    source: str = "", date_mode: str = "", date_from: str = "", date_to: str = "",
) -> object:
    """已成功提交的业绩（分页），用于界面核对与截图预览。

    默认只返回**当前登录售后账号**提交的记录：换个人登录，列表就是那个人的。
    all=true 才看全部账号（含 1.1.26 之前没记操作人的历史数据）。
    """
    profile = current_user(request)
    if isinstance(profile, JSONResponse):
        return profile
    operator = "" if all else current_operator()
    source = source if source in ("custom", "normal") else ""
    data = list_submitted(tenant_of(profile), page, page_size, operator=operator, source=source,
                          date_mode=date_mode, date_from=date_from, date_to=date_to)
    data["operator"] = operator
    data["scope"] = "all" if all else "current"
    data["source"] = source
    data["date_mode"] = date_mode
    # 只在"看当前账号"时提示：历史单没记操作人，不是数据丢了
    data["legacy_total"] = 0 if all else db.count_unattributed_registrations(tenant_of(profile), "success")
    return data


@app.get("/api/v1/claim/failed")
def claim_failed(
    request: Request, page: int = 1, page_size: int = 10, all: bool = False,
    date_mode: str = "", date_from: str = "", date_to: str = "",
) -> object:
    """提交失败的业绩（分页）：字段与「已提交业绩」一致，另带失败原因与尝试次数。"""
    profile = current_user(request)
    if isinstance(profile, JSONResponse):
        return profile
    operator = "" if all else current_operator()
    data = list_failed(tenant_of(profile), page, page_size, operator=operator,
                       date_mode=date_mode, date_from=date_from, date_to=date_to)
    data["operator"] = operator
    data["scope"] = "all" if all else "current"
    data["date_mode"] = date_mode
    data["legacy_total"] = 0 if all else db.count_unattributed_registrations(tenant_of(profile), "failed")
    return data


@app.get("/api/v1/claim/preview")
def claim_preview(
    request: Request, page: int = 1, page_size: int = 10, all: bool = False
) -> object:
    """仅预演产生的订单与截图（尚未提交）：界面「预览」按钮用。"""
    profile = current_user(request)
    if isinstance(profile, JSONResponse):
        return profile
    operator = "" if all else current_operator()
    data = list_preview(tenant_of(profile), page, page_size, operator=operator)
    data["operator"] = operator
    data["scope"] = "all" if all else "current"
    return data


@app.get("/api/v1/auto/pickup/preview")
def auto_pickup_preview(request: Request, job_id: str = "") -> object:
    """本轮捡单的符合订单（eligible 候选）+ 截图，供「符合」卡片点击预览。"""
    profile = current_user(request)
    if isinstance(profile, JSONResponse):
        return profile
    from . import db, pickup
    from .claim.screenshots import screenshot_path
    import base64, io

    status = pickup.job_status(job_id)
    if not status.get("ok"):
        return {"ok": False, "error": status.get("error") or "任务不存在"}
    started = str(status.get("started_at") or "")
    dry_run = bool(status.get("dry_run"))

    def thumb(relative: str) -> str:
        if not relative:
            return ""
        try:
            from PIL import Image
            img = Image.open(screenshot_path(relative))
            img.thumbnail((480, 480))
            buf = io.BytesIO()
            img.convert("RGB").save(buf, format="JPEG", quality=72)
            return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
        except (OSError, ValueError):
            return ""

    rows = db.list_claim_candidates(tenant_of(profile), status="eligible", limit=2000)
    items = []
    for cand in rows:
        if started and str(cand.get("created_at") or "") < started:
            continue
        facts = cand.get("facts") or {}
        evidence = cand.get("evidence") or {}
        shots = []
        for i, shot in enumerate(evidence.get("screenshots") or []):
            shots.append({"index": i,
                          "label": str(shot.get("label") or f"截图 {i + 1}"),
                          "thumb": thumb(str(shot.get("file") or ""))})
        attr = evidence.get("attribution") or {}
        items.append({
            "candidate_id": cand.get("id"),
            "order_no": cand.get("order_no") or facts.get("order_no") or "",
            "device_no": cand.get("device_no") or facts.get("order_vcode") or "",
            "customer": facts.get("order_phone") or cand.get("device_no") or "",
            "meal": facts.get("meal_name") or "",
            "amount": facts.get("order_amount"),
            "paid_at": facts.get("order_time") or "",
            "submitted_at": cand.get("created_at") or "",
            "label": "预演未提交" if dry_run else "已提交",
            "attribution": str(attr.get("reason") or ""),
            "shots": shots,
        })
    return {"ok": True, "items": items, "total": len(items), "dry_run": dry_run}


# ---- 待提交业绩处理（补截图 / 批量提交）----
@app.get("/api/v1/auto/pickup/pending")
def auto_pickup_pending(request: Request, all_months: bool = False,
                        include_starred: bool = False,
                        submittable_only: bool = True) -> object:
    """列出 eligible 候选（默认当前月、排除星标巡检），供「处理捡单」弹窗。"""
    profile = current_user(request)
    if isinstance(profile, JSONResponse):
        return profile
    from . import pending_service
    return pending_service.list_pending(tenant_of(profile), all_months=all_months,
                                        include_starred=include_starred,
                                        submittable_only=submittable_only)


@app.post("/api/v1/auto/pickup/backfill")
def auto_pickup_backfill(request: Request, payload: dict[str, Any] | None = None) -> object:
    """给勾选候选补截图。dry_run=True 只补图不提交。"""
    profile = current_user(request)
    if isinstance(profile, JSONResponse):
        return profile
    from . import pending_service
    body = payload or {}
    ids = body.get("candidate_ids") or []
    if isinstance(ids, str):
        ids = [x.strip() for x in ids.split(",") if x.strip()]
    return pending_service.start_backfill(ids, dry_run=bool(body.get("dry_run", True)))


@app.get("/api/v1/auto/pickup/backfill/status")
def auto_pickup_backfill_status(job_id: str) -> object:
    from . import pending_service
    return pending_service.job_status(job_id)


@app.post("/api/v1/auto/pickup/submit-selected")
def auto_pickup_submit_selected(request: Request, payload: dict[str, Any] | None = None) -> object:
    """对勾选的候选（须已补截图）逐条真实提交业绩。"""
    profile = current_user(request)
    if isinstance(profile, JSONResponse):
        return profile
    from . import pending_service
    body = payload or {}
    ids = body.get("candidate_ids") or []
    if isinstance(ids, str):
        ids = [x.strip() for x in ids.split(",") if x.strip()]
    return pending_service.submit_selected(ids, actor_of(profile))


@app.get("/api/v1/claim/submitted/{candidate_id}/screenshot/{index}")
def claim_submitted_screenshot(candidate_id: str, index: int, request: Request) -> object:
    profile = current_user(request)
    if isinstance(profile, JSONResponse):
        return profile
    return get_screenshot(tenant_of(profile), candidate_id, index)


@app.get("/api/v1/claim/candidates/{candidate_id}/screenshots")
def claim_screenshots(candidate_id: str, request: Request) -> object:
    profile = current_user(request)
    if isinstance(profile, JSONResponse):
        return profile
    return list_screenshots(tenant_of(profile), candidate_id)


@app.post("/api/v1/claim/candidates/{candidate_id}/register/preview")
def claim_register_preview(candidate_id: str, request: Request) -> object:
    profile = current_user(request)
    if isinstance(profile, JSONResponse):
        return profile
    return build_registration_preview(tenant_of(profile), candidate_id, actor_of(profile))


@app.post("/api/v1/claim/candidates/{candidate_id}/register")
def claim_register(candidate_id: str, payload: RegisterRequest, request: Request) -> object:
    profile = current_user(request)
    if isinstance(profile, JSONResponse):
        return profile
    return submit_registration(
        tenant_of(profile),
        candidate_id,
        actor_of(profile),
        payload.confirmed,
        payload.dry_run,
    )


@app.get("/api/v1/claim/candidates/{candidate_id}/registrations")
def claim_registrations(candidate_id: str, request: Request) -> object:
    profile = current_user(request)
    if isinstance(profile, JSONResponse):
        return profile
    return {"ok": True, "items": db.list_claim_registrations(tenant_of(profile), candidate_id, 50)}


@app.get("/api/v1/claim/unstar/pending")
def claim_unstar_pending(request: Request, status: str = "", limit: int = 100) -> object:
    profile = current_user(request)
    if isinstance(profile, JSONResponse):
        return profile
    return list_pending(tenant_of(profile), status, limit)


@app.post("/api/v1/claim/unstar/pending/retry-all")
def claim_unstar_retry_all(request: Request) -> object:
    profile = current_user(request)
    if isinstance(profile, JSONResponse):
        return profile
    return retry_all_pending(tenant_of(profile), actor_of(profile))


@app.get("/{full_path:path}")
def static_app(full_path: str) -> object:
    if full_path.startswith("api/"):
        return JSONResponse({"ok": False, "error": "not found"}, status_code=404)
    if full_path:
        candidate = RENDERER_DIR / full_path
        if candidate.is_file():
            return FileResponse(candidate)
    index = RENDERER_DIR / "index.html"
    if index.exists():
        return FileResponse(index)
    return JSONResponse({"ok": False, "error": "renderer not built"}, status_code=404)
