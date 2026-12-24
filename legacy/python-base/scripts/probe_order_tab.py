#!/usr/bin/env python
"""诊断：客户资料 iframe 里「充值订单」tab 的真实 DOM + 点击前后状态。只读，不截图不提交。"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import app.cdp as cdp  # noqa: E402
import importlib.util  # noqa: E402

spec = importlib.util.spec_from_file_location("rea", ROOT / "scripts" / "run_evidence_auto.py")
rea = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rea)
spec2 = importlib.util.spec_from_file_location("rj", ROOT / "scripts" / "rejudge_eligible.py")
rj = importlib.util.module_from_spec(spec2)
spec2.loader.exec_module(rj)

PORT = 9223
DEVICE = sys.argv[sys.argv.index("--device")+1] if "--device" in sys.argv else "5500467033"
OPENID = sys.argv[sys.argv.index("--openid")+1] if "--openid" in sys.argv else "ovj5k6LoH1izPzQfDQ-Lu7eaXC10"
ORDER = "MH26120707360253137"
AMOUNT = "79.9"
PAID = "2026-12-07 07:36:02"

JS_DUMP = r"""(() => {
  const qa = () => Array.from(document.querySelectorAll('*'));
  const tabs = qa().filter(e => {
    const t = (e.textContent||'').trim();
    return ['设备信息','充值订单','套餐信息','流量详情'].includes(t) && e.getBoundingClientRect().width > 0;
  }).map(e => {
    const r = e.getBoundingClientRect();
    return {tag: e.tagName, cls: String(e.className||'').slice(0,120),
            text: (e.textContent||'').trim().slice(0,30),
            rect: [Math.round(r.left),Math.round(r.top),Math.round(r.width),Math.round(r.height)],
            parentCls: String(e.parentElement?.className||'').slice(0,80),
            html: e.outerHTML.slice(0,200)};
  });
  const lis = qa().filter(e => e.tagName === 'LI' && e.querySelector('.recordText') && e.querySelector('.recordList'));
  return JSON.stringify({url: location.href, tabs, liCount: lis.length,
    bodyHasOrder: (document.body.innerText||'').includes(ORDER),
    liTexts: lis.map(e => (e.textContent||'').replace(/\s+/g,' ').trim().slice(0,150)),
    bodyTail: (document.body.innerText||'').slice(0,600)});
})()""".replace("ORDER", json.dumps(ORDER))


async def main():
    chat_url = cdp.find_page_url(PORT, "chat/receive") or rea.LOGIN_URL
    ws, target = await cdp.create_background_tab(PORT, chat_url, timeout=40, allow_existing=True)
    client = cdp.CDP(ws)
    await client.bring_to_front()
    print("页卡:", target[:30])
    # 打开会话
    # 诊断：分别用设备号/昵称/openid 搜索，看哪种能命中会话行
    for kw, stype in [(DEVICE, "2"), (DEVICE, "1"), (OPENID.split(".")[0], "3")]:
        try:
            hits = await client.evaluate(rj.js_search_hits(kw, stype))
            print(f"  搜索[{kw[:20]}/type{stype}]:", str(hits)[:150])
        except Exception as ex:
            print("  搜索异常:", ex)
    opened = await client.evaluate(rea.js_history_open(OPENID, DEVICE))
    print("打开会话:", str(opened)[:200])
    px, py = int(json.loads(opened).get("x") if isinstance(opened, str) else 0), 0
    o = json.loads(opened) if isinstance(opened, str) else opened
    for kind in ("mousePressed", "mouseReleased"):
        await client._call("Input.dispatchMouseEvent",
                           {"type": kind, "x": int(o.get("x") or 0), "y": int(o.get("y") or 0),
                            "button": "left", "clickCount": 1})
    await asyncio.sleep(4)
    # 点「资料」标签把 iframe 拉起来（补图流程有这步）
    try:
        raw_pt = await client.evaluate(rea.js_open_profile_tab())
        print("资料标签:", str(raw_pt)[:200])
    except Exception as exc:
        print("资料标签异常:", exc)
    await asyncio.sleep(2)
    # 找 iframe
    iframe = await rea._find_iframe(PORT, OPENID.split(".")[0], timeout=6, page=client)
    print("iframe:", type(iframe).__name__, iframe is not None)
    # 枚举 CDP /json 里所有 iframe target
    import urllib.request
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    targets = json.loads(opener.open(f"http://127.0.0.1:{PORT}/json", timeout=2).read().decode())
    print("=== 所有 iframe target ===")
    for t in targets:
        if t.get("type") == "iframe":
            print(" ", t.get("url","")[:120])
    # frame tree
    tree = await client._call("Page.getFrameTree")
    def walk(fr, d=0):
        print("  "*d, "frame:", str(fr.get("url"))[:100])
        for c in (fr.get("childFrames") or []): walk(c, d+1)
    print("=== frame tree ===")
    walk(tree.get("frameTree") or {})
    if iframe is None:
        # 用第一个 xiaokefu iframe 兜底
        for t in targets:
            if t.get("type") == "iframe" and "xiaokefu" in t.get("url",""):
                iframe = cdp.CDP(t["webSocketDebuggerUrl"]); print("兜底用iframe:",t.get("url")[:100]); break
    if iframe is None:
        await cdp.close_target(PORT, target)
        return
    # dump 初始状态
    print("\n=== 点击前 ===")
    print(str(await iframe.evaluate(JS_DUMP))[:2000])
    # 点充值订单 tab（当前代码方式）
    click_js = r"""(async () => {
      const qa = () => Array.from(document.querySelectorAll('*'));
      const tab = qa().find(e => {
        const t = (e.textContent||'').trim();
        if (t !== '充值订单') return false;
        const r = e.getBoundingClientRect();
        return r.width > 0 && r.width < 200 && r.height > 8 && r.height < 60;
      });
      if (!tab) return JSON.stringify({ok:false, error:'not found'});
      tab.click();
      return JSON.stringify({ok:true, clicked: tab.outerHTML.slice(0,200)});
    })()"""
    print("\n=== 点击 tab ===")
    print(str(await iframe.evaluate(click_js))[:500])
    await asyncio.sleep(1500)
    print("\n=== 点击后 ===")
    print(str(await iframe.evaluate(JS_DUMP))[:2000])
    # 点完后立即再读（模拟截图前）
    await asyncio.sleep(1000)
    print("\n=== 再等1秒 ===")
    print(str(await iframe.evaluate(JS_DUMP))[:2000])
    # 主页面 DOM 里的 tab（可能面板不在iframe）
    print("\n=== 主页面 tab ===")
    main_tabs = await client.evaluate(r"""(() => Array.from(document.querySelectorAll('*'))
      .filter(e => { const t=(e.textContent||'').trim(); return t==='充值订单' && e.getBoundingClientRect().width>0; })
      .map(e => ({tag:e.tagName, cls:String(e.className||'').slice(0,80), html:e.outerHTML.slice(0,150)})))()""")
    print(str(main_tabs)[:1000])
    await cdp.close_target(PORT, target)


if __name__ == "__main__":
    asyncio.run(main())
