#!/usr/bin/env python
"""业绩自动巡检守护进程（常驻）。

准实时：每 --interval 秒读一次星标会话列表，只处理最近 --recent-minutes 分钟有新消息的客户；
每隔 --full-every 秒做一次全量兜底扫描。合规候选自动提交，受 --max-per-day 限制。

用法：
    .venv/Scripts/python.exe python/scripts/auto_runner.py
    .venv/Scripts/python.exe python/scripts/auto_runner.py --dry-run          # 只截图不提交
    .venv/Scripts/python.exe python/scripts/auto_runner.py --interval 60 --max-per-day 30

前提：客服小助手已启动并登录（CDP 9222）。
停止：Ctrl+C（或在任务管理器结束该进程）。
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import signal
import socket
import sqlite3
import sys
import threading
import time
import urllib.request
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]          # python/
APP = ROOT.parent                                    # management-desktop/
# 数据库与日志：打包态由 daemon 传 WORKBENCH_DATA_DIR（%APPDATA%\own-workbench\data），
# 开发态回落项目 data/、reports/。
_DATA_DIR = os.environ.get("WORKBENCH_DATA_DIR")
DB_PATH = (Path(_DATA_DIR) / "workbench.sqlite3") if _DATA_DIR else (APP / "data" / "workbench.sqlite3")
LOG_DIR = (Path(_DATA_DIR) / "logs") if _DATA_DIR else (APP / "reports")
LOG_PATH = LOG_DIR / "auto_runner.log"
LOCK_PORT = 8799
TENANT = "t-demo"

sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import run_evidence_auto as ev  # noqa: E402

from app import settings as app_settings  # noqa: E402
from app.claim import unstar_cdp  # noqa: E402

STOP = False

# 同一时刻只允许跑一轮：后台守护线程和界面「立即跑一轮」共用这把锁，
# 否则两边会同时操作内嵌窗口那唯一一个页面。
ROUND_LOCK = threading.RLock()

# 供 /api/v1/auto/status 读取的运行状态
STATE: dict = {"running": False, "rounds": 0, "last": None,
               "started_at": "", "stopped_at": "", "config": {}}


def log(msg: str) -> None:
    line = f"[{datetime.now().strftime('%m-%d %H:%M:%S')}] {msg}"
    print(line, flush=True)
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        with LOG_PATH.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except OSError:
        pass


def acquire_lock() -> socket.socket | None:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind(("127.0.0.1", LOCK_PORT))
        s.listen(1)
        return s
    except OSError:
        s.close()
        return None


def cdp_alive(port: int) -> bool:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        opener.open(f"http://127.0.0.1:{port}/json/version", timeout=3).read()
        return True
    except Exception:
        return False


def today_submitted() -> int:
    if not DB_PATH.exists():
        return 0
    # 班次口径：应用启动时会把 shift_date 推进到当天；跨零点只要窗口没关就保持旧值，
    # 因此不会在 00:00 立刻清零，等用户关掉再打开时才换班。
    day = str(app_settings.load().get("shift_date") or "") or datetime.now().strftime("%Y-%m-%d")
    try:
        conn = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True, timeout=5)
        row = conn.execute(
            "select count(*) from claim_registrations "
            "where tenant_id=? and mode='submit' and status='success' and substr(created_at,1,10)=?",
            (TENANT, day),
        ).fetchone()
        conn.close()
        return int(row[0]) if row else 0
    except sqlite3.Error:
        return 0


def batch_reached(used: int, base: int, batch: int) -> bool:
    """本班次目标是否已达成。batch=0 表示不限量，永远不达标。

    口径只认「成功提交」（见 today_submitted()），且从设定目标那一刻的基线算起，
    所以「50 单」做完再点一次「50 单」= 再来 50 单。截图/失败/跳过都不计入。
    """
    batch = int(batch or 0)
    if batch <= 0:
        return False
    return max(0, int(used or 0) - int(base or 0)) >= batch


def on_stop(signum, frame) -> None:  # noqa: ARG001
    global STOP
    STOP = True
    log(f"收到退出信号 {signum}，处理完当前客户后停止")


def make_args(a: argparse.Namespace, *, dry_run: bool, full: bool, target_id: str = "",
              skip: int | None = None, limit: int | None = None,
              worker_index: int = 1, shard_total: int = 1,
              shard_index: int = 1, load_only: bool = False,
              snapshot_in: str = "", snapshot_out: str = "") -> SimpleNamespace:
    return SimpleNamespace(
        attach=True,
        starred=True,
        port=a.port,
        dry_run=dry_run,
        limit=int(limit if limit is not None else (a.full_limit if full else a.limit)),
        star_name="",
        star_color=a.star_color,
        from_date=getattr(a, "from_date", ""),
        to_date=getattr(a, "to_date", ""),
        skip=int(skip if skip is not None else (getattr(a, "skip", 0) or 0)),
        star_timeout=int(getattr(a, "star_timeout", 45) or 45),
        round_budget=int(getattr(a, "round_budget", 480) or 480),
        force_order="",
        label="聊天记录",
        recent_minutes=0 if full else a.recent_minutes,
        month_only=not a.any_month,
        target_id=target_id,
        keep_tab=True,
        no_order_panel=False,
        reuse=False,
        wait_login=0,
        profile=getattr(a, "profile", ev.DEFAULT_PROFILE),
        single_page=getattr(a, "single_page", None),
        worker_window=getattr(a, "worker_window", False),
        worker_index=worker_index,
        # 多 worker 时按 openid 稳定哈希互斥分片：两个 worker 用同一个游标窗口，
        # 各自只做自己那一份，避免两次加载的列表顺序/条数不同导致重复或漏客户。
        shard_total=int(shard_total or 1),
        shard_index=int(shard_index or 1),
        # 星标列表只由一个进程真正加载并落盘，其余 worker 读同一份快照，
        # 否则各进程懒加载进度不同会让分片和游标错乱。
        load_only=bool(load_only),
        star_snapshot_in=str(snapshot_in or ""),
        star_snapshot_out=str(snapshot_out or ""),
        no_launch=False,
    )


def merge_worker_reports(reports: list[dict]) -> dict:
    """把两个 worker 的报告合成一份，供日志/游标/取消星标使用。

    分片模式下两个 worker 面对同一个游标窗口，各自只做一半客户：
    - 两个分片都跑完 → 游标推进到窗口末尾（skip + 窗口长度）
    - 有任一分片没跑完 → 游标取两边实际进度的最小值，宁可下轮重叠一点也不漏客户
    """
    valid = [r for r in reports if isinstance(r, dict)]
    if not valid:
        return {}
    base = dict(valid[0])
    for key in ("matched", "screenshotted", "submitted", "idle_unstar"):
        base[key] = sum(int(r.get(key) or 0) for r in valid)
    base["skipped"] = [x for r in valid for x in (r.get("skipped") or [])]
    base["errors"] = [x for r in valid for x in (r.get("errors") or [])]
    base["submitted_ids"] = [x for r in valid for x in (r.get("submitted_ids") or [])]
    base["served_from"] = min([int(r.get("served_from") or 0) for r in valid] or [0])
    base["workers"] = len(valid)
    base["worker_targets"] = [str(r.get("target_id") or "") for r in valid]
    base["worker_starred"] = [int(r.get("starred") or 0) for r in valid]
    base["worker_shards"] = [int(r.get("shard_count") or 0) for r in valid]
    # 分片重叠检测：两个 worker 各自加载的列表条数可能不同（懒加载进度差异），
    # 这里核对它们实际要处理的客户键有没有撞车，撞车就说明分片失效、会重复处理
    keys = [str(k) for r in valid for k in (r.get("shard_keys") or [])]
    base["served_keys"] = len(keys)
    base["duplicate_keys"] = len(keys) - len(set(keys))
    base["target_id"] = base["worker_targets"][0] if base["worker_targets"] else ""
    if len(valid) > 1:
        ends = [int(r.get("window_end") or 0) for r in valid]
        done = [bool(r.get("shard_done")) for r in valid]
        if ends and all(done):
            base["served_to"] = max(ends)
        else:
            # 有分片没跑完：只推进到两边都确认处理完的位置
            base["served_to"] = min([int(r.get("served_to") or 0) for r in valid] or [0])
        base["shards_complete"] = all(done)
        # 两个 worker 的星标基数必须一致（都来自同一份快照）。不一致说明有人
        # 读快照失败、现场重新加载了，窗口边界会错位 —— 宁可本轮不推进游标重跑。
        counts = [int(r.get("starred") or 0) for r in valid]
        if len(set(counts)) > 1 or min(counts) <= 0:
            base["shards_complete"] = False
            base["served_to"] = base["served_from"]
            base["errors"] = list(base.get("errors") or []) + [
                {"stage": "shard",
                 "error": f"worker 星标数不一致 {counts}，本轮不推进游标"}]
    else:
        base["served_to"] = max([int(r.get("served_to") or 0) for r in valid] or [0])
        base["shards_complete"] = True
    return base


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="业绩自动巡检守护进程")
    ap.add_argument("--port", type=int, default=int(os.environ.get("KEFU_CDP_PORT", "9222")),
                    help="客服窗口 CDP 端口：内嵌 exe 用 9223，外部客服小助手用 9222")
    ap.add_argument("--interval", type=int, default=90, help="增量轮询间隔（秒）")
    ap.add_argument("--recent-minutes", type=int, default=15, help="只处理最近 N 分钟有消息的星标客户")
    ap.add_argument("--full-every", type=int, default=1800, help="全量兜底扫描间隔（秒）")
    ap.add_argument("--limit", type=int, default=12, help="增量轮最多处理客户数")
    ap.add_argument("--full-limit", type=int, default=40, help="全量轮最多处理客户数")
    ap.add_argument("--round-budget", type=int, default=480,
                    help="整轮时间预算秒数，超预算立即收工，剩余客户留到下一轮")
    ap.add_argument("--star-timeout", type=int, default=45,
                    help="单客户处理超时秒数，超时跳过并在下轮重试")
    ap.add_argument("--star-color", default=os.environ.get("WORKBENCH_STAR_COLOR", "#FF9900"),
                    help="只看该颜色的星标客户，默认黄星 #FF9900（界面可选）；传 any 表示不限颜色")
    ap.add_argument("--from-date", default="",
                    help="抓取客户起始日期 YYYY-MM-DD，留空=用界面设置/当月")
    ap.add_argument("--to-date", default="",
                    help="抓取客户结束日期 YYYY-MM-DD，留空=用界面设置/至今")
    ap.add_argument("--max-per-day", type=int, default=0,
                    help="每日自动提交上限，0=不限制（默认）")
    ap.add_argument("--any-month", action="store_true", help="不限制月份（默认只处理本月有消息的星标客户）")
    ap.add_argument("--dry-run", action="store_true", help="只截图不提交（调试用）")
    ap.add_argument("--no-unstar", dest="unstar", action="store_false",
                    help="关闭“提交成功后取消星标”（默认开启）")
    ap.add_argument("--unstar-port", type=int, default=9229, help="取消星标用的调试浏览器端口")
    ap.add_argument("--unstar-headless", action="store_true", help="取消星标浏览器用无头模式")
    ap.add_argument("--unstar-no-launch", action="store_true",
                    help="取消星标只复用已登录页面，不新起浏览器（内嵌窗口 9223 用）")
    return ap


def run_loop(args) -> int:
    """守护主循环。命令行和应用内后台线程都走这里（args 是 Namespace 即可）。"""
    lock = acquire_lock()
    if lock is None:
        log("已有守护进程在运行（端口占用），本次退出")
        STATE["running"] = False
        return 1

    # 作为应用内后台线程运行时不能注册信号（只有主线程可以），退出跟随进程生命周期
    try:
        signal.signal(signal.SIGINT, on_stop)
        signal.signal(signal.SIGTERM, on_stop)
    except ValueError:
        pass

    cap_text = str(args.max_per_day) if args.max_per_day > 0 else "不限"
    STATE.update({
        "running": True,
        "started_at": datetime.now().isoformat(timespec="seconds"),
        "stopped_at": "",
        "config": {"port": args.port, "interval": args.interval,
                   "recent_minutes": args.recent_minutes, "full_every": args.full_every,
                   "max_per_day": args.max_per_day, "dry_run": args.dry_run,
                   "any_month": args.any_month, "unstar": args.unstar,
                   "star_color": getattr(args, "star_color", ""),
                   "from_date": getattr(args, "from_date", ""),
                   "to_date": getattr(args, "to_date", "")},
    })
    mode_text = "只跑全量（连续扫描）" if args.full_every <= 0 else "增量 + 全量兜底"
    log(f"守护启动：{mode_text} interval={args.interval}s "
        f"recent={args.recent_minutes}min full_every={args.full_every}s "
        f"limit={args.full_limit if args.full_every <= 0 else args.limit} "
        f"max_per_day={cap_text} dry_run={args.dry_run}")
    log(f"日志文件：{LOG_PATH}")

    last_full = 0.0
    rounds = 0
    runner_target = ""  # 跨轮复用的后台页卡，整个守护生命周期只创建一次
    paused_logged = False
    target_logged = False
    while not STOP:
        # 每轮重读界面设置的抓取范围，改完立刻生效，不用重启应用
        paused = False
        target_batch = 0
        target_base = 0
        auto_dry = False
        try:
            cfg = app_settings.load()
            # 2026-12-10：固定扫当月，忽略界面旧范围设置（旧范围只留下榨干客户导致空转）
            args.from_date = ""
            args.to_date = ""
            args.skip = int(cfg.get("cursor") or 0)
            paused = bool(cfg.get("paused"))
            target_batch = int(cfg.get("target_batch") or 0)
            target_base = int(cfg.get("target_base") or 0)
            # 界面「仅预演」勾选框实时生效：后台巡检每轮重读，不再只看启动时的环境变量
            auto_dry = bool(cfg.get("auto_dry_run"))
        except Exception:
            pass
        if paused:
            # 人工核实/定向重跑时暂停：完全不碰客服页面，让出手动操作通道
            if not paused_logged:
                log("巡检已暂停（人工核实中），不占用客服页面；恢复后自动接着跑")
                paused_logged = True
            for _ in range(4):
                if STOP:
                    break
                time.sleep(0.5)
            continue
        if paused_logged:
            log("巡检已恢复，继续按游标扫描")
            paused_logged = False

        # 本班次目标单量：只认「成功提交」的业绩（claim_registrations 里 mode=submit、
        # status=success 的当日条数），截图/失败/跳过都不计入。
        # 达标条件 = 今日已提交 - 设定时的基线 >= 目标，因此再点一次「50 单」= 再来 50 单。
        used = today_submitted()
        batch = int(target_batch or 0)
        base = int(target_base or 0)
        done = max(0, used - base)
        if batch_reached(used, base, batch):
            if not target_logged:
                log(f"本班次已成功提交 {done} 笔，达成目标 {batch} 单：暂停巡检并让出客服页面"
                    f"（再点一次按钮=再来一批，或点「取消目标」；次日 00:00 也自动解除）")
                target_logged = True
            for _ in range(4):
                if STOP:
                    break
                time.sleep(0.5)
            continue
        if target_logged:
            log(f"目标已更新（本班次目标 {batch or '不限'}，已提交 {done} 笔），恢复巡检")
            target_logged = False

        if not cdp_alive(args.port):
            log(f"CDP {args.port} 不可用（客服小助手未启动或重启中），30 秒后重试")
            for _ in range(30):
                if STOP:
                    break
                time.sleep(1)
            continue

        now = time.time()
        full = (now - last_full) >= args.full_every
        used = today_submitted()
        over = args.max_per_day > 0 and used >= args.max_per_day
        dry = args.dry_run or auto_dry or over
        if auto_dry:
            log("界面已勾选「仅预演」：本轮只截图不提交")
        if over:
            log(f"今日已提交 {used} 笔，达到上限 {args.max_per_day}，本轮只截图不提交")

        rounds += 1
        STATE["rounds"] = rounds
        tag = "全量" if full else "增量"
        cap_num = int(target_batch or 0)
        cap = (f"本班次 {done}/{cap_num}（今日累计 {used}）" if cap_num > 0
               else f"今日 {used}/不限")
        win_label = app_settings.range_label()
        log(f"第 {rounds} 轮（{tag}）开始，{cap}，客户范围 {win_label}")
        started = time.time()
        try:
            with ROUND_LOCK:
                total_limit = int(args.full_limit if full else args.limit)
                if getattr(args, "worker_window", False) and total_limit >= 2:
                    # 两个隐藏窗口并行：同一个游标窗口，按 openid 哈希各做一半。
                    # 星标列表**只由一个进程加载并落盘快照**，两个 worker 读同一份——
                    # 各进程自己翻的结果差别极大（实测 [145,551]、[29,0]），
                    # 会让 window_total 不一致，分片错位、游标乱跳。
                    base_skip = int(getattr(args, "skip", 0) or 0)
                    snapshot = str(ev.db.DATA_DIR / "star_snapshot.json")
                    # 星标有 1100+ 个，靠滚轮翻页加载要 3 分钟——不可能每轮都做。
                    # 快照在有效期内（默认 10 分钟）直接复用，过期才重新翻列表。
                    cache_sec = int(os.environ.get("WORKBENCH_STAR_CACHE_SECONDS", "600"))
                    total_stars = 0
                    try:
                        if (time.time() - os.path.getmtime(snapshot)) < cache_sec:
                            total_stars = len(json.loads(Path(snapshot).read_text(encoding="utf-8")) or [])
                            log(f"星标快照复用（{total_stars} 个，{int(cache_sec / 60)} 分钟内）")
                    except Exception:
                        total_stars = 0
                    if total_stars <= 0:
                        load_report = asyncio.run(asyncio.wait_for(
                            ev.run_starred(make_args(args, dry_run=dry, full=full,
                                                     worker_index=1, skip=base_skip,
                                                     limit=total_limit, load_only=True,
                                                     snapshot_out=snapshot)),
                            timeout=max(180, int(os.environ.get("WORKBENCH_LOAD_TIMEOUT", "420")))))
                        total_stars = int(load_report.get("starred") or 0)
                    else:
                        load_report = {}
                    if total_stars <= 0:
                        report = dict(load_report)
                        errs = list(report.get("errors") or [])
                        errs.append({"stage": "load",
                                     "error": "星标列表加载失败（0 条），本轮不处理客户、不推进游标"})
                        report["errors"] = errs
                        report["workers"] = 1
                        report["served_from"] = base_skip
                        report["served_to"] = base_skip
                        report["shards_complete"] = False
                    else:
                        # 2026-12-10：动态任务分发（监控器）——谁空闲谁领客户，消除哈希分片短板效应
                        n_workers = min(6, max(1, total_stars))
                        dispatcher = ev.TaskDispatcher()
                        args_list = []
                        for i in range(n_workers):
                            a = make_args(args, dry_run=dry, full=full, target_id="",
                                          skip=base_skip, limit=total_limit, worker_index=i + 1,
                                          shard_total=n_workers, shard_index=i + 1, snapshot_in=snapshot)
                            a.dispatcher = dispatcher
                            a.worker_id = i + 1
                            args_list.append(a)

                        async def _run_workers() -> list[dict]:
                            return await asyncio.gather(*(ev.run_starred(a) for a in args_list))

                        reports = asyncio.run(asyncio.wait_for(
                            _run_workers(),
                            timeout=max(300, int(os.environ.get("WORKBENCH_ROUND_TIMEOUT", "900")))))
                        report = merge_worker_reports(list(reports))
                        # 动态分发：用监控器全池状态决定游标（各worker的shard_done在并发下不准）
                        snap = dispatcher.snapshot()
                        all_done = snap["done_count"] >= snap["total"] and snap["total"] > 0
                        report["dynamic"] = True
                        report["dispatcher"] = {"total": snap["total"], "done": snap["done_count"],
                                                "pending": snap["pending"]}
                        # 窗口全冷却：尊重worker已推进的游标，不要覆盖回served_from
                        if any(r.get("all_cooled") for r in reports):
                            report["served_to"] = max(int(r.get("served_to") or 0) for r in reports)
                            report["shards_complete"] = True
                            report["all_cooled"] = True
                        elif all_done and not report.get("budget_exhausted"):
                            report["served_to"] = int(report.get("window_end") or 0)
                            report["shards_complete"] = True
                        else:
                            # 没跑完：游标只推进到实际完成数
                            report["served_to"] = int(report.get("served_from") or 0) + snap["done_count"]
                            report["shards_complete"] = False
                        log(f"  动态分发：全池 {snap['done_count']}/{snap['total']} 完成，"
                            f"claimed={list(snap['claimed'].items())[:8]}")
                else:
                    report = asyncio.run(asyncio.wait_for(
                        ev.run_starred(make_args(args, dry_run=dry, full=full, target_id=runner_target)),
                        timeout=max(300, int(os.environ.get("WORKBENCH_ROUND_TIMEOUT", "900")))))
            runner_target = str(report.get("target_id") or runner_target)
            took = round(time.time() - started, 1)
            log(f"第 {rounds} 轮完成 {took}s：星标 {report.get('starred')} 个"
                f"（{ev.star_color_label(args.star_color)} {report.get('star_color_filtered', '-')}，"
                f"时间窗内 {report.get('customers_in_window', '-')}，售后登录 {report.get('aftersales_ok')}），"
                f"匹配 {report.get('matched')}，截图 {report.get('screenshotted')}，"
                f"提交 {report.get('submitted')}，跳过 {len(report.get('skipped') or [])}，"
                f"错误 {len(report.get('errors') or [])}")
            if int(report.get("workers") or 1) > 1:
                log(f"  双 worker 分片：各处理 {report.get('worker_shards')} 个，"
                    f"各自星标 {report.get('worker_starred')}，"
                    f"重复客户 {report.get('duplicate_keys')} 个，"
                    f"分片完整 {report.get('shards_complete')}，"
                    f"游标 {report.get('served_from')}→{report.get('served_to')}"
                    f"（窗口末 {report.get('window_end')}）")
            if report.get("idle_unstar"):
                log(f"  闲置星标：{report['idle_unstar']} 个超过 "
                    f"{int(ev.IDLE_UNSTAR_HOURS)} 小时无消息且查无单，已入队取消星标")
            # 跳过原因分布：一眼看清这轮为什么没提交
            try:
                buckets = {
                    "无可用续费单": 0, "售后查询失败": 0, "归属无效": 0, "聊天无可见消息": 0,
                    "缺充值订单面板": 0, "会话串台": 0, "会话未找到": 0, "锚点不匹配": 0,
                    "单客户超时": 0, "dry-run": 0, "其他": 0,
                }
                for item in (report.get("skipped") or []):
                    r = str(item.get("reason") or "")
                    if r.startswith("售后查询失败"):
                        buckets["售后查询失败"] += 1
                    elif ("无已支付且未申请的续费单" in r or "聊天未找到匹配候选" in r
                          or "无未申请续费单" in r):
                        buckets["无可用续费单"] += 1
                    elif "与聊天引导时间对不上" in r:
                        buckets["锚点不匹配"] += 1
                    elif "归属" in r and ("无效" in r):
                        buckets["归属无效"] += 1
                    elif "聊天定位失败" in r:
                        buckets["聊天无可见消息"] += 1
                    elif "客户资料面板" in r:
                        buckets["缺充值订单面板"] += 1
                    elif "串台" in r:
                        buckets["会话串台"] += 1
                    elif "未找到" in r:
                        buckets["会话未找到"] += 1
                    elif "超时" in r:
                        buckets["单客户超时"] += 1
                    elif "dry-run" in r:
                        buckets["dry-run"] += 1
                    else:
                        buckets["其他"] += 1
                parts = [f"{k}×{v}" for k, v in buckets.items() if v]
                if parts:
                    log("  跳过原因：" + "，".join(parts))
            except Exception:
                pass
            try:
                (LOG_DIR / "last_round.json").write_text(
                    json.dumps(report, ensure_ascii=False)[:200000], encoding="utf-8")
            except Exception:
                pass
            for err in (report.get("errors") or [])[:5]:
                log(f"  错误：{json.dumps(err, ensure_ascii=False)[:200]}")
            # 游标推进：本轮处理到哪就从哪继续，存盘保证重启不回到开头
            try:
                total = int(report.get("customers_in_window") or 0)
                served_to = int(report.get("served_to") or 0)
                served_from = int(report.get("served_from") or 0)
                processed_n = sum(int(r.get("shard_count") or 0) for r in reports) if reports else 0
                if total:
                    if processed_n == 0 and served_to <= served_from:
                        # 本轮0处理且游标没动=空转（全冷却/全跳过）：强制推进一个窗口，避免永久卡死
                        limit_n = max(1, int(getattr(args, "limit", 20) or 20))
                        served_to = served_from + limit_n
                        log(f"  空转保护：0处理，游标强制 {served_from}→{served_to}")
                    app_settings.save({"cursor": served_to % total})
            except Exception:
                pass
            STATE["rounds"] = rounds
            STATE["last"] = {
                "time": datetime.now().isoformat(timespec="seconds"),
                "full": full, "took": took,
                "starred": report.get("starred"), "matched": report.get("matched"),
                "star_color": report.get("star_color"),
                "star_yellow": report.get("star_color_filtered"),
                "star_window": report.get("customers_in_window"),
                "window_label": (report.get("window") or {}).get("label"),
                "served_from": report.get("served_from"),
                "served_to": report.get("served_to"),
                "budget_exhausted": bool(report.get("budget_exhausted")),
                "screenshotted": report.get("screenshotted"),
                "submitted": report.get("submitted"),
                "skipped": len(report.get("skipped") or []),
                "errors": len(report.get("errors") or []),
                "dry_run": bool(dry),
            }
        except Exception as exc:  # noqa: BLE001
            log(f"第 {rounds} 轮异常：{type(exc).__name__}: {exc}")
            STATE["last"] = {"time": datetime.now().isoformat(timespec="seconds"),
                             "error": f"{type(exc).__name__}: {exc}"}
        if full:
            last_full = time.time()

        # 提交成功后取消星标：每轮收尾清一次欠账（失败只留 pending，下轮续清，不阻断主流程）
        if args.unstar and not dry:
            try:
                us = unstar_cdp.sweep(TENANT, port=args.unstar_port,
                                      headless=args.unstar_headless,
                                      limit=100,  # 2026-12-11：欠账积压到800+，每轮20太慢，提到100
                                      no_launch=bool(getattr(args, "unstar_no_launch", False)),
                                      log=log)
                if us.get("attempted"):
                    log(f"取消星标：尝试 {us['attempted']}，成功 {us['removed']}，"
                        f"失败 {us['failed']}，剩余 pending {(us.get('remaining') or {}).get('pending', 0)}")
                for err in (us.get("errors") or [])[:3]:
                    log(f"  取消失败：{err.get('order_no') or err.get('pending_id')} {err.get('error')}")
            except Exception as exc:  # noqa: BLE001
                log(f"取消星标异常：{type(exc).__name__}: {exc}")

        for _ in range(max(1, args.interval)):
            if STOP:
                break
            time.sleep(1)

    log("守护已停止")
    STATE["running"] = False
    STATE["stopped_at"] = datetime.now().isoformat(timespec="seconds")
    # 单页模式（内嵌窗口）下 target_id 就是窗口本身，关闭它会关掉用户的客服窗口
    if runner_target and args.port != 9223:
        try:
            asyncio.run(ev.cdp.close_target(args.port, runner_target))
            log("已关闭复用的后台页卡")
        except Exception as exc:  # noqa: BLE001
            log(f"关闭后台页卡失败（可忽略）：{type(exc).__name__}: {exc}")
    try:
        lock.close()
    except OSError:
        pass
    return 0


def main() -> int:
    return run_loop(build_parser().parse_args())


if __name__ == "__main__":
    raise SystemExit(main())
