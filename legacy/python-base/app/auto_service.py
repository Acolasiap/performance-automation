#!/usr/bin/env python
"""应用内自动巡检。

为什么不做成子进程 / bat：
  打包版没有 .venv，`sys.executable` 指向 workbench-core.exe，
  用 subprocess 调脚本会变成再起一个后端服务。所以直接在 FastAPI 进程里
  开一个后台守护线程跑 `auto_runner.run_loop`，把日志写进数据目录。

开关：
  WORKBENCH_AUTO=0        关闭（默认 1，打包版由 Electron daemon 设置）
  WORKBENCH_AUTO_INTERVAL 增量轮间隔秒（默认 90）
  WORKBENCH_AUTO_RECENT   只看最近 N 分钟有消息的星标客户（默认 15）
  WORKBENCH_AUTO_DRY_RUN=1 只截图不提交（排障用）
"""
from __future__ import annotations

import asyncio
import os
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

_SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
_LOCK = threading.Lock()
_thread: threading.Thread | None = None
_runner = None


def _load_runner():
    """延迟导入：scripts/auto_runner.py 依赖 run_evidence_auto，导入较重。"""
    global _runner
    if _runner is not None:
        return _runner
    if str(_SCRIPTS) not in sys.path:
        sys.path.insert(0, str(_SCRIPTS))
    import auto_runner  # noqa: PLC0415

    _runner = auto_runner
    return _runner


def default_args() -> SimpleNamespace:
    """只跑全量：每轮把当月星标客户全部扫一遍，轮间只歇 interval 秒。

    单客户约 5-6 秒，29 个客户一轮约 3 分钟，所以 90 秒的间隔实际等于「连续循环」。
    full_every=0 让每一轮都判定为全量（recent_minutes 随之被忽略、上限取 full_limit）。
    """
    from . import settings as app_settings

    cfg = app_settings.load()
    # 外部 Edge 模式已移除：固定用内嵌客服窗口 9223 + 隐藏工作窗口。
    port = int(os.environ.get("KEFU_CDP_PORT", "9223"))
    return SimpleNamespace(
        port=port,
        single_page=None,
        # 隐藏工作窗口执行抓取，主客服窗口继续回复客户
        worker_window=True,
        worker_index=1,
        interval=int(os.environ.get("WORKBENCH_AUTO_INTERVAL", "15")),  # 轮间只歇 15 秒，配合 0 的全量间隔接近连续扫描
        recent_minutes=0,
        full_every=0,
        limit=int(os.environ.get("WORKBENCH_AUTO_LIMIT", "20")),   # 每轮 20 个，降低售后查询频率
        full_limit=int(os.environ.get("WORKBENCH_AUTO_LIMIT", "20")),
        max_per_day=int(os.environ.get("WORKBENCH_AUTO_MAX_PER_DAY", "0")),
        any_month=False,
        star_color=(os.environ.get("WORKBENCH_STAR_COLOR")
                    or str(cfg.get("star_color") or "#FF9900")),  # 界面可固定星标颜色；传 any 放开
        # 2026-12-10：固定按当前自然月扫描，忽略界面旧的时间范围设置
        # （旧筛选会只留下"聊完很久、单已榨干"的客户，导致巡检空转卡住）
        from_date="",  # 抓取客户起始日：强制空 → customer_window 走"当月"分支
        to_date="",    # 抓取客户结束日
        skip=int(cfg.get("cursor") or 0),            # 轮转游标
        # 单客户超时：用户 2026-12-05 确认多笔订单客户几乎为 0，60s 会让卡住的
        # 客户每轮白耗 60s（两个顽固客户就占一轮 120s）。默认改 25s 快速跳过，
        # 真有多笔登记需求时用 WORKBENCH_STAR_TIMEOUT=60 覆盖。
        star_timeout=int(os.environ.get("WORKBENCH_STAR_TIMEOUT", "45")),
        round_budget=int(os.environ.get("WORKBENCH_ROUND_BUDGET", "480")),  # 整轮预算 8 分钟
        dry_run=os.environ.get("WORKBENCH_AUTO_DRY_RUN") == "1",
        unstar=True,
        unstar_port=port,
        unstar_headless=False,
        unstar_no_launch=True,
    )


def maybe_start() -> dict:
    """FastAPI 启动时调一次：随应用启动常驻，重复调用不会起第二个循环。"""
    global _thread
    flag = str(os.environ.get("WORKBENCH_AUTO", "1")).strip().lower()
    if flag in {"0", "false", "no", "off"}:
        return {"started": False, "reason": "WORKBENCH_AUTO 已关闭"}
    with _LOCK:
        if _thread and _thread.is_alive():
            return {"started": False, "reason": "自动巡检已在运行"}
        runner = _load_runner()
        args = default_args()
        _thread = threading.Thread(target=runner.run_loop, args=(args,),
                                   name="auto-runner", daemon=True)
        _thread.start()
        return {"started": True, "port": args.port, "interval": args.interval,
                "max_per_day": args.max_per_day, "dry_run": args.dry_run}


def status() -> dict:
    runner = _load_runner()
    data = dict(runner.STATE)
    data["thread_alive"] = bool(_thread and _thread.is_alive())
    data["log"] = str(runner.LOG_PATH)
    # 供界面直接展示：今日已提交笔数、待取消星标条数
    try:
        data["today_submitted"] = runner.today_submitted()
    except Exception:
        data["today_submitted"] = None
    try:
        data["star_pending"] = (runner.ev.db.star_pending_counts("t-demo") or {}).get("pending", 0)
    except Exception:
        data["star_pending"] = None
    # 抓取范围实时读取，改完立刻反映到界面（不受启动时 config 快照影响）
    try:
        from . import settings as app_settings

        cfg = app_settings.load()
        data["range"] = {"from": cfg.get("range_from", ""), "to": cfg.get("range_to", ""),
                         "label": app_settings.range_label(cfg)}
        data["paused"] = bool(cfg.get("paused"))
        # 本班次目标：target_batch=目标单量，target_base=点按钮那一刻的今日已提交数
        data["target_batch"] = int(cfg.get("target_batch") or 0)
        data["target_base"] = int(cfg.get("target_base") or 0)
        data["star_color"] = str(cfg.get("star_color") or "#FF9900")
        data["auto_dry_run"] = bool(cfg.get("auto_dry_run"))
        # 外部模式已移除；保留 browser_mode 字段给老前端兼容，恒为 embedded
        data["browser_mode"] = "embedded"
    except Exception:
        data["range"] = {"from": "", "to": "", "label": "当月"}
        data["paused"] = False
        data["target_batch"] = 0
        data["target_base"] = 0
        data["star_color"] = "#FF9900"
        data["auto_dry_run"] = False
        data["browser_mode"] = "embedded"
    # 本班次进度：只按「成功提交」计数（今日累计 - 基线）
    try:
        batch = int(data.get("target_batch") or 0)
        base = int(data.get("target_base") or 0)
        submitted = int(data.get("today_submitted") or 0)
        done = max(0, submitted - base)
        data["target_done"] = done
        data["target_reached"] = bool(batch > 0 and done >= batch)
        data["target_left"] = max(0, batch - done) if batch > 0 else None
    except Exception:
        data["target_done"] = 0
        data["target_reached"] = False
        data["target_left"] = None
    return data


def run_once(dry_run: bool = False, limit: int = 10) -> dict:
    """界面「跑一轮」用：与后台循环共用 ROUND_LOCK，避免同时操作同一个页面。

    后台正在跑整轮时直接返回 busy，不要傻等——一轮可能要十几分钟。
    """
    runner = _load_runner()
    args = default_args()
    args.limit = max(1, min(int(limit or 10), 50))
    if not runner.ROUND_LOCK.acquire(blocking=False):
        st = runner.STATE
        return {"ok": False, "busy": True,
                "message": f"后台巡检正在跑第 {st.get('rounds', 0)} 轮，请等这轮结束后再手动触发"}
    try:
        report = asyncio.run(runner.ev.run_starred(
            runner.make_args(args, dry_run=dry_run, full=False, target_id="")))
        if not dry_run and args.unstar:
            try:
                report["unstar"] = runner.unstar_cdp.sweep(
                    runner.TENANT, port=args.unstar_port, no_launch=True, log=runner.log)
            except Exception as exc:  # noqa: BLE001
                report["unstar"] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        return report
    finally:
        runner.ROUND_LOCK.release()


def run_import(dry_run: bool = False, candidate_ids: str = "", progress_cb=None,
               lock_wait: int = 600) -> dict:
    """导入文件专用：只跑指定候选，不遍历星标列表；与后台巡检共用页面锁。

    暂停是软暂停：只阻止下一轮启动，当前正在跑的那一轮仍持有 ROUND_LOCK。
    用户点「暂停」后立即导入时，不能因为这一轮还在跑就把全部订单跳过——
    改为等待当前轮收尾（默认最多 lock_wait 秒）再抢锁，期间把等待状态回传界面。
    """
    runner = _load_runner()
    ids = str(candidate_ids or "").strip()
    if not ids:
        return {"ok": False, "error": "没有可导入的候选"}
    # 浏览器模式必须跟巡检保持一致：外部 Edge 走它自己的调试端口（Edge 支持
    # Target.createTarget 新开页卡）；内嵌模式才用 Electron 的隐藏工作窗口。
    # 之前这里写死 9223 + worker_window，外部 Edge 模式下 9223 里没有聊天会话，
    # 隐藏窗口也可能不存在，于是必报「后台页卡 WebSocket 未就绪」。
    # 外部 Edge 模式已移除：固定内嵌客服窗口 9223 + 隐藏工作窗口。
    port = int(os.environ.get("KEFU_CDP_PORT", "9223"))
    args = SimpleNamespace(
        attach=True,
        dry_run=bool(dry_run),
        limit=max(1, len(ids.split(",")) + 5),
        port=port,
        label="导入设备号聊天记录",
        no_launch=False,
        reuse=False,
        wait_login=0,
        candidate_ids=ids,
        progress_cb=progress_cb,
        worker_window=True,
        worker_index=1,
        single_page=None,
    )
    # 软暂停只挡下一轮，当前轮仍持有锁：先等它收尾，别再把整批订单标成「跳过」。
    waited = 0
    deadline = time.monotonic() + max(0, int(lock_wait or 0))
    while not runner.ROUND_LOCK.acquire(blocking=False):
        remain = deadline - time.monotonic()
        if remain <= 0:
            st = runner.STATE
            return {"ok": False, "busy": True,
                    "message": f"等待后台巡检当前轮结束超时（已等 {waited}s，第 {st.get('rounds', 0)} 轮），"
                               f"请稍后再试"}
        if callable(progress_cb):
            try:
                progress_cb({"event": "lock_wait", "waited": waited,
                             "round": int(runner.STATE.get("rounds") or 0)})
            except Exception:  # noqa: BLE001
                pass
        time.sleep(1)
        waited += 1
    try:
        return asyncio.run(runner.ev.run(args))
    finally:
        runner.ROUND_LOCK.release()
