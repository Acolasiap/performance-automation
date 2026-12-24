"""取消星标（CDP 版）：在「已登录 kf.zhimakf.com」的浏览器页面内 fetch /customer/starFix。

为什么不能在 Python 里直连：
  starFix 靠浏览器自带登录态认证，Python 手构 Cookie/Token 会被导到登录页（实测返回 HTML），
  只跟同源页面内的 fetch 才有效。所以统一复用已登录的浏览器 profile（默认 9229 调试端口）。

用法（自动流程内部调用）：
    from app.claim.unstar_cdp import sweep
    sweep("t-demo")            # 跑掉全部有身份的 pending 欠账

流程与一键工具一致：调用一次 -> 回打一枪 -> 两次都读到 is_star=0 才标 removed。
失败只写 last_error 并保留 pending，下轮继续清，不影响提交主流程。
"""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import time
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from .. import db

DEFAULT_PORT = 9229
DEFAULT_PROFILE = r"C:\Users\Administrator\AppData\Local\Temp\wb-im-login-pcqlvmk1"
LOGIN_URL = "http://kf.zhimakf.com/message/chat/#/chat/receive?wechatapp_id=506998&type=2"
STAR_COLOR = "#FF9900"


def _log(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


def _find_browser() -> Path:
    candidates = [
        Path(os.environ.get("PROGRAMFILES(X86)", "C:/Program Files (x86)")) / "Microsoft/Edge/Application/msedge.exe",
        Path(os.environ.get("PROGRAMFILES", "C:/Program Files")) / "Microsoft/Edge/Application/msedge.exe",
        Path(os.environ.get("LOCALAPPDATA", "")) / "Google/Chrome/Application/chrome.exe",
    ]
    for p in candidates:
        if p.exists():
            return p
    raise RuntimeError("未找到 Edge/Chrome，无法执行取消星标")


# 2026-12-06：客服系统双域名（kf.zhimakf.com / im.xiaokefu.com.cn 同系统），
# 两个域名下 /customer/starFix 都可用。必须选已登录的客服页，绝不能退回 file:// 或本地页。
KEFU_DOMAINS = ("kf.zhimakf.com", "im.xiaokefu.com.cn")


def _page_ws(port: int, timeout: float = 30) -> str:
    """取已登录客服页（kf.zhimakf.com / im.xiaokefu.com.cn 双域名）的调试 ws。

    绝不能退回 file:// renderer 页：那里 fetch 相对路径 /customer/starFix 会打到 file 协议，
    导致 is_star 读不到、取消星标全部失败（2026-12-06 实测根因）。
    """
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    deadline = time.time() + timeout
    fallback = ""
    while time.time() < deadline:
        try:
            targets = json.loads(opener.open(f"http://127.0.0.1:{port}/json", timeout=2).read().decode())
        except Exception:
            targets = []
        for t in targets:
            if t.get("type") != "page" or not t.get("webSocketDebuggerUrl"):
                continue
            url = str(t.get("url", ""))
            if any(d in url for d in KEFU_DOMAINS):
                return t["webSocketDebuggerUrl"]
            # 只在是 http(s) 页面时才做兜底，排除 file:// 本地页
            if url.startswith("http") and not fallback:
                fallback = t["webSocketDebuggerUrl"]
        if fallback:
            return fallback
        time.sleep(0.5)
    raise RuntimeError(f"连不上已登录客服页（端口 {port}，域名 {KEFU_DOMAINS}）")


def ensure_browser(port: int = DEFAULT_PORT, profile: str = DEFAULT_PROFILE,
                   headless: bool = False, timeout: float = 45) -> str:
    """确保 9229 有存活页面；没有就启动一个（默认最小化，避免弹窗干扰）。"""
    try:
        return _page_ws(port, timeout=2)
    except Exception:
        pass
    exe = _find_browser()
    args = [str(exe), f"--remote-debugging-port={port}", f"--user-data-dir={profile}",
            "--no-first-run", "--no-default-browser-check"]
    if headless:
        args.append("--headless=new")
    args.append(LOGIN_URL)
    _log(f"[unstar] 启动取消星标浏览器 port={port} headless={headless} profile={profile}")
    subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return _page_ws(port, timeout=timeout)


def _js_starfix(openid: str, appid: str, color: str) -> str:
    payload = ("new URLSearchParams({openid:" + json.dumps(openid) + ",wechatapp_id:" + json.dumps(appid)
               + ",color:" + json.dumps(color) + "})")
    return (
        "(async()=>{try{const u='/customer/starFix?log_time='+Date.now();"
        "const r=await fetch(u,{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},body:"
        + payload + "});const t=await r.text();let j=null;try{j=JSON.parse(t)}catch(e){};"
        "return JSON.stringify({ok:r.ok,status:r.status,url:r.url,raw:t.slice(0,300),parsed:j});}"
        "catch(e){return JSON.stringify({error:String(e)})}})()"
    )


async def _eval(ws_url: str, expr: str) -> dict:
    import websockets
    async with websockets.connect(ws_url, proxy=None, max_size=8 * 1024 * 1024) as ws:
        await ws.send(json.dumps({"id": 1, "method": "Runtime.evaluate",
                                  "params": {"expression": expr, "awaitPromise": True, "returnByValue": True}}))
        deadline = time.time() + 30
        while time.time() < deadline:
            msg = json.loads(await asyncio.wait_for(ws.recv(), timeout=30))
            if msg.get("id") == 1:
                if "exceptionDetails" in (msg.get("result") or {}):
                    return {"error": str(msg["result"]["exceptionDetails"])[:300]}
                value = ((msg.get("result") or {}).get("result") or {}).get("value")
                try:
                    return json.loads(value) if isinstance(value, str) else (value or {})
                except json.JSONDecodeError:
                    return {"raw": str(value)[:300]}
        return {"error": "CDP evaluate 超时"}


def _is_star(result: dict) -> int | None:
    if not result.get("ok"):
        return None
    parsed = result.get("parsed") or {}
    if str(parsed.get("res")) != "0":
        return None
    try:
        return int(((parsed.get("data") or {}).get("is_star")))
    except (TypeError, ValueError):
        return None


def _one(ws_url: str, item: dict, color: str) -> tuple[bool, str]:
    """处理一条欠账，返回 (成功?, 说明)。

    starFix 是「切换」语义，返回的是调用后的 is_star（实测：星标态调用后返回 0，
    再调一次又变回 1）。所以按插件同款算法：调一次，若返回 1（说明本来没星、被点亮了）
    就再调一次，最终必须读到 0。不要盲目调两次，第二次会把已取消的星标重新加上。
    """
    pid, order = item["id"], item.get("order_no")
    openid = str(item.get("openid") or "").strip()
    appid = str(item.get("app_id") or "").strip()
    if not openid or not appid:
        return False, "缺少 openid/app_id"
    expr = _js_starfix(openid, appid, color)
    first = _is_star(asyncio.run(_eval(ws_url, expr)))
    if first is None:
        db.add_audit("t-demo", "auto", "claim.unstar.failed", pid, "failed",
                     {"order_no": order, "reason": "无法读取 is_star（登录态失效或接口异常）"})
        return False, "无法读取 is_star（多半是登录态失效）"
    final = first
    if final == 1:  # 本来没有星，这次调用反而点亮了，补一次切回 0
        final = _is_star(asyncio.run(_eval(ws_url, expr)))
    if final != 0:
        db.add_audit("t-demo", "auto", "claim.unstar.failed", pid, "failed",
                     {"order_no": order, "openid": openid, "app_id": appid,
                      "first_is_star": first, "verified_is_star": final})
        return False, f"回打确认失败 is_star={final}（首次={first}）"
    # 欠账表只留未取消的客户；成功即从表中移除，明细保留在 audit_log
    db.delete_star_pending("t-demo", pid)
    db.add_audit("t-demo", "auto", "claim.unstar.removed", pid, "success",
                 {"order_no": order, "openid": openid, "app_id": appid,
                  "first_is_star": first, "verified_is_star": final,
                  "source": "auto_runner", "endpoint": "http://kf.zhimakf.com/customer/starFix"})
    return True, f"已取消（首次={first} 复核={final}）"


def sweep(tenant_id: str = "t-demo", port: int = DEFAULT_PORT, profile: str = DEFAULT_PROFILE,
          dry_run: bool = False, limit: int = 20, headless: bool = False,
          no_launch: bool = False, log: Callable[[str], None] = _log) -> dict[str, Any]:
    """清掉本轮之前/刚入队的取消星标欠账；失败不清、留下轮重试。

    no_launch=True：只复用已存在的登录页（打包版直接借用内嵌客服窗口 9223），
    不会新起 Edge。内嵌窗口本身就在 kf.zhimakf.com 且已登录，够用了。
    """
    pending = db.list_star_pending(tenant_id, "pending", 200)
    items = [p for p in pending if str(p.get("openid") or "").strip() and str(p.get("app_id") or "").strip()]
    nopair = len(pending) - len(items)
    out: dict[str, Any] = {"ok": True, "pending": len(pending), "attempted": 0,
                           "removed": 0, "failed": 0, "no_identity": nopair,
                           "errors": [], "remaining": db.star_pending_counts(tenant_id)}
    if not items:
        log(f"[unstar] 无待取消欠账（缺身份 {nopair} 条）")
        return out
    if dry_run:
        out["attempted"] = len(items)
        log(f"[unstar] dry-run：{len(items)} 条待取消，未写入")
        return out
    try:
        if no_launch:
            ws_url = _page_ws(port, timeout=6)
        else:
            ws_url = ensure_browser(port, profile, headless=headless)
    except Exception as exc:
        out["ok"] = False
        out["errors"].append(f"浏览器不可用：{type(exc).__name__}: {exc}")
        log(f"[unstar] 浏览器不可用，跳过本轮：{exc}")
        return out

    # 登录态检查：落到 kefuLogin 就是掉登录了，直接放弃本轮，别把 N 条都记成失败
    try:
        info = asyncio.run(_eval(ws_url, "JSON.stringify({href:location.href,title:document.title})"))
    except Exception:
        info = {}
    href = str((info or {}).get("href") or "")
    if "kefuLogin" in href or "login" in href.lower():
        out["ok"] = False
        out["login_required"] = True
        out["errors"].append(f"登录态失效，请在 port {port} 的浏览器登录 kf.zhimakf.com（{href[:80]}）")
        log(f"[unstar] 登录态失效，跳过本轮；请在 port {port} 的 Edge 窗口登录一次 kf.zhimakf.com")
        return out
    for item in items[:limit]:
        out["attempted"] += 1
        try:
            # 用该单入队时记录的星标颜色；老数据没有颜色则回落默认黄星
            ok, msg = _one(ws_url, item, str(item.get("star_color") or STAR_COLOR))
        except Exception as exc:
            ok, msg = False, f"{type(exc).__name__}: {exc}"
        log(f"[unstar] {item.get('order_no') or item['id']} -> {'OK' if ok else 'FAIL'} {msg}")
        if ok:
            out["removed"] += 1
        else:
            out["failed"] += 1
            out["errors"].append({"pending_id": item["id"], "order_no": item.get("order_no"), "error": msg})
    out["remaining"] = db.star_pending_counts(tenant_id)
    return out


if __name__ == "__main__":  # 手工执行：python -m app.claim.unstar_cdp [--dry-run]
    import argparse

    ap = argparse.ArgumentParser(description="取消星标（CDP 页内 fetch）")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    ap.add_argument("--headless", action="store_true")
    a = ap.parse_args()
    print(json.dumps(sweep(dry_run=a.dry_run, port=a.port, headless=a.headless), ensure_ascii=False, indent=1))
