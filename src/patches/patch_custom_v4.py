# -*- coding: utf-8 -*-
"""自定义订单全链路 v4：函数级替换（只换要改的函数，其余保留原字节码）。

基于 v3 exe。策略：
- 对每个模块：从原 PYZ 取原始 module code object
- 只替换需要改的函数的 code object（用新编译的函数 code）
- 新增函数：追加到模块 code 的 co_consts + 在模块末尾拼 STORE_NAME 指令
- 这样不会破坏反编译失败的函数（它们保持原始字节码）

改动：
1. custom_bridge 新模块：查单/提交体/升档判定（整模块新建，无原 code）
2. base.__init__: 加 self._source（函数级替换）
3. leak_flow.start_leak: 设 self._source（函数级替换）
4. leak_flow._judge_leak: 查单分支（函数级替换）
5. submit._submit_claim: 提交体分支（函数级替换，用新源码编译）
6. evidence._on_prepare_evidence: custom 不要求 card（函数级替换）
"""
import struct, marshal, zlib, os, types, dis

SRC_DIR = r"D:\pylingual_out"
EXE = r"D:/pyrt_rebuild/zhima-pyrt-custom-v3.exe"
OUT = r"D:/pyrt_rebuild/zhima-pyrt-custom-v4.exe"
MAGIC = b"MEI\014\013\012\013\016"

# ---------- 新模块 custom_bridge ----------
CUSTOM_BRIDGE = '''# -*- coding: utf-8 -*-
"""自定义收款桥接：查单/提交体/升档判定，独立于普通订单链路。"""
import json
import urllib.parse
from typing import Any, Callable
from . import claim_screen, claim_verify
from .. import erp

def _log_silent(_message):
    return

def fetch_custom_orders(device_no: str, log: Callable[[str], None]=_log_silent) -> list:
    """自定义收款订单：origin-query + queryType=promotion_custom_collection（图2「查询自定义收款」）。"""
    payload = json.dumps({'keyword': device_no, 'page': 1, 'pageSize': 15,
                          'queryType': 'promotion_custom_collection'}).encode('utf-8')
    response = claim_screen._erp_json(f'{erp.ERP_BASE_URL}/api/origin-query', method='POST', payload=payload, log=log)
    task_id = str(response.get('taskId') or '')
    result = claim_screen.poll_origin_result(task_id, log=log) if task_id else response
    items = [item for item in claim_screen._items_of(result) if isinstance(item, dict)]
    log(f'自定义收款订单（ERP 回报）: {device_no} → {len(items)} 单')
    claim_screen.merge_registration_facts(items, log=log)
    return items

def match_order(item: dict, order_no: str) -> bool:
    """订单号匹配：orderNo 或 merchantOrderNo 命中即可。"""
    return (str(item.get('orderNo') or '') == order_no or
            str(item.get('merchantOrderNo') or '') == order_no)

def infer_recharge_type(messages: list) -> str:
    """升档/续费：聊天含「补差升级」=升档，「订购套餐」=续费。"""
    for m in messages or []:
        text = str(m.get('content') or m.get('text') or '')
        if '补差升级' in text:
            return '升档'
        if '订购套餐' in text:
            return '续费'
    return '续费'

def build_submit_order(item: dict, device_no: str, order_no: str) -> dict:
    """自定义收款提交体 25 字段：直接映射售后返回，不查普通订单卡实体。"""
    def t(v): return '' if v is None else str(v)
    def n(v):
        try: return float(v)
        except (TypeError, ValueError): return 0
    return {
        'deviceNo': t(item.get('deviceNo') or device_no),
        'orderNo': t(order_no),
        'merchantOrderNo': t(item.get('merchantOrderNo') or order_no),
        'customerName': t(item.get('customerName') or ''),
        'productName': t(item.get('productName') or ''),
        'rechargeType': t(item.get('rechargeType') or ''),
        'vipPrice': n(item.get('vipPrice')),
        'servicePrice': n(item.get('servicePrice')),
        'orderAmount': n(item.get('orderAmount')),
        'orderStatus': t(item.get('orderStatus') or ''),
        'payMethod': t(item.get('payMethod') or ''),
        'billType': t(item.get('billType') or ''),
        'billTypeText': t(item.get('billTypeText') or ''),
        'ownerStaffName': t(item.get('ownerStaffName') or ''),
        'paidAt': t(item.get('paidAt') or ''),
        'isRefunded': t(item.get('isRefunded') or ''),
        'refundStatus': item.get('refundStatus'),
        'sourceChannel': t(item.get('sourceChannel') or ''),
        'sourceType': t(item.get('sourceType') or ''),
        'sourceLabel': t(item.get('sourceLabel') or '自定义收款'),
        'agentName': t(item.get('agentName') or ''),
        'carrierName': t(item.get('carrierName') or ''),
        'supplierName': t(item.get('supplierName') or ''),
        'cardLabel': t(item.get('cardLabel') or ''),
        'cardBatch': t(item.get('cardBatch') or ''),
    }

def build_payload(item: dict, device_no: str, order_no: str, screenshot: str,
                  recharge_type: str, performance_mode: str) -> dict:
    """完整提交体：复用 claim_manual.assemble_submit_payload 的 action/operator/record/files 形状。"""
    from . import claim_manual
    order = build_submit_order(item, device_no, order_no)
    payload = claim_manual.assemble_submit_payload(order, order_no, screenshot, performance_mode)
    # 售后要求：customCollectionRechargeType 在 payload 顶层（与 order/record/files 同级）
    payload['customCollectionRechargeType'] = recharge_type
    return payload
'''

# 新函数源码：用于替换现有函数（从反编译源码提取并改）
NEW_BASE_INIT = '''    def __init__(self, store: claim_store.ClaimAutomationStore, log: Optional[Callable[[str], None]]=None) -> None:
        self._store = store
        self._log = log or (lambda _message: None)
        self._lock = threading.RLock()
        self.run_id = None
        self.mode = constants.MODE_REGISTER
        self._source = 'commission'
        self.limit = constants.LIMIT_UNLIMITED
        self.staff_id = ''
        self._finished = False
        self._force_refresh = False
        self._last_heartbeat = 0.0
        self._cloud_lock_held = False
        self._terminal_status = None
        self._failure = ''
        self._stop_requested = threading.Event()
        self._stop_reason = ''
        self._collect_rounds = 0
        self._collect_needed = 0
        self._collecting = False
        self._batch_index = 1
        self._batch_target = 0
        self._batch_collected = 0
        self._batch_handled_base = 0
        self._collected_total = 0
        self._stop_batching = True
        self._resume_from = ''
        self._resume_handled = 0
        self._last_tick_at = 0.0
        self._pending_screen = []
        self._pending_annotate = []
        self._awaiting_messages = []
        self._star_queue = []
        self._evidence_queue = []
        self._current_evidence = None
        self._submit_queue = []
        self._search_tasks = []
        self._leak_pending = []
        self._leak_queue = []
        self._leak_screen_attempts = 0
        self._leak_stats = {}
        self._leak_month = ''
        self._recheck_scope = ''
        self._chat_open_key = None
        self._current = None
        self._current_customer = None
        self._current_stage = ''
        self._current_since_ms = None
        self._issued_at = 0.0
        self._seq = 0
        self._stats = {}
        self._customers = {}
'''

# 从反编译源码提取函数源码的辅助
def extract_func(src, name):
    lines = src.splitlines(keepends=True)
    start = None
    for i, l in enumerate(lines):
        if l.strip().startswith('def ' + name + '('):
            start = i
            break
    if start is None:
        raise SystemExit('找不到函数 ' + name)
    # 从 def 起，直到下一个同缩进或更低的 def/class
    indent = len(lines[start]) - len(lines[start].lstrip())
    out = [lines[start]]
    for j in range(start+1, len(lines)):
        l = lines[j]
        if not l.strip():
            out.append(l); continue
        cur = len(l) - len(l.lstrip())
        if cur <= indent and (l.strip().startswith('def ') or l.strip().startswith('class ') or l.strip().startswith('@')):
            break
        out.append(l)
    return ''.join(out)


def find_code(co, name):
    """递归找函数 code object。"""
    stack = [co]
    while stack:
        cur = stack.pop()
        for k in cur.co_consts:
            if isinstance(k, types.CodeType):
                if k.co_name == name:
                    return k
                stack.append(k)
    return None


def replace_code(co, old_name, new_code):
    """递归替换函数 code object。"""
    new_consts = []
    for k in co.co_consts:
        if isinstance(k, types.CodeType):
            if k.co_name == old_name:
                new_consts.append(new_code)
            else:
                new_consts.append(replace_code(k, old_name, new_code))
        else:
            new_consts.append(k)
    return co.replace(co_consts=tuple(new_consts))


def compile_func(src, name, ns=None):
    import textwrap
    from types import SimpleNamespace
    ns = ns or {}
    # 默认参数值在定义时求值，用万能占位对象提供任意属性
    class _Any:
        def __getattr__(self, k): return 0
        def __call__(self, *a, **kw): return self
    for k in ['constants', 'claim_store', 'claim_verify', 'claim_screen', 'erp', 'upstream_metrics',
              'claim_manual', 'custom_bridge', 'ClaimRunError', 'QichengSessionExpired', 'QichengError',
              'Optional', 'Callable', 'Any', 'datetime', 'time', 'json', 'threading', 'urllib']:
        ns.setdefault(k, _Any())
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
    # 读反编译源码
    srcs = {}
    for n in ['base', 'leak_flow', 'submit', 'evidence', 'claim_leak']:
        srcs[n] = open(os.path.join(SRC_DIR, 'decompiled_%s.py' % n), encoding='utf-8').read()

    # 准备打开 exe / PYZ
    data = bytearray(open(EXE, 'rb').read())
    cp, pkg_start, pkg_len, toc_off, toc_len, pyver, pylib, entries = parse_exe(data)
    pe = next(e for e in entries if e['name'] == 'PYZ.pyz')
    pyz_off = pkg_start + pe['off']
    pyz = bytes(data[pyz_off:pyz_off+pe['clen']])
    magic4 = pyz[4:8]
    tp = struct.unpack('!i', pyz[8:12])[0]
    toc = list(marshal.loads(pyz[tp:]))
    toc_dict = dict(toc)

    def get_orig_code(mod):
        typ, mp, ml = toc_dict[mod]
        raw = zlib.decompress(pyz[mp:mp+ml])
        header = raw[:16] if raw[:4] == bytes.fromhex('cb0d0d0a') else b''
        return header, marshal.loads(raw[len(header):])

    modified = {}

    # --- 新模块 custom_bridge ---
    cb_co = compile(CUSTOM_BRIDGE, 'custom_bridge.py', 'exec')
    modified['api_server.claim.custom_bridge'] = (b'', cb_co)
    print('新模块 custom_bridge 编译完成')

    # --- base: __init__ 替换 ---
    h, co = get_orig_code('api_server.claim.runner.base')
    new_init = compile_func(NEW_BASE_INIT, '__init__')
    co2 = replace_code(co, '__init__', new_init)
    modified['api_server.claim.runner.base'] = (h, co2)
    print('base.__init__ 替换')

    # --- leak_flow: start_leak + _judge_leak 替换 ---
    h, co = get_orig_code('api_server.claim.runner.leak_flow')
    lf = srcs['leak_flow']
    # start_leak: 加 self._source
    fs = extract_func(lf, 'start_leak')
    # v4 基于 v3 exe，但源码是原始反编译版，必须补回 v3 的 source 参数签名
    old_sig = "    def start_leak(self, limit: int=constants.LIMIT_UNLIMITED) -> str:"
    new_sig = "    def start_leak(self, limit: int=constants.LIMIT_UNLIMITED, source: str='commission') -> str:"
    if old_sig in fs:
        fs = fs.replace(old_sig, new_sig, 1)
        print('  start_leak 补 source 签名')
    fs2 = fs.replace('                self._sync_pull()',
                     "                self._source = source\n                self._sync_pull()", 1)
    if fs2 == fs: raise SystemExit('start_leak 注入失败')
    # run.filters 也要带 source（v3 口径）
    fs2 = fs2.replace("{'source': 'commission', 'month': month", "{'source': source, 'month': month", 1)
    # 关键：把 source 传给 fetch_commission_rows，否则来源阶段仍拉佣金明细
    fs2 = fs2.replace("fetched = claim_leak.fetch_commission_rows(staff_name, log=self._log)",
                      "fetched = claim_leak.fetch_commission_rows(staff_name, log=self._log, source=source)", 1)
    if 'fetch_commission_rows(staff_name, log=self._log, source=source)' not in fs2:
        raise SystemExit('start_leak 传 source 给 fetch 失败')
    # _judge_leak: 查单分支 + 匹配
    fj = extract_func(lf, '_judge_leak')
    fj2 = fj.replace(
        "                            orders = claim_screen.fetch_orders(item.device_no, log=self._log)",
        "                            from .. import custom_bridge\n"
        "                            if getattr(self, '_source', 'commission') == 'custom':\n"
        "                                orders = custom_bridge.fetch_custom_orders(item.device_no, log=self._log)\n"
        "                            else:\n"
        "                                orders = claim_screen.fetch_orders(item.device_no, log=self._log)", 1)
    if fj2 == fj: raise SystemExit('_judge_leak 查单注入失败')
    fj2 = fj2.replace(
        "                        fact = next((order for order in orders if str(order.get('orderNo') or '') == item.order_no), None)",
        "                        from .. import custom_bridge\n"
        "                        if getattr(self, '_source', 'commission') == 'custom':\n"
        "                            fact = next((o for o in orders if custom_bridge.match_order(o, item.order_no)), None)\n"
        "                        else:\n"
        "                            fact = next((order for order in orders if str(order.get('orderNo') or '') == item.order_no), None)", 1)
    if 'custom_bridge.match_order' not in fj2: raise SystemExit('_judge_leak 匹配注入失败')
    ns = {'claim_screen': None, 'claim_verify': None, 'claim_store': None, 'constants': None,
          'ClaimRunError': Exception, 'upstream_metrics': None, 'erp': None, 'custom_bridge': None}
    # 用模块级命名空间编译（需要所有名字可用，但只取 code object，不执行函数体）
    new_start = compile_func(fs2, 'start_leak', {})
    new_judge = compile_func(fj2, '_judge_leak', {})
    co2 = replace_code(co, 'start_leak', new_start)
    co2 = replace_code(co2, '_judge_leak', new_judge)
    modified['api_server.claim.runner.leak_flow'] = (h, co2)
    print('leak_flow 替换')

    # --- evidence: _on_prepare_evidence 替换 ---
    h, co = get_orig_code('api_server.claim.runner.evidence')
    ev = srcs['evidence']
    fe = extract_func(ev, '_on_prepare_evidence')
    fe2 = fe.replace(
        "            if not ok or not anchor_visible or (not card_expanded):",
        "            source = str(getattr(self, '_source', 'commission'))\n"
        "            if not ok or not anchor_visible or ((source != 'custom') and not card_expanded):", 1)
    if fe2 == fe: raise SystemExit('evidence 注入失败')
    new_prepare = compile_func(fe2, '_on_prepare_evidence', {})
    co2 = replace_code(co, '_on_prepare_evidence', new_prepare)
    modified['api_server.claim.runner.evidence'] = (h, co2)
    print('evidence 替换')

    # --- submit: _submit_claim 替换（提交体分支）---
    h, co = get_orig_code('api_server.claim.runner.submit')
    sb = srcs['submit']
    fsub = extract_func(sb, '_submit_claim')
    old_submit = ("                data_url = self._store.evidence_data_url(order_no)\n"
                  "                if not data_url:\n"
                  "                    raise LookupError('证据图读取失败（文件不在或不可读）')\n"
                  "                else:\n"
                  "                    payload = claim_manual.build_automation_payload(screen, order_no, data_url, log=self._log, performance_mode=mode)")
    new_submit = ("                data_url = self._store.evidence_data_url(order_no)\n"
                  "                if not data_url:\n"
                  "                    raise LookupError('证据图读取失败（文件不在或不可读）')\n"
                  "                elif getattr(self, '_source', 'commission') == 'custom':\n"
                  "                    from .. import custom_bridge\n"
                  "                    custom_orders = custom_bridge.fetch_custom_orders(device_no, log=self._log)\n"
                  "                    citem = next((o for o in custom_orders if custom_bridge.match_order(o, order_no)), None)\n"
                  "                    if citem is None:\n"
                  "                        raise LookupError(f'自定义收款订单 {order_no} 在售后查不到')\n"
                  "                    rtype = custom_bridge.infer_recharge_type((row.get('facts') or {}).get('messages') or [])\n"
                  "                    payload = custom_bridge.build_payload(citem, device_no, order_no, data_url, rtype, mode)\n"
                  "                else:\n"
                  "                    payload = claim_manual.build_automation_payload(screen, order_no, data_url, log=self._log, performance_mode=mode)")
    fsub2 = fsub.replace(old_submit, new_submit, 1)
    if fsub2 == fsub: raise SystemExit('submit._submit_claim 注入失败')
    new_submit_code = compile_func(fsub2, '_submit_claim', {})
    co2 = replace_code(co, '_submit_claim', new_submit_code)
    modified['api_server.claim.runner.submit'] = (h, co2)
    print('submit 替换')

    # 重建 PYZ
    new_blobs = {}
    for mod, (h, c) in modified.items():
        new_blobs[mod] = zlib.compress(h + marshal.dumps(c), 9)

    body = bytearray(b'\0' * 5)
    pos = 17
    new_toc = []
    for name, (t, p, l) in toc:
        if name in new_blobs:
            comp = new_blobs[name]
            new_toc.append((name, (t, pos, len(comp))))
            body.extend(comp); pos += len(comp)
        else:
            comp = pyz[p:p+l]
            new_toc.append((name, (t, pos, len(comp))))
            body.extend(comp); pos += len(comp)
    # 追加新模块
    for name, (h, c) in modified.items():
        if name not in toc_dict:
            comp = new_blobs[name]
            new_toc.append((name, (0, pos, len(comp))))
            body.extend(comp); pos += len(comp)
            print('追加新模块', name)
    new_pyz = b'PYZ\0' + magic4 + struct.pack('!i', pos) + bytes(body) + marshal.dumps(new_toc)

    out = bytearray()
    nes = []
    for e in entries:
        if e['name'] == 'PYZ.pyz':
            comp, cf = new_pyz, 0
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
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    open(OUT,'wb').write(bytes(data[:pkg_start])+bytes(out))
    print("写出", OUT, os.path.getsize(OUT))

    # 验证
    d2 = open(OUT,'rb').read()
    cp2, ps2, _, _, _, _, _, en2 = parse_exe(d2)
    pz2 = d2[ps2+next(e for e in en2 if e['name']=='PYZ.pyz')['off']:ps2+next(e for e in en2 if e['name']=='PYZ.pyz')['off']+next(e for e in en2 if e['name']=='PYZ.pyz')['clen']]
    t2 = struct.unpack('!i', pz2[8:12])[0]
    toc2 = dict(marshal.loads(pz2[t2:]))
    for mod, fn in [('api_server.claim.custom_bridge','fetch_custom_orders'),
                    ('api_server.claim.custom_bridge','build_payload'),
                    ('api_server.claim.runner.base','__init__'),
                    ('api_server.claim.runner.leak_flow','start_leak'),
                    ('api_server.claim.runner.leak_flow','_judge_leak'),
                    ('api_server.claim.runner.submit','_submit_claim'),
                    ('api_server.claim.runner.evidence','_on_prepare_evidence')]:
        if mod not in toc2:
            print('验证', mod, fn, '-> MODULE_MISS'); continue
        typ,mp,ml = toc2[mod]
        r = zlib.decompress(pz2[mp:mp+ml])
        c = marshal.loads(r[16:] if r[:4]==bytes.fromhex('cb0d0d0a') else r)
        f = find_code(c, fn)
        print('验证', mod.split('.')[-1], fn, '->', 'OK' if f else 'MISS')
    print('DONE')


if __name__ == '__main__':
    main()
