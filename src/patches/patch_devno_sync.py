# -*- coding: utf-8 -*-
"""v8：阻止云端旧坏设备号回流覆盖本机。

在 claim_store 的两个落库入口做设备号规范化：
1. upsert_customer：字符串/字符数组统一切回完整设备号
2. apply_cloud_state（云端快照合并）：同样规范化；若云端是坏字符数组而本机已有正常设备号，
   直接跳过该行，不让云端旧数据覆盖本机修复结果。

基于当前运行 exe（v7）做函数级替换，其余模块保持原字节码。
"""
import os as _self_os, sys as _self_sys
_self_dir = _self_os.path.dirname(_self_os.path.abspath(__file__))
if _self_dir not in _self_sys.path:
    _self_sys.path.insert(0, _self_dir)
import struct, marshal, zlib, os, sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
import patch_custom_v4 as v4
from patch_io import env_path, write_output

EXE = env_path('EXE', r"D:/pyrt_rebuild/zhima-pyrt-v10-base.exe")
OUT = env_path('OUT', r"D:/pyrt_rebuild/zhima-pyrt-devno-sync.exe")
SRC = env_path('SRC', r"D:\pylingual_out\decompiled_claim_store.py")
MOD = 'api_server.claim.claim_store'

NORMALIZE_CORE = """        import re as _dev_re
        if isinstance(device_nos, str):
            device_nos = [s for s in _dev_re.split(r'[^\\dCcMm]+', device_nos) if s]
        elif isinstance(device_nos, (list, tuple)):
            if device_nos and all(len(str(x)) == 1 for x in device_nos):
                _joined = ''.join(str(x) for x in device_nos)
                device_nos = [s for s in _dev_re.split(r'[^\\dCcMm]+', _joined) if _dev_re.fullmatch(r'[0-9CcMm]{5,14}', s)]
            else:
                device_nos = [str(x) for x in device_nos if x]
        else:
            device_nos = []
"""

CLOUD_GUARD = """                            import re as _dev_re
                            _raw_devs = row.get('device_nos') or []
                            _incoming_bad = isinstance(_raw_devs, list) and len(_raw_devs) > 0 and all(len(str(x)) == 1 for x in _raw_devs)
                            if isinstance(_raw_devs, str):
                                _devs = [s for s in _dev_re.split(r'[^\\dCcMm]+', _raw_devs) if s]
                            elif _incoming_bad:
                                _joined = ''.join(str(x) for x in _raw_devs)
                                _devs = [s for s in _dev_re.split(r'[^\\dCcMm]+', _joined) if _dev_re.fullmatch(r'[0-9CcMm]{5,14}', s)]
                            elif isinstance(_raw_devs, (list, tuple)):
                                _devs = [str(x) for x in _raw_devs if x and len(str(x)) > 1]
                            else:
                                _devs = []
                            if _incoming_bad and existing is not None:
                                try:
                                    _local = json.loads(existing['device_nos'] or '[]')
                                except Exception:
                                    _local = []
                                if _local and not (len(_local) > 0 and all(len(str(x)) == 1 for x in _local)):
                                    continue
                            if existing is not None:
                                _local_status = str(existing['status'] or '')
                                _incoming_status = str(row.get('status') or CUSTOMER_PENDING)
                                if _local_status == CUSTOMER_INVALID and _incoming_status == CUSTOMER_FAILED:
                                    continue
"""


def main():
    data = open(EXE, 'rb').read()
    cp, pkg_start, pkg_len, toc_off, toc_len, pyver, pylib, entries = v4.parse_exe(data)
    pe = next(e for e in entries if e['name'] == 'PYZ.pyz')
    pyz = data[pkg_start + pe['off']:pkg_start + pe['off'] + pe['clen']]
    magic4 = pyz[4:8]
    tp = struct.unpack('!i', pyz[8:12])[0]
    toc = marshal.loads(pyz[tp:])
    toc_dict = dict(toc)

    typ, mp, ml = toc_dict[MOD]
    raw = zlib.decompress(pyz[mp:mp + ml])
    header = raw[:16] if raw[:4] == bytes.fromhex('cb0d0d0a') else b''
    co = marshal.loads(raw[len(header):])

    src = open(SRC, encoding='utf-8').read()
    modified = {}

    # 1. upsert_customer
    f_up = v4.extract_func(src, 'upsert_customer')
    if 'now = _now_seconds()' not in f_up:
        raise SystemExit('upsert_customer 锚点未找到')
    f_up2 = f_up.replace('        now = _now_seconds()\n', NORMALIZE_CORE + '        now = _now_seconds()\n', 1)
    co_up = v4.compile_func(f_up2, 'upsert_customer', {})
    co2 = v4.replace_code(co, 'upsert_customer', co_up)
    print('upsert_customer 替换完成')

    # 2. apply_cloud_state
    f_ap = v4.extract_func(src, 'apply_cloud_state')
    old_sel = "existing = connection.execute('SELECT last_processed_at, first_seen_at FROM auto_customers WHERE openid = ? AND app_id = ?', (openid, app_id)).fetchone()"
    new_sel = "existing = connection.execute('SELECT last_processed_at, first_seen_at, device_nos, status FROM auto_customers WHERE openid = ? AND app_id = ?', (openid, app_id)).fetchone()"
    if old_sel not in f_ap:
        raise SystemExit('apply_cloud_state SELECT 锚点未找到')
    f_ap2 = f_ap.replace(old_sel, new_sel, 1)
    anchor = "                            first_seen = int(row.get('first_seen_at') or 0) or _now_seconds()"
    if anchor not in f_ap2:
        raise SystemExit('apply_cloud_state first_seen 锚点未找到')
    f_ap2 = f_ap2.replace(anchor, CLOUD_GUARD + anchor, 1)
    old_dump = "json.dumps(row.get('device_nos') or [], ensure_ascii=False)"
    if old_dump not in f_ap2:
        raise SystemExit('apply_cloud_state json.dumps 锚点未找到')
    f_ap2 = f_ap2.replace(old_dump, "json.dumps(_devs, ensure_ascii=False)", 1)
    # 修复 PyLingual 反编译遗漏：auto_claims INSERT 有 10 个 ?，反编译只给 7 个参数
    old_claims = "(str(row['order_no']), str(row.get('openid') or ''), str(row.get('app_id') or ''), json.dumps(row.get('basis') or 'listed'), str(row.get('review_state') or 'listed'), int(row.get('created_at') or _now_seconds()), _now_seconds())"
    new_claims = "(str(row['order_no']), str(row.get('openid') or ''), str(row.get('app_id') or ''), str(row.get('device_no') or ''), json.dumps(row.get('basis') or 'listed'), str(row.get('anchor_msg_id') or ''), int(row.get('anchor_delta_ms') or 0), str(row.get('review_state') or 'listed'), int(row.get('created_at') or _now_seconds()), _now_seconds())"
    if old_claims not in f_ap2:
        raise SystemExit('apply_cloud_state auto_claims 参数锚点未找到')
    f_ap2 = f_ap2.replace(old_claims, new_claims, 1)
    # 修复 PyLingual 反编译遗漏：auto_commission_rows INSERT 有 9 个 ?，反编译只给 8 个参数（漏 wx_order_date）
    old_comm = "(str(row.get('month') or ''), str(row['wx_order_number']), str(row.get('vcode') or ''), outcome, str(row.get('run_id') or ''), int(row.get('decided_at') or 0), now, now)"
    new_comm = "(str(row.get('month') or ''), str(row['wx_order_number']), str(row.get('vcode') or ''), str(row.get('wx_order_date') or ''), outcome, str(row.get('run_id') or ''), int(row.get('decided_at') or 0), now, now)"
    if old_comm not in f_ap2:
        raise SystemExit('apply_cloud_state auto_commission_rows 参数锚点未找到')
    f_ap2 = f_ap2.replace(old_comm, new_comm, 1)
    # 静态自检：所有 connection.execute 的 SQL 占位符数 == 参数个数
    import ast
    import textwrap
    tree = ast.parse(textwrap.dedent(f_ap2))
    checked = 0
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == 'execute' and len(node.args) >= 2:
            sql = node.args[0]
            if isinstance(sql, ast.Constant) and isinstance(sql.value, str) and '?' in sql.value:
                n_q = sql.value.count('?')
                args = node.args[1]
                n_a = len(args.elts) if isinstance(args, ast.Tuple) else -1
                checked += 1
                if n_a != n_q:
                    raise SystemExit('SQL 参数数不匹配: ?=%d args=%d SQL=%s' % (n_q, n_a, sql.value[:90]))
    print('SQL 参数静态自检通过, 检查 %d 条' % checked)
    co_ap = v4.compile_func(f_ap2, 'apply_cloud_state', {})
    co2 = v4.replace_code(co2, 'apply_cloud_state', co_ap)
    print('apply_cloud_state 替换完成')

    # 验证关键 SQL/名字保留
    orig_ap = v4.find_code(co, 'apply_cloud_state')
    new_ap = v4.find_code(co2, 'apply_cloud_state')
    for k in ['INSERT INTO auto_customers', 'auto_claims', 'auto_device_queries', 'auto_commission_rows']:
        ok = any(k in str(c) for c in new_ap.co_consts)
        print('  apply_cloud_state 保留', k[:28], ok)
        if not ok: raise SystemExit('apply_cloud_state 丢失关键 SQL: ' + k)
    print('  原 co_names 覆盖:', set(orig_ap.co_names) <= set(new_ap.co_names))
    print('  _dev_re in varnames:', '_dev_re' in new_ap.co_varnames, '_devs in varnames:', '_devs' in new_ap.co_varnames)

    new_comp = zlib.compress(header + marshal.dumps(co2), 9)
    body = bytearray(b'\0' * 5)
    pos = 17
    new_toc = []
    for name, (t, p, l) in toc:
        comp = new_comp if name == MOD else pyz[p:p + l]
        new_toc.append((name, (t, pos, len(comp))))
        body.extend(comp); pos += len(comp)
    new_pyz = b'PYZ\0' + magic4 + struct.pack('!i', pos) + bytes(body) + marshal.dumps(new_toc)

    out = bytearray()
    nes = []
    for e in entries:
        if e['name'] == 'PYZ.pyz':
            off = len(out); clen = len(new_pyz)
            out.extend(new_pyz)
            nes.append({**e, 'off': off, 'clen': clen, 'ulen': len(new_pyz)})
        else:
            off = len(out)
            blob = data[pkg_start + e['off']:pkg_start + e['off'] + e['clen']]
            out.extend(blob)
            nes.append({**e, 'off': off})
        pad = (-len(out)) % 16
        out.extend(b'\0' * pad)
    def align(n): return (n + 15) & ~15
    to = len(out); tb = bytearray()
    for e in nes:
        nm = e['name'].encode() + b'\0'; es = align(struct.calcsize('!iIIIBc') + len(nm))
        en = struct.pack('!iIIIBc', es, e['off'], e['clen'], e['ulen'], e['cflag'], e['type']) + nm
        en += b'\0' * (es - len(en)); tb.extend(en)
    out.extend(tb)
    cookie = v4.MAGIC + struct.pack('!IIii64s', len(out) + 88, to, len(tb), pyver, pylib)
    out.extend(cookie)
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    write_output(OUT, bytes(data[:pkg_start]) + bytes(out))
    print('写出', OUT, os.path.getsize(OUT))

    d2 = open(OUT, 'rb').read()
    cp2, ps2, _, _, _, _, _, en2 = v4.parse_exe(d2)
    p2 = next(e for e in en2 if e['name'] == 'PYZ.pyz')
    pz2 = d2[ps2 + p2['off']:ps2 + p2['off'] + p2['clen']]
    t2 = struct.unpack('!i', pz2[8:12])[0]
    toc2 = dict(marshal.loads(pz2[t2:]))
    print('PYZ magic4', pz2[4:8])
    print('DONE')


if __name__ == '__main__':
    main()
