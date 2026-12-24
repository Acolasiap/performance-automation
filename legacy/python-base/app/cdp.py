"""最小 CDP 工具：连接已登录调试浏览器，执行 JS / 截图 / 打开页面。

复用 run_unstar_real.py 的 profile 约定，不抓 Cookie/Token。
"""
from __future__ import annotations

import asyncio
import base64
import json
import os
import time
import urllib.request
from typing import Any


def get_page_ws(port: int, timeout: float = 30, url_contains: str = "") -> str:
    """取页面 WebSocket。url_contains 可指定目标页（如已登录的客服聊天页）。"""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            targets = json.loads(opener.open(f"http://127.0.0.1:{port}/json", timeout=2).read().decode())
            pages = [t for t in targets if t.get("type") == "page" and t.get("webSocketDebuggerUrl")]
            if url_contains:
                matched = next((t for t in pages if url_contains in t.get("url", "")), None)
                if matched:
                    return matched["webSocketDebuggerUrl"]
            elif pages:
                return pages[0]["webSocketDebuggerUrl"]
        except Exception:
            pass
        time.sleep(0.5)
    raise RuntimeError(f"无法连接调试浏览器（目标={url_contains or '任意页面'}）")


def find_page_url(port: int, contains: str, timeout: float = 10) -> str:
    """查找已打开页面中 URL 含指定串的真实地址。"""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            targets = json.loads(opener.open(f"http://127.0.0.1:{port}/json", timeout=2).read().decode())
            for t in targets:
                if contains in t.get("url", "") and t.get("type") == "page":
                    return str(t["url"])
        except Exception:
            pass
        time.sleep(0.3)
    return ""


def find_target_ws(port: int, target_id: str) -> str:
    """按 targetId 找已存在页面的 WebSocket，用于跨轮复用同一个后台页卡。"""
    if not target_id:
        return ""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        targets = json.loads(opener.open(f"http://127.0.0.1:{port}/json", timeout=3).read().decode())
        for t in targets:
            if str(t.get("id") or "") == target_id and t.get("webSocketDebuggerUrl"):
                return str(t["webSocketDebuggerUrl"])
    except Exception:
        pass
    return ""


def find_page_target(port: int, contains: str = "", timeout: float = 10) -> tuple[str, str, str] | None:
    """找已存在的页面，返回 (target_id, url, ws)。

    内嵌客服窗口只有一个 BrowserWindow，必须复用它的页面：
    Electron 的 Target.createTarget 会另开窗口，且落在默认 session（未登录）。
    """
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    deadline = time.time() + max(1.0, timeout)
    while time.time() < deadline:
        try:
            targets = json.loads(opener.open(f"http://127.0.0.1:{port}/json", timeout=3).read().decode())
        except Exception:
            targets = []
        for t in targets:
            if t.get("type") != "page" or not t.get("webSocketDebuggerUrl"):
                continue
            url = str(t.get("url") or "")
            if contains and contains not in url:
                continue
            return str(t.get("id") or ""), url, str(t["webSocketDebuggerUrl"])
        time.sleep(0.5)
    return None


def get_browser_ws(port: int, timeout: float = 10) -> str:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            data = json.loads(opener.open(f"http://127.0.0.1:{port}/json/version", timeout=2).read().decode())
            ws = data.get("webSocketDebuggerUrl")
            if ws:
                return ws
        except Exception:
            pass
        time.sleep(0.3)
    raise RuntimeError("无法连接调试浏览器（browser 端点）")



def _data_dir() -> str:
    base = os.environ.get("WORKBENCH_DATA_DIR") or ""
    if not base:
        appdata = os.environ.get("APPDATA") or os.path.expanduser("~")
        base = os.path.join(appdata, "own-workbench", "data")
    return base


def _saved_worker_targets() -> list[str]:
    """run_starred 会把用过的 worker targetId 记进 worker_targets.json。

    worker 一旦导航到聊天页，URL 就不再带 wb-worker 标记，只能靠 id 找回。
    """
    try:
        with open(os.path.join(_data_dir(), "worker_targets.json"), encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return []
    if not isinstance(data, dict):
        return []
    return [str(v) for v in data.values() if v]


def _targets(port: int) -> list[dict]:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        return json.loads(opener.open(f"http://127.0.0.1:{port}/json", timeout=2).read().decode())
    except Exception:
        return []


def _ws_of(port: int, target_id: str) -> str:
    for t in _targets(port):
        if str(t.get("id") or "") == target_id and t.get("webSocketDebuggerUrl"):
            return str(t["webSocketDebuggerUrl"])
    return ""

async def create_background_tab(port: int, url: str, timeout: float = 15,
                                allow_existing: bool = False) -> tuple[str, str]:
    """复用同会话新建页卡：先试浏览器 Target.createTarget，失败则用页面 window.open。"""
    import websockets
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    before = set()
    try:
        for t in json.loads(opener.open(f"http://127.0.0.1:{port}/json", timeout=2).read().decode()):
            before.add(t.get("id"))
    except Exception:
        pass

    # 2026-12-12 提速：Electron不支持Target.createTarget(-32000 Not supported)，
    # 原路径白等15s轮询+window.open失败+兜底就绪检查错误选择器，实测每次18-57s。
    # 快速路径：直接复用空白worker页卡Page.navigate，实测0.1s。
    if True:
        fast_target = None
        # 1) 已有history/search页卡（导航后URL无worker标记，但可复用）
        _opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        all_pages = [t for t in json.loads(_opener.open(f"http://127.0.0.1:{port}/json", timeout=2).read().decode())
                     if t.get("type") == "page"]
        # 2) 优先空白worker页卡
        for t in all_pages:
            u = str(t.get("url") or "")
            if u.startswith("about:blank") and t.get("webSocketDebuggerUrl"):
                fast_target = t
                break
        # 3) 没有空白页则复用history页（轮转）
        if not fast_target:
            hist = [t for t in all_pages if "chat/history" in str(t.get("url") or "") and t.get("webSocketDebuggerUrl")]
            if hist:
                idx = getattr(create_background_tab, "_reuse_idx", 0)
                create_background_tab._reuse_idx = idx + 1
                fast_target = hist[idx % len(hist)]
        if fast_target:
            try:
                ws_url = fast_target["webSocketDebuggerUrl"]
                async with websockets.connect(ws_url, proxy=None, max_size=8 * 1024 * 1024) as ws:
                    await ws.send(json.dumps({"id": 1, "method": "Page.navigate", "params": {"url": url}}))
                    await asyncio.wait_for(ws.recv(), timeout=8)
                    seq = 2
                    deadline_ready = time.time() + 12
                    while time.time() < deadline_ready:
                        await ws.send(json.dumps({"id": seq, "method": "Runtime.evaluate",
                            "params": {"expression": "!!document.querySelector('#app')", "returnByValue": True}}))
                        try:
                            msg = json.loads(await asyncio.wait_for(ws.recv(), timeout=5))
                            if ((msg.get("result") or {}).get("result") or {}).get("value") is True:
                                break
                        except Exception:
                            pass
                        seq += 1
                        await asyncio.sleep(0.2)
                return ws_url, fast_target["id"]
            except Exception:
                pass  # 快速路径失败，回落原路径

    opened = False
    try:
        browser_ws = get_browser_ws(port)
        async with websockets.connect(browser_ws, proxy=None, max_size=8 * 1024 * 1024) as ws:
            await ws.send(json.dumps({"id": 1, "method": "Target.createTarget",
                                      "params": {"url": url, "background": True}}))
            msg = json.loads(await asyncio.wait_for(ws.recv(), timeout=10))
            opened = bool((msg.get("result") or {}).get("targetId"))
    except Exception:
        opened = False

    if not opened:
        # Electron 不支持 Target.createTarget：从已登录聊天页 window.open（同会话同 Cookie）
        chat_ws = await ensure_chat_page(port, url)
        async with websockets.connect(chat_ws, proxy=None, max_size=8 * 1024 * 1024) as ws:
            expr = "window.open(" + json.dumps(url) + ", '_blank'); 'opened'"
            await ws.send(json.dumps({"id": 1, "method": "Runtime.evaluate",
                                      "params": {"expression": expr, "awaitPromise": True, "returnByValue": True}}))
            try:
                await asyncio.wait_for(ws.recv(), timeout=10)
            except Exception:
                pass

    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            targets = json.loads(opener.open(f"http://127.0.0.1:{port}/json", timeout=2).read().decode())
            for t in targets:
                tid = str(t.get("id") or "")
                if tid not in before and url.split("://")[-1][:20] in t.get("url", "") and t.get("webSocketDebuggerUrl"):
                    return t["webSocketDebuggerUrl"], tid
        except Exception:
            pass
        await asyncio.sleep(0.4)

    # 兜底：Electron 里 Target.createTarget 会另开未登录窗口、window.open 又被客服窗口拦掉，
    # 只能复用应用启动时预留的隐藏工作窗口。注意 worker 导航到聊天页后 URL 不再带 wb-worker
    # 标记，所以先按 worker_targets.json 里的 targetId 找，再按 URL 标记、最后按空白页找。
    candidates: list[str] = []
    seen: set[str] = set()

    def add_candidate(tid: str) -> None:
        if tid and tid not in seen:
            seen.add(tid)
            candidates.append(tid)

    for tid in _saved_worker_targets():
        if _ws_of(port, tid):
            add_candidate(tid)
    for index in (1, 2, 3):
        found = find_page_target(port, f"wb-worker-{index}", timeout=1.0)
        if found:
            add_candidate(found[0])
    for t in _targets(port):
        if t.get("type") == "page" and str(t.get("url") or "").startswith("about:blank"):
            add_candidate(str(t.get("id") or ""))

    attempt_log: list[str] = []
    for target_id in candidates:
        ws_url = _ws_of(port, target_id)
        if not ws_url:
            continue
        try:
            async with websockets.connect(ws_url, proxy=None, max_size=8 * 1024 * 1024) as ws:
                await ws.send(json.dumps({"id": 1, "method": "Page.navigate", "params": {"url": url}}))
                await asyncio.wait_for(ws.recv(), timeout=10)
                # 导航后必须等聊天页真正就绪（会话列表渲染完），否则紧接着的搜索会报「页面未就绪」
                ready_js = ("(()=>{const st=document.querySelector('#app')?.__vue__?.$store?.state?.receive;"
                            "return !!document.querySelector('.list-filter-tab') && ((st?.list||[]).length>0)})()")
                deadline_ready = time.time() + 40
                seq = 2
                while time.time() < deadline_ready:
                    await ws.send(json.dumps({"id": seq, "method": "Runtime.evaluate",
                                              "params": {"expression": ready_js, "returnByValue": True}}))
                    try:
                        msg = json.loads(await asyncio.wait_for(ws.recv(), timeout=6))
                    except Exception:
                        msg = {}
                    if ((msg.get("result") or {}).get("result") or {}).get("value") is True:
                        break
                    seq += 1
                    await asyncio.sleep(1)
            return ws_url, target_id
        except Exception as exc:  # noqa: BLE001
            attempt_log.append(f"{target_id[:12]}:{type(exc).__name__}")
            continue

    # 最后一条路：借用已经打开的聊天页（外部 Edge 模式常见）。
    # 只借用不关闭，跑完把页面刷新回列表，避免影响用户。
    if allow_existing:
        for t in _targets(port):
            if t.get("type") != "page" or not t.get("webSocketDebuggerUrl"):
                continue
            turl = str(t.get("url") or "")
            if "chat/receive" in turl or "wb-worker" in turl:
                target_id = str(t.get("id") or "")
                if target_id:
                    BORROWED_TARGETS.add(target_id)
                    return str(t["webSocketDebuggerUrl"]), target_id

    detail = ("；已尝试复用隐藏窗口：" + ", ".join(attempt_log)) if attempt_log else "；没有可复用的隐藏工作窗口"
    raise RuntimeError("后台页卡 WebSocket 未就绪（Target.createTarget 与 window.open 均失败"
                       + detail + "）。请重启应用让隐藏工作窗口重建后再试")


DEFAULT_CHAT_URL = "https://im.xiaokefu.com.cn/message/chat/#/chat/receive?wechatapp_id=506998&type=2"


async def ensure_chat_page(port: int, chat_url: str = DEFAULT_CHAT_URL, timeout: float = 15) -> str:
    """确保存在已登录聊天页：被关掉时从客服小助手外壳页 window.open 同会话重开。"""
    try:
        return get_page_ws(port, timeout=3, url_contains="chat/receive")
    except Exception:
        pass
    import websockets
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    targets = json.loads(opener.open(f"http://127.0.0.1:{port}/json", timeout=2).read().decode())
    shell = next((t for t in targets if t.get("type") == "page"
                  and str(t.get("url", "")).startswith("file:")
                  and t.get("webSocketDebuggerUrl")), None)
    if not shell:
        raise RuntimeError("客服小助手外壳页未找到，无法重开聊天页")
    async with websockets.connect(shell["webSocketDebuggerUrl"], proxy=None, max_size=8 * 1024 * 1024) as ws:
        expr = "window.open(" + json.dumps(chat_url) + ", '_blank'); 'opened'"
        await ws.send(json.dumps({"id": 1, "method": "Runtime.evaluate",
                                  "params": {"expression": expr, "awaitPromise": True, "returnByValue": True}}))
        try:
            await asyncio.wait_for(ws.recv(), timeout=8)
        except Exception:
            pass
    return get_page_ws(port, timeout=timeout, url_contains="chat/receive")


# 没有新建成功、只能借用「已存在的聊天页」时记在这里：收尾时绝不能关掉用户的页面
BORROWED_TARGETS: set[str] = set()


async def close_target(port: int, target_id: str) -> None:
    if target_id in BORROWED_TARGETS:
        BORROWED_TARGETS.discard(target_id)
        return
    import websockets
    browser_ws = get_browser_ws(port)
    async with websockets.connect(browser_ws, proxy=None, max_size=8 * 1024 * 1024) as ws:
        await ws.send(json.dumps({"id": 1, "method": "Target.closeTarget", "params": {"targetId": target_id}}))
        try:
            await asyncio.wait_for(ws.recv(), timeout=3)
        except Exception:
            pass


class CDP:
    def __init__(self, ws_url: str):
        self.ws_url = ws_url
        self._id = 0

    async def _call(self, method: str, params: dict[str, Any] | None = None,
                    timeout: float = 60, retries: int = 2) -> dict[str, Any]:
        import websockets
        last_error: Exception | None = None
        for attempt in range(retries):
            self._id += 1
            mid = self._id
            try:
                async with websockets.connect(self.ws_url, proxy=None, max_size=32 * 1024 * 1024) as ws:
                    await ws.send(json.dumps({"id": mid, "method": method, "params": params or {}}))
                    deadline = time.time() + timeout
                    while time.time() < deadline:
                        msg = json.loads(await asyncio.wait_for(ws.recv(), timeout=timeout))
                        if msg.get("id") == mid:
                            return msg.get("result") or msg
            except Exception as exc:  # 连接被 Electron 重置时重试
                last_error = exc
                await asyncio.sleep(0.5)
        return {"error": f"CDP {method} 失败：{type(last_error).__name__}: {last_error}"}

    async def evaluate(self, expr: str, timeout: float = 60) -> Any:
        # 2026-12-07：长任务（捡单翻100页~83s）必须透传大 timeout，
        # 否则 _call 默认 60s 就断开连接 → 返回空 dict。
        result = await self._call(
            "Runtime.evaluate",
            {"expression": expr, "awaitPromise": True, "returnByValue": True},
            timeout=timeout,
        )
        if "exceptionDetails" in result:
            return {"error": str(result["exceptionDetails"])[:400]}
        if "error" in result and "result" not in result:
            # _call 连接失败时返回 {"error": ...}，这里要透传出去，别变成 None
            return {"error": result["error"]}
        return (result.get("result") or {}).get("value")

    async def goto(self, url: str) -> None:
        await self._call("Page.navigate", {"url": url})

    async def maximize(self, width: int = 1600, height: int = 1000) -> bool:
        """放大视口到宽屏：Electron 后台页卡默认窗口小，聊天区会被挤成客户资料面板，
        放大后截图才能同时看到星标列表 + 完整聊天记录。每次操作前调用。"""
        res = await self._call("Emulation.setDeviceMetricsOverride", {
            "width": width, "height": height, "deviceScaleFactor": 1, "mobile": False,
        })
        return "error" not in res

    async def bring_to_front(self) -> bool:
        """把页卡提到前台：后台标签会被 Chromium 节流，截不到帧（返回空图）。
        外部浏览器模式下借用的就是用户已开的标签，必须先激活再截图。"""
        res = await self._call("Page.bringToFront", timeout=8, retries=1)
        return "error" not in res

    async def screenshot(self, clip: dict[str, Any] | None = None) -> bytes | None:
        """截图。clip 为 {x,y,width,height} 时只截该区域（用于截取搜索结果面板）。"""
        params: dict[str, Any] = {"format": "png", "captureBeyondViewport": False}
        if clip:
            params["clip"] = {
                "x": float(clip.get("x", 0)),
                "y": float(clip.get("y", 0)),
                "width": float(clip.get("width", 0)),
                "height": float(clip.get("height", 0)),
                "scale": 1,
            }
        # clip 参数在 Electron 后台页卡上不稳定，统一截全页后由调用方裁剪
        params.pop("clip", None)
        await self._call("Page.enable", timeout=8, retries=1)  # reload 后需重新启用 Page domain
        await self.bring_to_front()
        result = await self._call("Page.captureScreenshot", params, timeout=12, retries=1)
        data = result.get("data")
        if not isinstance(data, str):
            # 后台标签 / 浏览器窗口最小化时 surface 抓不到帧：依次换参数重试
            for extra in ({"fromSurface": False}, {"captureBeyondViewport": True},
                          {"fromSurface": False, "captureBeyondViewport": True}):
                await self.bring_to_front()
                await asyncio.sleep(0.5)
                attempt = dict(params)
                attempt.update(extra)
                result = await self._call("Page.captureScreenshot", attempt, timeout=12, retries=1)
                data = result.get("data")
                if isinstance(data, str):
                    break
        if not isinstance(data, str):
            import sys as _sys
            if isinstance(result, dict):
                err_obj = result.get("error")
                err = err_obj.get("message") if isinstance(err_obj, dict) else str(err_obj or "no-data")
            else:
                err = f"call-returned:{str(result)[:100]}"
            print(f"[cdp] 截图失败：{err}", file=_sys.stderr, flush=True)
        return base64.b64decode(data) if isinstance(data, str) else None
