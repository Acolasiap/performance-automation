# -*- coding: utf-8 -*-
"""v6：提交成功后自动上传截图到云端 ledger_shots（跨分机可查）。

基于 status-safe exe：
1. custom_bridge 追加 upload_screenshot_async（后台线程上传，不阻塞提交）
2. submit._finish_submit 函数级替换：成功状态(registered/double)时触发上传
"""
import struct, marshal, zlib, os, types, textwrap, re

SRC_EXE = r"D:/pyrt_rebuild/zhima-pyrt-status-safe.exe"
OUT = r"D:/pyrt_rebuild/zhima-pyrt-cloud-upload.exe"
MAGIC = b"MEI\014\013\012\013\016"
SRC_DIR = r"D:\pylingual_out"

UPLOAD_FUNC = '''

def upload_screenshot_async(store, order_no, device_no, log=None):
    """提交成功后后台上传截图到云端 ledger_shots（跨分机可查）。失败不影响提交结果。"""
    import threading as _th, base64 as _b64, json as _js, urllib.request as _ur
    def _run():
        try:
            path = store.claim_screenshot_path(str(order_no or ''))
            if not path or not os.path.exists(path):
                return
            raw = open(path, 'rb').read()
            if not raw:
                return
            b64 = 'data:image/png;base64,' + _b64.b64encode(raw).decode('ascii')
            body = _js.dumps({'device_no': str(device_no or ''), 'order_no': str(order_no or ''),
                              'image_url': b64}).encode('utf-8')
            hdr = {'x-wb-webapp-access-key': 'wbpk_wmgtIgB5meuQf8iGvpvHcE_2YzjsRSWMs7QYTnW7JbpKF036qsW2yyP',
                   'Content-Type': 'application/json', 'Prefer': 'return=minimal'}
            req = _ur.Request('https://performance-case-library.app.workbuddy.host/.cloud/database/rest/ledger_shots',
                              data=body, headers=hdr, method='POST')
            resp = _ur.urlopen(req, timeout=30)
            if log: log('截图已上传云端: %s / %s (HTTP %d)' % (device_no, order_no, resp.status))
        except Exception as _e:
            if log: log('截图上传云端失败（不影响提交）: %s' % str(_e)[:120])
    try:
        _th.Thread(target=_run, daemon=True).start()
    except Exception:
        pass
'''

# 成功状态常量名（在 _finish_submit 里引用 constants.REVIEW_REGISTERED 等）
SUCCESS_CHECK = '''        if review_state in (constants.REVIEW_REGISTERED, constants.REVIEW_DOUBLE_REGISTERED):
            try:
                from .. import custom_bridge
                _dev = str(row.get('device_no') or '')
                custom_bridge.upload_screenshot_async(self._store, order_no, _dev, self._log)
            except Exception:
                pass
'''


def extract_func(src, name):
    lines = src.splitlines(keepends=True)
    start = None
    for i, l in enumerate(lines):
        if l.strip().startswith('def ' + name + '('):
            start = i; break
    if start is None: raise SystemExit('找不到 ' + name)
    indent = len(lines[start]) - len(lines[start].lstrip())
    out = [lines[start]]
    for j in range(start+1, len(lines)):
        l = lines[j]
        if not l.strip(): out.append(l); continue
        cur = len(l) - len(l.lstrip())
        if cur <= indent and (l.strip().startswith('def ') or l.strip().startswith('@')): break
        out.append(l)
    return ''.join(out)


def find_code(co, name):
    s = [co]
    while s:
        cur = s.pop()
        for k in cur.co_consts:
            if isinstance(k, types.CodeType):
                if k.co_name == name: return k
                s.append(k)
    return None


def replace_code(co, old_name, new_code):
    nc = []
    for k in co.co_consts:
        if isinstance(k, types.CodeType):
            nc.append(new_code if k.co_name == old_name else replace_code(k, old_name, new_code))
        else:
            nc.append(k)
    return co.replace(co_consts=tuple(nc))


def compile_func(src, name):
    class _Any:
        def __getattr__(self, k): return 0
        def __call__(self, *a, **kw): return self
    ns = {}
    for k in ['constants', 'custom_bridge', 'time', 'Optional', 'Any', 'dict', 'str']:
        ns[k] = _Any()
    wrapped = 'from __future__ import annotations\n' + textwrap.dedent(src)
    exec(compile(wrapped, '<patch>', 'exec'), ns)
    return ns[name].__code__


def parse_exe(data):
    cp = data.rfind(MAGIC)
    magic, pkg_len, toc_off, toc_len, pyver, pylib = struct.unpack('!8sIIii64s', data[cp:cp+88])
    pkg_start = cp + 88 - pkg_len
    pos, end = pkg_start + toc_off, pkg_start + toc_off + toc_len
    entries = []
    while pos < end:
        elen = struct.unpack('!i', data[pos:pos+4])[0]
        nlen = struct.calcsize('!iIIIBc')
        epos, clen, ulen, cflag, typ = struct.unpack('!IIIBc', data[pos+4:pos+4+nlen-4])
        name = data[pos+4+nlen-4:pos+elen].split(b'\0')[0].decode('utf-8', 'replace')
        entries.append({'name': name, 'off': epos, 'clen': clen, 'ulen': ulen, 'cflag': cflag, 'type': typ})
        pos += elen
    return cp, pkg_start, pkg_len, toc_off, toc_len, pyver, pylib, entries


def main():
    data = bytearray(open(SRC_EXE, 'rb').read())
    cp, pkg_start, pkg_len, toc_off, toc_len, pyver, pylib, entries = parse_exe(data)
    pe = next(e for e in entries if e['name'] == 'PYZ.pyz')
    pyz_off = pkg_start + pe['off']
    pyz = bytes(data[pyz_off:pyz_off+pe['clen']])
    magic4 = pyz[4:8]
    tp = struct.unpack('!i', pyz[8:12])[0]
    toc = list(marshal.loads(pyz[tp:]))
    toc_dict = dict(toc)

    modified = {}

    # 1. custom_bridge 追加上传函数（提取原模块源码，追加，整体重编译）
    CB = 'api_server.claim.custom_bridge'
    typ, mp, ml = toc_dict[CB]
    raw = zlib.decompress(pyz[mp:mp+ml])
    header = raw[:16] if raw[:4] == bytes.fromhex('cb0d0d0a') else b''
    cb_co = marshal.loads(raw[len(header):])
    # 从已有 co 无法还原源码，用外部保存的源码
    src_cb = open(r'D:\pylingual_out\custom_bridge_source.py', encoding='utf-8').read()
    cb_co2 = compile(src_cb + UPLOAD_FUNC, 'custom_bridge.py', 'exec')
    modified[CB] = (header, cb_co2)
    print('custom_bridge 加 upload_screenshot_async')

    # 2. submit._finish_submit 插入上传调用
    SUB = 'api_server.claim.runner.submit'
    typ, mp, ml = toc_dict[SUB]
    raw = zlib.decompress(pyz[mp:mp+ml])
    header2 = raw[:16] if raw[:4] == bytes.fromhex('cb0d0d0a') else b''
    sub_co = marshal.loads(raw[len(header2):])
    sb_src = open(os.path.join(SRC_DIR, 'decompiled_submit.py'), encoding='utf-8').read()
    fn = extract_func(sb_src, '_finish_submit')
    # 在 order_no 赋值后插入
    anchor = "        order_no = str(row.get('order_no') or '')\n"
    if anchor not in fn: raise SystemExit('_finish_submit 锚点未找到')
    fn2 = fn.replace(anchor, anchor + SUCCESS_CHECK, 1)
    print('原函数', len(fn.splitlines()), '新函数', len(fn2.splitlines()))
    new_finish = compile_func(fn2, '_finish_submit')
    sub_co2 = replace_code(sub_co, '_finish_submit', new_finish)
    modified[SUB] = (header2, sub_co2)

    new_blobs = {m: zlib.compress(h + marshal.dumps(c), 9) for m, (h, c) in modified.items()}

    body = bytearray(b'\0' * 5); pos = 17; new_toc = []
    for name, (t, p, l) in toc:
        comp = new_blobs.get(name, pyz[p:p+l])
        new_toc.append((name, (t, pos, len(comp))))
        body.extend(comp); pos += len(comp)
    new_pyz = b'PYZ\0' + magic4 + struct.pack('!i', pos) + bytes(body) + marshal.dumps(new_toc)

    out = bytearray(); nes = []
    for e in entries:
        if e['name'] == 'PYZ.pyz': comp, cf = new_pyz, 0
        else:
            comp = bytes(data[pkg_start+e['off']:pkg_start+e['off']+e['clen']]); cf = e['cflag']
        off = len(out); out.extend(comp)
        ne = dict(e); ne['off'] = off; ne['clen'] = len(comp); ne['cflag'] = cf
        nes.append(ne)
    def align(n): return (n+15)&~15
    tb = bytearray()
    for e in nes:
        nm = e['name'].encode()+b'\0'; es = align(struct.calcsize('!iIIIBc')+len(nm))
        en = struct.pack('!iIIIBc', es, e['off'], e['clen'], e['ulen'], e['cflag'], e['type'])+nm
        en += b'\0'*(es-len(en)); tb.extend(en)
    to = len(out); out.extend(tb)
    cookie = MAGIC + struct.pack('!IIii64s', len(out)+88, to, len(tb), pyver, pylib)
    out.extend(cookie)
    open(OUT, 'wb').write(bytes(data[:pkg_start])+bytes(out))
    print('写出', OUT, os.path.getsize(OUT))

    # 验证
    d2 = open(OUT,'rb').read()
    cp2, ps2, _, _, _, _, _, en2 = parse_exe(d2)
    pe2 = next(e for e in en2 if e['name']=='PYZ.pyz')
    pz2 = d2[ps2+pe2['off']:ps2+pe2['off']+pe2['clen']]
    t2 = struct.unpack('!i', pz2[8:12])[0]
    toc2 = dict(marshal.loads(pz2[t2:]))
    for mod, fn in [(CB,'upload_screenshot_async'), (SUB,'_finish_submit')]:
        _,mp,ml = toc2[mod]
        r = zlib.decompress(pz2[mp:mp+ml])
        c = marshal.loads(r[16:] if r[:4]==bytes.fromhex('cb0d0d0a') else r)
        f = find_code(c, fn)
        print('验证', mod.split('.')[-1], fn, '->', 'OK' if f else 'MISS')
    print('DONE')


if __name__ == '__main__':
    main()
