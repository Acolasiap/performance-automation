# -*- coding: utf-8 -*-
"""自定义订单接入 v3：源码级重编译（替代 v2 的手工字节码拼装）。

改造点（全部源码级，source 用参数透传，不用全局状态 —— v2 失败根因）：
1. claim_leak.fetch_commission_rows 增加 source kwonly 参数；
   source=custom 时改拉奇成「自定义收款」列表（/zengzhibill/grid.do）。
2. leak_flow.start_leak 增加 source 参数，透传给 fetch_commission_rows，
   并写进 run.filters（状态栏/去重口径）。
3. claim_automation._handle_claim_auto_leak 从 body 读 source 传给 start_leak。

用 D:/py312/python.exe 运行（必须与 pyrt 的 3.12 一致）。
"""
import struct, marshal, zlib, os, sys

SRC_DIR = r"D:\pylingual_out"
EXE = r"C:/Users/Administrator/AppData/Local/Programs/回声工作台-veb354419c1/回声工作台/zhima-desktop/resources/pyrt/zhima-pyrt.exe.bak-before-custom"
OUT = r"D:/pyrt_rebuild/zhima-pyrt-custom-v3.exe"
MAGIC = b"MEI\014\013\012\013\016"

# ---------- 1. claim_leak 改造 ----------
CUSTOM_FETCH = '''

def _custom_fetch_rows(staff_name, now, log):
    """自定义收款接入：拉奇成 /zengzhibill/grid.do（当月、已支付、本账号），
    映射成佣金行同构结构后复用 project_row/owned_by，交给原捡漏链。"""
    import calendar as _cal
    import random as _rnd
    from api_server import qicheng_api as _qa
    c = _qa.QichengClient()
    c.restore()
    c.require_session()
    if now is None:
        import time as _t
        now = _t.time()
    import datetime as _dt
    dnow = _dt.datetime.fromtimestamp(now) if isinstance(now, (int, float)) else now
    y, m = dnow.year, dnow.month
    start = "%04d-%02d-01 00:00:00" % (y, m)
    end = "%04d-%02d-%02d 23:59:59" % (y, m, _cal.monthrange(y, m)[1])
    keys = ("payStatus billNo billDesc createDateStart createDateEnd payDateStart payDateEnd "
            "createUserName billType payNo transDateStart transDateEnd refundUserName expressNo "
            "deviceType shipmentStatus shipmentDateStart shipmentDateEnd shipmentMchNo").split()
    vals = {"payStatus": "1", "billType": "1", "createUserName": staff_name,
            "createDateStart": start, "createDateEnd": end}
    out = []
    pages = 0
    while pages < 20:
        params = {"responseFunction": "grid", "firstLoad": "true" if pages == 0 else "false",
                  "rfm": str(_rnd.random())}
        form = {k: vals.get(k, "") for k in keys}
        resp = c._request_json("POST", "/zengzhibill/grid.do", params, form,
                               "/pages/zengzhibill/list.html")
        rows = ((resp or {}).get("data") or {}).get("rows") or []
        out.extend(rows)
        pages += 1
        if len(rows) < 15:
            break
    mine = []
    # 诊断：把前几行的 createUserName 写到文件（复合格式如「√在线客服（黄天胜）」要包含匹配）
    try:
        import json as _js
        _sample = [str(r.get("createUserName") or "") for r in out[:8]]
        import os as _os
        _diag = _os.path.join(_os.environ.get("LOCALAPPDATA", ""), "芝麻助手", "custom_fetch_diag.json")
        with open(_diag, "w", encoding="utf-8") as _f:
            _js.dump({"staff_name": staff_name, "total": len(out), "sample_createUserName": _sample,
                      "keys": sorted(out[0].keys()) if out else []}, _f, ensure_ascii=False, indent=2)
    except Exception:
        pass
    for r in out:
        _cu = str(r.get("createUserName") or "").strip()
        if _cu != staff_name and staff_name not in _cu:
            continue
        mine.append(project_row({
            "vcode": str(r.get("billDesc") or ""),
            "wxOrderNumber": str(r.get("billNo") or ""),
            "orderMoney": r.get("billAmount"),
            "commissionAmount": 0,
            "wxOrderDate": r.get("createDate"),
            "commissionTypeStr": str(r.get("billTypeStr") or ""),
            "cfgName": "",
            "userName": str(r.get("createUserName") or ""),
        }))
    if log:
        log("自定义收款: %s~%s userName=%s → %d 行（%d 页），本账号 %d 行" % (
            start, end, staff_name, len(out), pages, len(mine)))
    return {"rows": mine, "pages": pages, "raw": len(out), "reclaim": 0,
            "foreign": len(out) - len(mine), "filter_applied": False,
            "start": start, "end": end, "source": "custom"}
'''

OLD_FETCH_SIG = "def fetch_commission_rows(staff_name: str, *, now: Optional[float]=None, log: Callable[[str], None]=_log_silent) -> dict[str, Any]:"
NEW_FETCH_SIG = "def fetch_commission_rows(staff_name: str, *, now: Optional[float]=None, log: Callable[[str], None]=_log_silent, source: str='commission') -> dict[str, Any]:"
OLD_FETCH_BODY = "    from ..qicheng import qicheng_client\n    qicheng_client.require_session()"
NEW_FETCH_BODY = "    if str(source).strip().lower() == 'custom':\n        return _custom_fetch_rows(staff_name, now, log)\n    from ..qicheng import qicheng_client\n    qicheng_client.require_session()"

# ---------- 2. leak_flow 改造 ----------
OLD_START_SIG = "    def start_leak(self, limit: int=constants.LIMIT_UNLIMITED) -> str:"
NEW_START_SIG = "    def start_leak(self, limit: int=constants.LIMIT_UNLIMITED, source: str='commission') -> str:"
OLD_FETCH_CALL = "                    fetched = claim_leak.fetch_commission_rows(staff_name, log=self._log)"
NEW_FETCH_CALL = "                    fetched = claim_leak.fetch_commission_rows(staff_name, log=self._log, source=source)"
OLD_RUN_FILTER = "            self.run_id = self._store.create_run(constants.MODE_LEAK, {'source': 'commission', 'month': month, 'leak_limit': self.limit, 'staff_name': staff_name})"
NEW_RUN_FILTER = "            self.run_id = self._store.create_run(constants.MODE_LEAK, {'source': source, 'month': month, 'leak_limit': self.limit, 'staff_name': staff_name})"

# ---------- 3. claim_automation 改造 ----------
OLD_LEAK_LIMIT = "                        limit = int(payload.get('limit') or runner.LIMIT_UNLIMITED)"
NEW_LEAK_LIMIT = "                        limit = int(payload.get('limit') or runner.LIMIT_UNLIMITED)\n                        leak_source = str(payload.get('source') or 'commission').strip().lower()\n                        if leak_source not in ('commission', 'custom'):\n                            leak_source = 'commission'"
OLD_START_CALL = "                            run_id = engine.start_leak(limit=limit)"
NEW_START_CALL = "                            run_id = engine.start_leak(limit=limit, source=leak_source)"


def apply(src, old, new, label, count=1):
    n = src.count(old)
    if n < count:
        raise SystemExit("PACT-FAIL %s: 期望 %d 处，实际 %d 处" % (label, count, n))
    print("PATCH %s: %d 处" % (label, n))
    return src.replace(old, new, count)


def compile_module(name, src):
    ns = {"__name__": name}
    co = compile(src, name.replace(".", "\\") + ".py", "exec")
    return co


def parse_exe(data):
    cp = data.rfind(MAGIC)
    magic, pkg_len, toc_off, toc_len, pyver, pylib = struct.unpack('!8sIIii64s', data[cp:cp+88])
    pkg_start = cp + 88 - pkg_len
    pos = pkg_start + toc_off
    entries = []
    end = pkg_start + toc_off + toc_len
    while pos < end:
        (elen,) = struct.unpack('!i', data[pos:pos+4])
        nlen = struct.calcsize('!iIIIBc')
        epos, clen, ulen, cflag, typ = struct.unpack('!IIIBc', data[pos+4:pos+4+nlen-4])
        name = data[pos+4+nlen-4:pos+elen].split(b'\0')[0].decode('utf-8', 'replace')
        entries.append({'name': name, 'off': epos, 'clen': clen, 'ulen': ulen, 'cflag': cflag, 'type': typ})
        pos += elen
    return cp, pkg_start, pkg_len, toc_off, toc_len, pyver, pylib, entries


def main():
    # 读反编译源码并改
    leak = open(os.path.join(SRC_DIR, "decompiled_claim_leak.py"), encoding="utf-8").read()
    leak = apply(leak, OLD_FETCH_SIG, NEW_FETCH_SIG, "leak.fetch签名")
    leak = apply(leak, OLD_FETCH_BODY, NEW_FETCH_BODY, "leak.fetch分支")
    leak = leak + CUSTOM_FETCH
    print("leak 源码长度", len(leak))

    flow = open(os.path.join(SRC_DIR, "decompiled_leak_flow.py"), encoding="utf-8").read()
    flow = apply(flow, OLD_START_SIG, NEW_START_SIG, "flow.start_leak签名")
    flow = apply(flow, OLD_FETCH_CALL, NEW_FETCH_CALL, "flow.fetch调用")
    flow = apply(flow, OLD_RUN_FILTER, NEW_RUN_FILTER, "flow.run filters")
    print("flow 源码长度", len(flow))

    auto = open(os.path.join(SRC_DIR, "decompiled_claim_automation.py"), encoding="utf-8").read()
    auto = apply(auto, OLD_LEAK_LIMIT, NEW_LEAK_LIMIT, "auto.读source")
    auto = apply(auto, OLD_START_CALL, NEW_START_CALL, "auto.传source")
    print("auto 源码长度", len(auto))

    mods = {
        "api_server.claim.claim_leak": leak,
        "api_server.claim.runner.leak_flow": flow,
        "api_server.claim.claim_automation": auto,
    }
    compiled = {k: compile_module(k, v) for k, v in mods.items()}

    # 打开 exe，替换 PYZ 内模块
    data = bytearray(open(EXE, 'rb').read())
    cp, pkg_start, pkg_len, toc_off, toc_len, pyver, pylib, entries = parse_exe(data)
    pe = next(e for e in entries if e['name'] == 'PYZ.pyz')
    pyz_off = pkg_start + pe['off']
    pyz = bytes(data[pyz_off:pyz_off + pe['clen']])
    magic4 = pyz[4:8]
    tp = struct.unpack('!i', pyz[8:12])[0]
    toc = list(marshal.loads(pyz[tp:]))
    toc_dict = dict(toc)

    new_blobs = {}
    for mod, co in compiled.items():
        if mod not in toc_dict:
            raise SystemExit("PYZ 无模块 " + mod)
        # 校验原 code 能 unmarshal（用 3.12）
        typ, mp, ml = toc_dict[mod]
        raw = zlib.decompress(pyz[mp:mp+ml])
        header = raw[:16] if raw[:4] == bytes.fromhex('cb0d0d0a') else b''
        orig = marshal.loads(raw[len(header):])
        print("模块", mod, "原 code", len(orig.co_code), "新 code", len(co.co_code))
        new_blobs[mod] = zlib.compress(header + marshal.dumps(co), 9)

    # 重建 PYZ（顺序排布，TOC 重写）
    body = bytearray(b'\0' * 5)
    pos = 17
    new_toc = []
    for name, (t, p, l) in toc:
        comp = new_blobs.get(name, pyz[p:p+l])
        new_toc.append((name, (t, pos, len(comp))))
        body.extend(comp)
        pos += len(comp)
    new_pyz = b'PYZ\0' + magic4 + struct.pack('!i', pos) + bytes(body) + marshal.dumps(new_toc)

    # 重建 CArchive
    out = bytearray()
    nes = []
    for e in entries:
        if e['name'] == 'PYZ.pyz':
            comp, cf = new_pyz, 0
        else:
            comp = bytes(data[pkg_start+e['off']:pkg_start+e['off']+e['clen']])
            cf = e['cflag']
        off = len(out)
        out.extend(comp)
        ne = dict(e); ne['off'] = off; ne['clen'] = len(comp); ne['cflag'] = cf
        nes.append(ne)
    def align(n): return (n + 15) & ~15
    tb = bytearray()
    for e in nes:
        nm = e['name'].encode() + b'\0'
        es = align(struct.calcsize('!iIIIBc') + len(nm))
        en = struct.pack('!iIIIBc', es, e['off'], e['clen'], e['ulen'], e['cflag'], e['type']) + nm
        en += b'\0' * (es - len(en))
        tb.extend(en)
    to = len(out)
    out.extend(tb)
    cookie = MAGIC + struct.pack('!IIii64s', len(out)+88, to, len(tb), pyver, pylib)
    out.extend(cookie)
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    open(OUT, 'wb').write(bytes(data[:pkg_start]) + bytes(out))
    print("写出", OUT, os.path.getsize(OUT))

    # 验证：重开检查结构 + 关键函数存在
    d2 = open(OUT, 'rb').read()
    cp2, ps2, _, _, _, _, _, en2 = parse_exe(d2)
    pe2 = next(e for e in en2 if e['name'] == 'PYZ.pyz')
    pz2 = d2[ps2+pe2['off']:ps2+pe2['off']+pe2['clen']]
    t2 = struct.unpack('!i', pz2[8:12])[0]
    toc2 = dict(marshal.loads(pz2[t2:]))
    def find(c, n):
        stack = [c]
        while stack:
            cur = stack.pop()
            for k in cur.co_consts:
                if isinstance(k, types.CodeType):
                    if k.co_name == n:
                        return k
                    stack.append(k)
        return None
    import types
    for mod, fn in [("api_server.claim.claim_leak", "fetch_commission_rows"),
                    ("api_server.claim.claim_leak", "_custom_fetch_rows"),
                    ("api_server.claim.runner.leak_flow", "start_leak"),
                    ("api_server.claim.claim_automation", "_handle_claim_auto_leak")]:
        typ, mp, ml = toc2[mod]
        r = zlib.decompress(pz2[mp:mp+ml])
        c = marshal.loads(r[16:] if r[:4] == bytes.fromhex('cb0d0d0a') else r)
        f = find(c, fn)
        print("验证", mod, fn, "->", "OK" if f else "MISS",
              ("kwonly=%d" % f.co_kwonlyargcount) if f else "")
    print("DONE")


if __name__ == '__main__':
    main()
