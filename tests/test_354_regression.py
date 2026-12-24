# -*- coding: utf-8 -*-
"""1.1.354 offline regression against the real compiled code objects."""
import os, sys, struct, marshal, zlib, types
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from pyrt_patch_core import parse_exe, find_code

EXE = sys.argv[1] if len(sys.argv) > 1 else r'D:/upgrade_343/out/zhima-pyrt-354.exe'


def load_modules(exe):
    data = open(exe, 'rb').read()
    cp, ps, pl, to, tl, pv, lib, entries = parse_exe(data)
    pe = next(e for e in entries if e['name'] == 'PYZ.pyz')
    pyz = data[ps + pe['off']:ps + pe['off'] + pe['clen']]
    toc = dict(marshal.loads(pyz[struct.unpack('!i', pyz[8:12])[0]:]))

    def get(mod):
        _, mp, ml = toc[mod]
        r = zlib.decompress(pyz[mp:mp + ml])
        return marshal.loads(r[16:] if r[:4] == bytes.fromhex('cb0d0d0a') else r)

    return get('api_server.claim.runner.verdict'), get('api_server.claim.claim_verify')


class CK:
    n = 0
    fail = []


def check(cond, msg):
    CK.n += 1
    if not cond:
        CK.fail.append(msg)


NEG_CASES = [
    ('9810444641', '亲亲，扫设备背面的码输入设备号进入套餐界面就可以看到剩余流量和时长呢。'),
    ('2533423296', '亲亲，套餐是按天计算的呢，比如您13号去订购的，可以用到下个12号的，不是1号到30号计算的，30天套餐到期流量清零不累计的哈~'),
]
POS_CASES = [
    ('9500405634', '这边查询到您的设备套餐到期了，亲亲重新订购套餐就可以使用了哈'),
    ('999500879678', '您设备套餐还没有到期  但是设备套餐使用完了导致停机 这种需要您重新订购设备套餐就可以使用了哈'),
    ('56443543', '套餐到期了亲扫描设备后方二维码进行订购即可'),
    ('3503498453', '您设备套餐还没有到期  但是设备套餐使用完了导致停机 这种需要您重新订购设备套餐就可以使用了哈'),
    ('8663423933', '款项说明\n订购200赠送50\n\n费用：200\n支付了以后请截图发我，支付链接：http://mobile.andwifi.com/kyhl-'),
    ('80623411', '给您退回未使用月份了哈，亲亲后续需要使用再自行扫二维码订购套餐就可以了'),
    ('8877', '亲亲，您的套餐快到期了，请及时充值以免影响使用'),
]


def test_guidance(co_verdict):
    fv = find_code(co_verdict, '_record_verdict')
    fg = find_code(fv, '_is_confirmed_guide')
    fe = find_code(fv, '_is_explanatory')
    check(fg is not None and fe is not None, 'nested matcher funcs missing')
    g = types.FunctionType(fg, {'str': str, 'any': any})
    e = types.FunctionType(fe, {'str': str, 'any': any, 'bool': bool})
    for name, text in NEG_CASES:
        m = {'content': text}
        check(g(m) is False, 'should NOT be guide: %s' % name)
        check(e(m) is True, 'should be explanatory: %s' % name)
    for name, text in POS_CASES:
        m = {'content': text}
        check(g(m) is True, 'should be guide: %s %s' % (name, text[:24]))


REASONS = {
    'REASON_INVALID_NO_GUIDANCE': 'invalid_no_guidance',
    'REASON_INVALID_AFTER_ORDER': 'invalid_after_order',
    'REASON_NO_STAFF_MESSAGE': 'no_staff_message',
    'REASON_ELIGIBLE_FIRST_CHARGE': 'eligible_first_charge',
    'REASON_ELIGIBLE_SAME_DAY': 'eligible_same_day',
    'REASON_ELIGIBLE': 'eligible',
}


def make_judge(co_verify):
    fj = find_code(co_verify, '_judge_claimability')
    check(fj is not None, '_judge_claimability missing')

    def ms(m):
        return m.get('t')

    def mid(m):
        return m.get('id', '')

    def mc(m):
        return m.get('content', '')

    def inwin(msgs, order_ms, window_ms=7 * 86400000):
        return [m for m in msgs if m.get('t') is not None and order_ms - window_ms <= m['t'] <= order_ms]

    def nearest(msgs, target):
        best = None
        for m in msgs:
            s = m.get('t')
            if s is None:
                continue
            d = abs(s - target)
            if best is None or d < best[1]:
                best = (m, d)
        return best

    def sld(a, b):
        return datetime.fromtimestamp(a / 1000).date() == datetime.fromtimestamp(b / 1000).date()

    def gc(inw_):
        return [{'msg_id': m['id'], 'time': m['t'], 'content': m.get('content', '')[:200]} for m in inw_][:10]

    ns = dict(message_time_ms=ms, message_id=mid, message_content=mc, messages_in_window=inwin,
              _nearest=nearest, same_local_day=sld, guide_candidates=gc, **REASONS)
    return types.FunctionType(fj, ns)


def test_anchor(co_verify):
    fn = make_judge(co_verify)
    order_ms = 1797696183000
    text_m = {'id': '219c4b0740b52941507943ad1992acf8', 't': order_ms - 529269, 'content': '您好亲亲，麻烦您打字发一下设备号（冲值号）给我哦~'}
    img_m = {'id': 'qc8kQistgzAhlX1hVfujRqcDQ6ELZSMd', 't': order_ms - 528560, 'content': ''}
    v = {'first_charge': '1', 'guide_candidates': []}
    fn(v, [text_m, img_m], order_ms, 528560)
    check(v.get('anchor_msg_id') == text_m['id'], 'case1 anchor should be text msg: %r' % v.get('anchor_msg_id'))
    check(v.get('anchor_delta_ms') == 529269, 'case1 delta wrong: %r' % v.get('anchor_delta_ms'))
    check(v.get('eligible') is True and v.get('reason') == 'eligible_first_charge', 'first charge eligibility broken')

    order_ms2 = 1797694736000
    text2 = {'id': 'f6807ccbf1b7c2098082e20011f00bb2', 't': order_ms2 - 223610, 'content': '您好亲亲，麻烦您打字发一下设备号（冲值号）给我哦~'}
    img2 = {'id': 'Oq1X0z1F9hzQQfAor1qtQIrRN6gkMdkk', 't': order_ms2 - 223427, 'content': '[图片]'}
    v2 = {'first_charge': '1', 'guide_candidates': []}
    fn(v2, [text2, img2], order_ms2, 223427)
    check(v2.get('anchor_msg_id') == text2['id'], 'case2 anchor should be text msg')

    v3 = {'first_charge': '1', 'guide_candidates': []}
    fn(v3, [img2], order_ms2, 223427)
    check(v3.get('eligible') is True and v3.get('anchor_msg_id') == img2['id'], 'image-only fallback broken')

    img3 = {'id': 'img3', 't': order_ms2 - 100, 'content': '<msg><img aeskey="x"/></msg>'}
    v4 = {'first_charge': '1', 'guide_candidates': []}
    fn(v4, [text2, img3], order_ms2, 100)
    check(v4.get('anchor_msg_id') == text2['id'], 'xml image should not be anchor')

    v5 = {}
    fn(v5, [{'id': 'x', 't': order_ms - 2 * 86400000, 'content': 'abc'}], order_ms, 10)
    check(v5.get('eligible') is False and v5.get('reason') == 'invalid_no_guidance', 'next-day deadline broken')


def main():
    co_v, co_verify = load_modules(EXE)
    test_guidance(co_v)
    test_anchor(co_verify)
    print('checks:', CK.n, 'failures:', len(CK.fail))
    for f in CK.fail:
        print(' FAIL:', f)
    print('RESULT', 'PASS' if not CK.fail else 'FAIL')
    return 0 if not CK.fail else 1


if __name__ == '__main__':
    sys.exit(main())
