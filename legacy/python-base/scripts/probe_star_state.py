#!/usr/bin/env python
"""只读探测：当前客服页星标列表中，指定客户是否仍处于星标状态。不新建页卡、不提交。"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PORT = 9222
for _i, _a in enumerate(sys.argv):
    if _a == "--port" and _i + 1 < len(sys.argv):
        PORT = int(sys.argv[_i + 1])

sys.path.insert(0, str(ROOT))

import app.cdp as cdp  # noqa: E402

JS = """(()=>{
  const st = document.querySelector('#app')?.__vue__?.$store?.state?.receive || {};
  const list = st.list || [];
  const tabs = Array.from(document.querySelectorAll('.list-filter-tab')).map(e=>(e.textContent||'').trim());
  const rows = list.map(f => ({
    openid: String(f.openid||''),
    real: String(f.real_open_id||''),
    name: String(f.name||''),
    nick: String(f.nickName||''),
    app: String(f.wechatapp_id||''),
    star: String(f.is_star||'0'),
    color: String(f.color||f.star_color||''),
    last: String(f.last_chat_time||'')
  }));
  return JSON.stringify({total: rows.length, tabs, starRows: rows.filter(r=>r.star==='1'), rows});
})()"""


async def main() -> int:
    ws = None
    # 内嵌窗口可能停在星标页/客户管理页，都能读到同一个 store
    for key in ("starList", "chat/receive", "kf.zhimakf.com", "xiaokefu.com.cn"):
        try:
            ws = cdp.get_page_ws(PORT, timeout=8, url_contains=key)
            break
        except Exception:
            ws = None
    if not ws:
        print("NO_CHAT_PAGE")
        return 1
    c = cdp.CDP(ws)
    if "--star-tab" in sys.argv:
        # 强制刷新：先切「全部」再切「星标」，否则读到的是缓存列表
        await c.evaluate(
            "(()=>{const t=Array.from(document.querySelectorAll('.list-filter-tab'))"
            ".find(e=>(e.textContent||'').trim()==='全部');if(t){t.click();return 1}return 0})()")
        await asyncio.sleep(2)
        await c.evaluate(
            "(()=>{const t=Array.from(document.querySelectorAll('.list-filter-tab'))"
            ".find(e=>(e.textContent||'').trim().startsWith('星标'));if(t){t.click();return 1}return 0})()")
        await asyncio.sleep(3)
    raw = await c.evaluate(JS)
    data = json.loads(raw) if isinstance(raw, str) else (raw or {})
    print("tabs:", data.get("tabs"))
    print("list total:", data.get("total"), "| starred:", len(data.get("starRows") or []))
    _rest = list(sys.argv[1:])
    if "--port" in _rest:
        _i = _rest.index("--port")
        del _rest[_i:_i + 2]
    targets = [a for a in _rest if not a.startswith("--")] or ["8820470905", "8510493793"]
    print("\n--- 星标列表（name/nick/openid/app/last）---")
    for r in data.get("starRows") or []:
        print(f"  {r['name']:<16} {r['nick']:<12} {r['openid'][:34]:<34} app={r['app']} last={r['last']}")
    print("\n--- 目标客户命中 ---")
    for t in targets:
        hit = [r for r in (data.get("rows") or []) if t in (r["name"], r["nick"], r["openid"])]
        if not hit:
            print(f"  {t}: 不在当前会话列表（可能属于其它 wechatapp 或已不在列表）")
        for r in hit:
            print(f"  {t}: is_star={r['star']} app={r['app']} openid={r['openid'][:34]} last={r['last']} color={r['color']}")
    # 落一份快照，便于对比
    out = Path(__file__).resolve().parents[2] / "reports" / "star_state.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    print("\nsnapshot ->", out)
    if "--star-tab" in sys.argv:
        await c.evaluate(
            "(()=>{const t=Array.from(document.querySelectorAll('.list-filter-tab'))"
            ".find(e=>(e.textContent||'').trim()==='全部');if(t){t.click();return 1}return 0})()")
        print("已切回「全部」")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
