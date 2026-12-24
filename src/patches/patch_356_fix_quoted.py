# -*- coding: utf-8 -*-
"""1.1.356: 1.1.355 + strip quoted text, drop noun-only plan page phrases, expand explanatory negatives.

Base: D:/upgrade_343/out/zhima-pyrt-352.exe  (md5 5eedc332c0153c22807301519d9f61e5)
Out : D:/upgrade_343/out/zhima-pyrt-354.exe
"""
import os
import sys
import struct
import marshal
import zlib
import hashlib
import textwrap

PKG = r'D:/2026-12-25-05-20-26/业绩自动化-1.1.353-任务交付包'
for p in (PKG, os.path.join(PKG, 'tests'), os.path.join(PKG, 'src', 'patches')):
    if p not in sys.path:
        sys.path.insert(0, p)

from pyrt_patch_core import parse_exe, find_code, replace_code
import patch_custom_v5 as v5
import patch_guide_v13 as v13

SRC_EXE = r'D:/upgrade_343/out/zhima-pyrt-352.exe'
OUT_EXE = r'D:/upgrade_343/out/zhima-pyrt-356.exe'
VERDICT_SRC = r'D:/pylingual_out/decomp_v12/decompiled_v12_verdict.py'
MOD_VERDICT = 'api_server.claim.runner.verdict'
MOD_VERIFY = 'api_server.claim.claim_verify'
MAGIC = b"MEI\014\013\012\013\016"


def compile_func(src, name):
    wrapped = 'from __future__ import annotations\n' + textwrap.dedent(src)
    ns = {}
    exec(compile(wrapped, '<patch>', 'exec'), ns)
    return ns[name].__code__


# ---------- 1. dva._record_verdict ----------
NEG_OLD = "['退款', '电池购买链接', '请问一下你现在有在用什么套餐']"
NEG_NEW = ("['退款', '电池购买链接', '请问一下你现在有在用什么套餐', "
           "'按天计算', '不是1号到30号', '流量清零', '清零不累计', "
           "'可以看到剩余流量', '查看剩余流量', '查询剩余流量', '剩余流量和时长', "
           "'网络设置', '切卡', '操作视频', '验证一下', '退回费用', '核算退回', '支付凭证', '上网手机号验证', '安全验证', '手机号验证', '恢复正常']")

POS_NEW = ("_pos = ('重新订购套餐', '重新订购设备套餐', '重新订购', '订购套餐', '订购设备套餐', "
           "'订购新的套餐', '订购新套餐', '续费', '复机', "
           "'催充值', '请充值', '请及时充值', '充值即可', '充值后', '支付链接', 'billNo=zb', 'pay.html', "
           "'jump_billz', '款项说明', '扫码下单', '去支付宝扫码', '扫码支付', '扫码充值', '二维码进行订购', '扫码进行订购', '扫码订购', '扫描二维码订购', '扫二维码订购', '二维码订购', '进行订购即可', '订购即可')")

COMBO_OLD = "if any((x in c for x in ['订购', '续费', '充值', '再买', '下单', '扫码', '二维码', '套餐界面'])):"
COMBO_NEW = ("if any((x in c for x in ['重新订购', '订购套餐', '订购即可', '进行订购', '续费', "
             "'充值', '再买', '下单', '扫码订购', '扫码充值', '扫码支付'])):")

HIT_LINE = "                    _hit = next((m for m in _cands if _is_confirmed_guide(m)), None)"
EXPLANATORY_DEF = (
    "                    def _is_explanatory(m):\n"
    "                        c = str(m.get('content') or '')\n"
    "                        _neg = ('按天计算', '不是1号到30号', '流量清零', '清零不累计',\n"
    "                                '可以看到剩余流量', '查看剩余流量', '查询剩余流量', '剩余流量和时长',\n"
    "                                '网络设置', '切卡', '操作视频', '验证一下', '退回费用', '核算退回', '支付凭证', '上网手机号验证', '安全验证', '手机号验证', '恢复正常')\n"
    "                        return bool(c) and any((x in c for x in _neg))\n"
    + HIT_LINE
)

BRANCH_OLD = (
    "                    else:\n"
    "                        outcome = jev.judge_guidance(list(verdict.get('guide_candidates') or []))"
)
BRANCH_NEW = (
    "                    elif _cands and all((_is_explanatory(m) for m in _cands)):\n"
    "                        verdict['eligible'] = False\n"
    "                        verdict['guidance_required'] = False\n"
    "                        reason = claim_verify.REASON_INVALID_NO_GUIDANCE\n"
    "                        verdict['reason'] = reason\n"
    "                        detail['guidance'] = {'available': True, 'guided': False, 'probability': 0.0, 'msg_id': '', 'error': 'deterministic_non_guide'}\n"
    "                    else:\n"
    "                        outcome = jev.judge_guidance(list(verdict.get('guide_candidates') or []))"
)

# ---------- 2. claim_verify._judge_claimability ----------
JUDGE_FN = r'''
def _judge_claimability(verdict, staff_msgs, order_ms, distance):
    """1.1.354: text-message-first anchor; all other eligibility rules unchanged."""
    import datetime
    resp_stamps = []
    for m in staff_msgs:
        s = message_time_ms(m)
        if s is None or s > order_ms:
            continue
        resp_stamps.append(s)
    if resp_stamps:
        last_resp = max(resp_stamps)
        last_dt = datetime.datetime.fromtimestamp(last_resp / 1000)
        deadline = datetime.datetime(last_dt.year, last_dt.month, last_dt.day, 23, 59, 59) + datetime.timedelta(days=1)
        deadline_ms = int(deadline.timestamp() * 1000)
        if order_ms > deadline_ms:
            verdict['eligible'] = False
            verdict['reason'] = REASON_INVALID_NO_GUIDANCE
            verdict['nearest_staff_distance_ms'] = distance
            return None
    in_window = messages_in_window(staff_msgs, order_ms)
    messages_after = [m for m in staff_msgs if (message_time_ms(m) or 0) > order_ms]
    verdict['after_order_message_count'] = len(messages_after)
    same_day = [m for m in in_window if same_local_day(message_time_ms(m) or 0, order_ms)]
    verdict['window_message_count'] = len(in_window)
    verdict['guide_candidates'] = guide_candidates(in_window)
    anchor = _nearest(in_window, order_ms)
    if anchor is None:
        if messages_after:
            verdict['reason'] = REASON_INVALID_AFTER_ORDER
            verdict['star_action'] = 'remove'
            if distance is not None:
                verdict['nearest_staff_distance_ms'] = distance
            return None
        verdict['reason'] = REASON_NO_STAFF_MESSAGE
        if distance is not None:
            verdict['nearest_staff_distance_ms'] = distance
        return None
    anchor_msg, anchor_delta = anchor

    def _is_text_anchor(m):
        c = str(message_content(m) or '').strip()
        if len(c) < 2:
            return False
        if c.startswith('<'):
            return False
        if c.startswith('[') and c.endswith(']'):
            return False
        low = c.lower()
        if low.startswith('http://') or low.startswith('https://'):
            return False
        for bad in ('<img', '<voice', '<video', '<file', 'cdnurl', 'fileid'):
            if bad in low:
                return False
        return True

    text_anchor = _nearest([m for m in in_window if _is_text_anchor(m)], order_ms)
    if text_anchor is not None:
        anchor_msg, anchor_delta = text_anchor
    verdict['anchor_msg_id'] = message_id(anchor_msg)
    verdict['anchor_delta_ms'] = anchor_delta
    verdict['nearest_staff_distance_ms'] = distance
    if verdict.get('first_charge') == '1':
        verdict['eligible'] = True
        verdict['guidance_required'] = False
        verdict['reason'] = REASON_ELIGIBLE_FIRST_CHARGE
    elif same_day:
        verdict['eligible'] = True
        verdict['same_day_exception'] = True
        verdict['guidance_required'] = True
        verdict['reason'] = REASON_ELIGIBLE_SAME_DAY
    else:
        verdict['eligible'] = True
        verdict['guidance_required'] = True
        verdict['reason'] = REASON_ELIGIBLE
    return None
'''


def build_verdict_fn():
    src = open(VERDICT_SRC, encoding='utf-8').read()
    fn = v5.extract_func(src, '_record_verdict')
    # bring v12 source to current 352 wording (same edits as v13)
    fn = fn.replace(v13.OLD_POS, v13.NEW_POS, 1)
    fn = fn.replace(v13.OLD_COMBO, v13.NEW_COMBO, 1)
    assert v13.NEW_POS in fn and v13.NEW_COMBO in fn
    # 354 edits
    assert fn.count(NEG_OLD) == 1, ('NEG', fn.count(NEG_OLD))
    fn = fn.replace(NEG_OLD, NEG_NEW, 1)
    assert fn.count(v13.NEW_POS) == 1, ('POS', fn.count(v13.NEW_POS))
    fn = fn.replace(v13.NEW_POS, POS_NEW, 1)
    _sq_marker = "def _is_confirmed_guide(m):\n                        c = str(m.get('content') or '')\n"
    _sq_add = "def _is_confirmed_guide(m):\n                        c = str(m.get('content') or '')\n                        c2 = c\n                        for _q in (('“', '”'), ('「', '」'), ('‘', '’')):\n                            while _q[0] in c2:\n                                _a = c2.find(_q[0])\n                                _b = c2.find(_q[1], _a + 1)\n                                if _b < 0:\n                                    break\n                                c2 = c2[:_a] + c2[_b + 1:]\n                        c = c2\n"
    assert fn.count(_sq_marker) == 1, ('SQ', fn.count(_sq_marker))
    fn = fn.replace(_sq_marker, _sq_add, 1)
    assert fn.count(COMBO_OLD) == 1, ('COMBO', fn.count(COMBO_OLD))
    fn = fn.replace(COMBO_OLD, COMBO_NEW, 1)
    assert fn.count(HIT_LINE) == 1, ('HIT', fn.count(HIT_LINE))
    fn = fn.replace(HIT_LINE, EXPLANATORY_DEF, 1)
    assert fn.count(BRANCH_OLD) == 1, ('BRANCH', fn.count(BRANCH_OLD))
    fn = fn.replace(BRANCH_OLD, BRANCH_NEW, 1)
    return fn


def main():
    data = bytearray(open(SRC_EXE, 'rb').read())
    cp, pkg_start, pkg_len, toc_off, toc_len, pyver, pylib, entries = parse_exe(data)
    pe = next(e for e in entries if e['name'] == 'PYZ.pyz')
    pyz = bytes(data[pkg_start + pe['off']:pkg_start + pe['off'] + pe['clen']])
    magic4 = pyz[4:8]
    tp = struct.unpack('!i', pyz[8:12])[0]
    toc = list(marshal.loads(pyz[tp:]))
    toc_dict = dict(toc)

    modified = {}

    # ---- verdict._record_verdict ----
    t, mp, ml = toc_dict[MOD_VERDICT]
    raw = zlib.decompress(pyz[mp:mp + ml])
    hdr = raw[:16] if raw[:4] == bytes.fromhex('cb0d0d0a') else b''
    co = marshal.loads(raw[len(hdr):])
    fn_src = build_verdict_fn()
    new_fv = compile_func(fn_src, '_record_verdict')
    co_v = replace_code(co, '_record_verdict', new_fv)
    fv = find_code(co_v, '_record_verdict')
    assert fv is not None
    fig = find_code(fv, '_is_confirmed_guide')
    fis = find_code(fv, '_is_explanatory')
    assert fig is not None and fis is not None
    # verify nested consts
    neg_ok = any(isinstance(k, tuple) and '按天计算' in k for k in fig.co_consts)
    assert neg_ok, 'neg list not patched'
    assert any(isinstance(k, tuple) and '扫码订购' in k for k in fig.co_consts)
    modified[MOD_VERDICT] = (hdr, co_v)
    print('verdict._record_verdict patched')

    # ---- claim_verify._judge_claimability ----
    t2, mp2, ml2 = toc_dict[MOD_VERIFY]
    raw2 = zlib.decompress(pyz[mp2:mp2 + ml2])
    hdr2 = raw2[:16] if raw2[:4] == bytes.fromhex('cb0d0d0a') else b''
    co_verify = marshal.loads(raw2[len(hdr2):])
    new_judge = compile_func(JUDGE_FN, '_judge_claimability')
    co_verify2 = replace_code(co_verify, '_judge_claimability', new_judge)
    fj = find_code(co_verify2, '_judge_claimability')
    assert fj is not None and '_is_text_anchor' in [c.co_name for c in fj.co_consts if hasattr(c, 'co_name')]
    modified[MOD_VERIFY] = (hdr2, co_verify2)
    print('claim_verify._judge_claimability patched')

    new_blobs = {m: zlib.compress(h + marshal.dumps(c), 9) for m, (h, c) in modified.items()}

    body = bytearray(b'\0' * 5)
    pos = 17
    new_toc = []
    for name, (t, p, l) in toc:
        comp = new_blobs.get(name, pyz[p:p + l])
        new_toc.append((name, (t, pos, len(comp))))
        body.extend(comp)
        pos += len(comp)
    new_pyz = b'PYZ\0' + magic4 + struct.pack('!i', pos) + bytes(body) + marshal.dumps(new_toc)

    out = bytearray()
    nes = []
    for e in entries:
        if e['name'] == 'PYZ.pyz':
            comp, cf = new_pyz, 0
        else:
            comp = bytes(data[pkg_start + e['off']:pkg_start + e['off'] + e['clen']])
            cf = e['cflag']
        off = len(out)
        out.extend(comp)
        ne = dict(e)
        ne['off'] = off
        ne['clen'] = len(comp)
        ne['cflag'] = cf
        nes.append(ne)

    def align(n):
        return (n + 15) & ~15

    tb = bytearray()
    for e in nes:
        nm = e['name'].encode() + b'\0'
        es = align(struct.calcsize('!iIIIBc') + len(nm))
        en = struct.pack('!iIIIBc', es, e['off'], e['clen'], e['ulen'], e['cflag'], e['type']) + nm
        en += b'\0' * (es - len(en))
        tb.extend(en)
    to = len(out)
    out.extend(tb)
    cookie = MAGIC + struct.pack('!IIii64s', len(out) + 88, to, len(tb), pyver, pylib)
    out.extend(cookie)
    final = bytes(data[:pkg_start]) + bytes(out)
    os.makedirs(os.path.dirname(OUT_EXE), exist_ok=True)
    open(OUT_EXE, 'wb').write(final)
    md5 = hashlib.md5(final).hexdigest()
    print('wrote', OUT_EXE, len(final), 'md5', md5)

    # ---- verify rebuild ----
    d2 = open(OUT_EXE, 'rb').read()
    cp2, ps2, _, _, _, _, _, en2 = parse_exe(d2)
    pe2 = next(e for e in en2 if e['name'] == 'PYZ.pyz')
    pz2 = d2[ps2 + pe2['off']:ps2 + pe2['off'] + pe2['clen']]
    t2_ = struct.unpack('!i', pz2[8:12])[0]
    toc2 = dict(marshal.loads(pz2[t2_:]))
    for mod, fname in ((MOD_VERDICT, '_record_verdict'), (MOD_VERIFY, '_judge_claimability')):
        _, mp, ml = toc2[mod]
        r = zlib.decompress(pz2[mp:mp + ml])
        c = marshal.loads(r[16:] if r[:4] == bytes.fromhex('cb0d0d0a') else r)
        f = find_code(c, fname)
        print('verify', mod.split('.')[-1], fname, 'OK' if f else 'MISS')
    print('DONE')


if __name__ == '__main__':
    main()
