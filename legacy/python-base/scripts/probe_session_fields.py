import asyncio, json, sys
sys.path.insert(0, "python")
import app.cdp as cdp

JS = r"""(() => {
  var app = document.querySelector('#app');
  var st = (app && app.__vue__ && app.__vue__.$store && app.__vue__.$store.state.receive) || {};
  var list = st.list || [];
  var out = { count: list.length, sample: {} };
  var f = null;
  for (var i = 0; i < list.length; i++) { if (String(list[i].is_star) === '1') { f = list[i]; break; } }
  if (!f && list.length) f = list[0];
  if (f) {
    for (var k in f) {
      var v = f[k];
      if (v === null || typeof v === 'string' || typeof v === 'number' || typeof v === 'boolean') {
        out.sample[k] = (typeof v === 'string') ? v.slice(0, 60) : v;
      }
    }
  }
  return JSON.stringify(out);
})()"""


async def main():
    ws = cdp.get_page_ws(9222, timeout=8, url_contains="chat/receive")
    c = cdp.CDP(ws)
    r = await c.evaluate(JS)
    d = json.loads(r) if isinstance(r, str) else r
    print("count", d.get("count"))
    for k, v in sorted((d.get("sample") or {}).items()):
        print(f"  {k} = {v}")


asyncio.run(main())
