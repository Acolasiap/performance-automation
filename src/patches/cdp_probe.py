# -*- coding: utf-8 -*-
"""CDP 辅助：在客服页面内执行 JS / 读取 perf-window 的观察日志。"""
import asyncio
import json
import sys
import urllib.request

import websockets

BASE = "http://127.0.0.1:9222"


def targets():
    return json.loads(urllib.request.urlopen(BASE + "/json/list", timeout=5).read())


async def evaluate(ws_url, expr, timeout=30):
    async with websockets.connect(ws_url, proxy=None, max_size=32 * 1024 * 1024) as ws:
        await ws.send(json.dumps({"id": 1, "method": "Runtime.evaluate",
                                  "params": {"expression": expr, "returnByValue": True,
                                             "awaitPromise": True}}))
        while True:
            msg = json.loads(await asyncio.wait_for(ws.recv(), timeout=timeout))
            if msg.get("id") == 1:
                return msg.get("result", {}).get("result", {}).get("value")


async def main():
    action = sys.argv[1] if len(sys.argv) > 1 else "open"
    ts = targets()
    chat = next((t for t in ts if t.get("type") == "page"
                 and "xiaokefu.com.cn" in t.get("url", "") and "chat" in t.get("url", "")), None)
    if not chat:
        print("NO_CHAT_PAGE", [t.get("url", "")[:60] for t in ts if t.get("type") == "page"])
        return
    if action == "open":
        expr = """(async()=>{const r=await fetch('http://localhost:9900/proxy/claim-auto/window',
          {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action:'open'})});
          return JSON.stringify(await r.json().catch(()=>({raw:String(r.status)})));})()"""
        print("OPEN:", await evaluate(chat["webSocketDebuggerUrl"], expr))
    elif action == "log":
        perf = next((t for t in ts if t.get("type") == "page"
                     and "xiaokefu.com.cn" in t.get("url", "") and "chat" in t.get("url", "")), None)
        # perf-window 与主聊天页共享 localStorage? 不共享 window。逐个 page 找有 gate 日志的
        found = False
        for t in ts:
            if t.get("type") != "page":
                continue
            try:
                v = await evaluate(t["webSocketDebuggerUrl"],
                                   "JSON.stringify(window.__arShotGateLog||null)")
                if v and v != "null":
                    print("LOG from", t.get("url", "")[:80])
                    print(v)
                    found = True
            except Exception as e:
                pass
        if not found:
            print("NO_GATE_LOG_YET")
    elif action == "eval":
        expr = sys.argv[2]
        print(await evaluate(chat["webSocketDebuggerUrl"], expr))
    elif action == "start":
        limit = sys.argv[2] if len(sys.argv) > 2 else "5"
        expr = """(async()=>{const tok=window.AR_localToken||'';
          const r=await fetch('http://localhost:9900/proxy/claim-auto/start',
          {method:'POST',headers:{'Content-Type':'application/json','X-Zhima-Token':tok},
           body:JSON.stringify({limit:%s,mode:'readonly'})});
          return JSON.stringify(await r.json().catch(()=>({status:r.status})));})()""" % limit
        print("START:", await evaluate(chat["webSocketDebuggerUrl"], expr))


if __name__ == "__main__":
    asyncio.run(main())
