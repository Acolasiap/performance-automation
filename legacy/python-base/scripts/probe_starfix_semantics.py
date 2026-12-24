#!/usr/bin/env python
"""一次性实验：确认 starFix 的语义（是「设置」还是「切换」），用真实星标列表前后对比。

流程：读星标(前) -> 调一次 starFix -> 读星标(后) -> 再调一次 -> 再读(后2)
用法：python probe_starfix_semantics.py <port> <openid> <appid> <设备号>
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

CLICK_STAR = ("(()=>{const t=Array.from(document.querySelectorAll('.list-filter-tab'))"
              ".find(e=>(e.textContent||'').trim().startsWith('星标'));if(t){t.click();return 1}return 0})()")
CLICK_ALL = ("(()=>{const t=Array.from(document.querySelectorAll('.list-filter-tab'))"
             ".find(e=>(e.textContent||'').trim()==='全部');if(t){t.click();return 1}return 0})()")


async def main() -> int:
    port = int(sys.argv[1])
    openid, appid, dev = sys.argv[2], sys.argv[3], sys.argv[4]
    ws = cdp.get_page_ws(port, timeout=8, url_contains="kf.zhimakf.com")
    c = cdp.CDP(ws)

    async def read_star(tag: str) -> str:
        await c.evaluate(CLICK_STAR)
        await asyncio.sleep(3.0)
        rows = json.loads(await c.evaluate(JS_LIST))
        hit = [r for r in rows if r["openid"] == openid or r["name"] == dev]
        star = hit[0]["star"] if hit else "absent"
        print(f"  [{tag}] 星标列表中: {star}（共 {len(rows)} 条）", flush=True)
        return star

    async def call_once(tag: str) -> None:
        body = ("new URLSearchParams({openid:" + json.dumps(openid) + ",wechatapp_id:" + json.dumps(appid)
                + ",color:'#FF9900'})")
        expr = ("(async()=>{const r=await fetch('/customer/starFix?log_time='+Date.now(),"
                "{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},body:"
                + body + "});const t=await r.text();return t.slice(0,200)})()")
        raw = await c.evaluate(expr)
        print(f"  [{tag}] 接口返回: {raw}", flush=True)

    before = await read_star("前")
    await call_once("第1次调用")
    await read_star("后1")
    await call_once("第2次调用")
    after2 = await read_star("后2")
    await c.evaluate(CLICK_ALL)
    print(f"\n结论输入：before={before} after1/after2 见上")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
