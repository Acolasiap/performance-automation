#!/usr/bin/env python
"""真实状态读取：每次都用「全部 -> 星标」强制刷新，避免读到缓存。

python probe_starfix_read.py <port> <openid> <appid> <name> [--call]
"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import app.cdp as cdp  # noqa: E402

JS_LIST = """(()=>{const st=document.querySelector('#app')?.__vue__?.$store?.state?.receive||{};
const list=st.list||[];return JSON.stringify(list.map(f=>({openid:String(f.openid||''),name:String(f.name||''),star:String(f.is_star||'0')})))})()"""
CLICK_ALL = ("(()=>{const t=Array.from(document.querySelectorAll('.list-filter-tab'))"
             ".find(e=>(e.textContent||'').trim()==='全部');if(t){t.click();return 1}return 0})()")
CLICK_STAR = ("(()=>{const t=Array.from(document.querySelectorAll('.list-filter-tab'))"
              ".find(e=>(e.textContent||'').trim().startsWith('星标'));if(t){t.click();return 1}return 0})()")


async def main() -> int:
    port = int(sys.argv[1])
    openid, appid, name = sys.argv[2], sys.argv[3], sys.argv[4]
    do_call = "--call" in sys.argv
    ws = cdp.get_page_ws(port, timeout=8, url_contains="kf.zhimakf.com")
    c = cdp.CDP(ws)

    async def fresh_read(tag: str) -> str:
        await c.evaluate(CLICK_ALL)
        await asyncio.sleep(2.0)
        await c.evaluate(CLICK_STAR)
        await asyncio.sleep(3.0)
        rows = json.loads(await c.evaluate(JS_LIST))
        hit = [r for r in rows if r["openid"] == openid or r["name"] == name]
        star = hit[0]["star"] if hit else "absent"
        print(f"  [{tag}] 星标数={len(rows)} 目标={star}", flush=True)
        return star

    before = await fresh_read("调用前")
    if do_call:
        body = ("new URLSearchParams({openid:" + json.dumps(openid) + ",wechatapp_id:" + json.dumps(appid)
                + ",color:'#FF9900'})")
        expr = ("(async()=>{const r=await fetch('/customer/starFix?log_time='+Date.now(),"
                "{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},body:"
                + body + "});return (await r.text()).slice(0,200)})()")
        print("  接口返回:", await c.evaluate(expr), flush=True)
        await fresh_read("调用后")
    await c.evaluate(CLICK_ALL)
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
