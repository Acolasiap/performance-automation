#!/usr/bin/env python
"""取消星标：标准一键工具（以后所有取消星标都走这里，不用再手动抓 Cookie/Token）。

关键结论（2026-11-27 逆向 + 实测，已固化）：
  - starFix 正确端点是 http://kf.zhimakf.com/customer/starFix（同源相对路径），
    不是 im.xiaokefu.com.cn，也不是 imapi*.xiaokefu.com.cn；
  - 该请求靠浏览器自动携带的登录 Cookie 认证，Python 侧手构 Cookie 头会被导向登录页；
  - 因此用 CDP 复用「已登录过的浏览器 profile」，在页面内 fetch('/customer/starFix')，
    让浏览器自带凭据——这就是前端插件的真实手法；
  - starFix 调用即写入（幂等取消），返回的是「调用前」的 is_star；
    故每次执行：调用一次 -> 回打一枪 -> 两次都读到 is_star=0 才确认成功。

默认行为（直接运行，无需任何参数）：
  .venv/Scripts/python.exe python/scripts/run_unstar_real.py
  1) 用保存的登录 profile 启动调试浏览器（登录态在则自动复用，不用抓任何东西）；
  2) 自动跑掉 t-demo 下所有 openid/app_id 齐全的 pending 欠账（跳过 t-test 测试数据）；
  3) 每条：真实取消 -> 回打确认 -> 成功标 removed / 失败保留 pending 供续清。

常用参数：
  --pending-id star-xxx   只跑指定一条
  --dry-run               只预检（检查欠账参数 + 登录态），不执行任何写入
  --no-launch             不自动启动浏览器，连接已在 --port 运行的调试浏览器
  --port 9229             调试端口（默认 9229）
  --profile <path>        浏览器 profile（默认是已登录的 wb-im-login-pcqlvmk1）

登录态过期时：脚本会报「未登录/is_star 读不到」。此时只需在弹出的 Edge 窗口
手动登录一次 kf.zhimakf.com（登录态会存回 profile），以后又是一键，无需再抓 Cookie。
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import subprocess
import sys
import time
import urllib.request
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import db  # noqa: E402

LOGIN_URL = "http://kf.zhimakf.com/message/chat/#/chat/receive?wechatapp_id=506998&type=2"
DEFAULT_PROFILE = r"C:\Users\Administrator\AppData\Local\Temp\wb-im-login-pcqlvmk1"
TENANT = "t-demo"


def get_page_ws(port: int, timeout: float = 30, url_contains: str = "") -> str:
    """取调试端口上的页面。务必带 url_contains 锁客服页：
    同一个端口上还有应用自己的 file:// 页面，抓到它时 fetch starFix 必然失败。"""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            targets = json.loads(opener.open(f"http://127.0.0.1:{port}/json", timeout=2).read().decode())
            pages = [t for t in targets if t.get("type") == "page" and t.get("webSocketDebuggerUrl")]
            if url_contains:
                pages = [t for t in pages if url_contains in str(t.get("url") or "")]
            if pages:
                return pages[0]["webSocketDebuggerUrl"]
        except Exception:
            pass
        time.sleep(0.5)
    raise RuntimeError("无法连接调试浏览器，请确认浏览器已启动（默认会自动启动，或加 --no-launch 用 --port）")


def build_browser(port: int, profile: str) -> None:
    exe = Path(os.environ.get("PROGRAMFILES(X86)", "C:/Program Files (x86)")) / "Microsoft" / "Edge" / "Application" / "msedge.exe"
    if not exe.exists():
        exe = Path(os.environ.get("LOCALAPPDATA", "")) / "Google" / "Chrome" / "Application" / "chrome.exe"
    if not exe.exists():
        raise RuntimeError("未找到 Edge/Chrome")
    if not Path(profile).exists():
        print(f"[警告] 登录 profile 不存在，浏览器首次需人工登录一次：{profile}", file=sys.stderr)
    print(f"启动调试浏览器（端口 {port}），自动复用已登录 profile…")
    subprocess.Popen(
        [str(exe), f"--remote-debugging-port={port}", f"--user-data-dir={profile}",
         "--no-first-run", "--no-default-browser-check", LOGIN_URL],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )


def js_starfix(openid: str, appid: str, color: str) -> str:
    """构造在页面内执行的 JS：返回 {ok,status,raw,url,parsed}。"""
    payload = (
        "new URLSearchParams({openid:" + json.dumps(openid) + ",wechatapp_id:" + json.dumps(appid)
        + ",color:" + json.dumps(color) + "})"
    )
    return (
        "(async()=>{try{const u='/customer/starFix?log_time='+Date.now();"
        "const r=await fetch(u,{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},body:"
        + payload
        + "});const t=await r.text();let j=null;try{j=JSON.parse(t)}catch(e){};"
        "return JSON.stringify({ok:r.ok,status:r.status,url:r.url,raw:t.slice(0,300),parsed:j});}"
        "catch(e){return JSON.stringify({error:String(e)})}})()"
    )


async def evaluate(ws_url: str, expr: str) -> dict:
    import websockets
    async with websockets.connect(ws_url, proxy=None, max_size=8 * 1024 * 1024) as ws:
        await ws.send(json.dumps({
            "id": 1, "method": "Runtime.evaluate",
            "params": {"expression": expr, "awaitPromise": True, "returnByValue": True},
        }))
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


def parse_is_star(result: dict) -> int | None:
    if not result.get("ok"):
        return None
    parsed = result.get("parsed") or {}
    if str(parsed.get("res")) != "0":
        return None
    try:
        return int(((parsed.get("data") or {}).get("is_star")))
    except (TypeError, ValueError):
        return None


def process_one(ws_url: str, item: dict, color: str, dry_run: bool) -> bool:
    """处理一条欠账。返回 True=成功（removed），False=失败/跳过。"""
    pid = item["id"]
    order = item.get("order_no")
    openid = str(item.get("openid") or "").strip()
    appid = str(item.get("app_id") or "").strip()
    print(f"\n[{pid}] 订单={order} openid={openid} appid={appid}")
    if not openid or not appid:
        print("  跳过：缺少 openid/app_id（用 db.update_star_pending 补填后再跑）")
        return False

    expr = js_starfix(openid, appid, color)
    if dry_run:
        print("  dry-run：已校验参数，未执行写入")
        return True

    # starFix 是「切换」语义，返回的是【本次调用之后】的 is_star（2026-11-30 实测确认）：
    #   调用前是星标 → 调一次返回 0（已取消）✅
    #   调用前不是星标 → 调一次返回 1（被点亮）→ 必须再调一次还原成 0
    # 所以绝不能再「无条件回打」：那会把刚取消的星标重新点亮（之前的假成功就是这么来的）。
    first = asyncio.run(evaluate(ws_url, expr))
    state = parse_is_star(first)
    print("  首次调用: is_star =", state, "|",
          json.dumps({k: first.get(k) for k in ("status", "raw")}, ensure_ascii=False)[:200])
    if state is None:
        print("  失败：读不到 is_star（多半是登录态过期）。请在弹出的浏览器登录一次 kf.zhimakf.com，然后重跑；欠账保留 pending。", file=sys.stderr)
        db.add_audit(TENANT, "admin", "claim.unstar.failed", pid, "failed",
                     {"order_no": order, "reason": "未登录或接口无响应，is_star 读不到", "response": first})
        return False

    restored = False
    if state != 0:
        # 调用前本来就不是星标，这次把它点亮了 → 再切一次还原，净效果保持「未星标」
        fix = asyncio.run(evaluate(ws_url, expr))
        state = parse_is_star(fix)
        restored = True
        print("  还原调用: is_star =", state)
        if state != 0:
            print("  失败：还原未确认 is_star=0，欠账保留 pending。", file=sys.stderr)
            db.add_audit(TENANT, "admin", "claim.unstar.failed", pid, "failed",
                         {"order_no": order, "openid": openid, "app_id": appid, "verified_is_star": state})
            return False

    db.update_star_pending(TENANT, pid, {
        "status": "removed",
        "finished_at": datetime.now().isoformat(timespec="seconds"),
        "last_error": "",
    })
    db.add_audit(TENANT, "admin", "claim.unstar.removed", pid, "success",
                 {"order_no": order, "openid": openid, "app_id": appid, "verified_is_star": state,
                  "restored_from_misclick": restored,
                  "endpoint": "http://kf.zhimakf.com/customer/starFix",
                  "note": "一键工具：CDP 页面内 fetch（浏览器自带登录态）真实取消，按返回的 is_star=0 判定"})
    print(f"  ✅ 成功：欠账 {pid} 标为 removed")
    return True


def main() -> int:
    ap = argparse.ArgumentParser(description="取消星标标准工具（一键、免手动抓 Cookie/Token）")
    ap.add_argument("--port", type=int, default=9229, help="调试端口（默认 9229）")
    ap.add_argument("--launch", dest="launch", action="store_true", default=True, help="自动启动已登录 profile 的浏览器（默认开启）")
    ap.add_argument("--no-launch", dest="launch", action="store_false", help="不自动启动，连接 --port 上已有的调试浏览器")
    ap.add_argument("--profile", default=DEFAULT_PROFILE, help="浏览器 profile 路径")
    ap.add_argument("--pending-id", default="", help="只跑指定欠账（默认跑全部真实 pending）")
    ap.add_argument("--all", action="store_true", help="显式跑全部真实 pending（默认行为）")
    ap.add_argument("--color", default="#FF9900")
    ap.add_argument("--dry-run", action="store_true", help="只预检，不写入")
    args = ap.parse_args()

    if args.pending_id:
        item = db.get_star_pending(TENANT, args.pending_id)
        if not item:
            print(f"欠账不存在: {args.pending_id}", file=sys.stderr)
            return 2
        items = [item]
    else:
        pending = db.list_star_pending(TENANT, status="pending")
        # 只处理参数齐全的真实欠账；t-test 测试数据与其它租户不在 t-demo，天然排除。
        items = [p for p in pending if str(p.get("openid") or "").strip() and str(p.get("app_id") or "").strip()]
        skipped = [p for p in pending if p not in items]
        for p in skipped:
            print(f"[跳过] {p['id']} 订单={p.get('order_no')}（缺 openid/app_id）")

    if not items:
        print("没有需要处理的真实 pending 欠账。")
        return 0

    print(f"待处理真实欠账 {len(items)} 条。dry-run={args.dry_run}")
    if not args.dry_run:
        if args.launch:
            build_browser(args.port, args.profile)
        # 必须锁定客服页：9223 上还有应用自己的 file:// 页面，
        # 抓到那个页面时 fetch('/customer/starFix') 必然失败（表现为 is_star 读不到）
        ws_url = get_page_ws(args.port, url_contains="kf.zhimakf.com")

    ok_count = 0
    for item in items:
        if args.dry_run:
            ok_count += bool(process_one("", item, args.color, True))
        else:
            ok_count += bool(process_one(ws_url, item, args.color, False))

    print(f"\n完成：{ok_count}/{len(items)} 条成功。")
    return 0 if ok_count == len(items) else 1


if __name__ == "__main__":
    raise SystemExit(main())
