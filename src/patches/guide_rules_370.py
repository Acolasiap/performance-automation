# -*- coding: utf-8 -*-
"""1.1.370 引导判定唯一规则源（确定性 _is_confirmed_guide / _is_explanatory 与 AI judge_guidance 共用同一非引导口径）。

原则：
1) 恢复 1.1.356/1.1.365 已拍板规则：剥离引号内文案 + 21 个硬负面词 + 19 个说明类词 + 365 原版动作型正向词表（不含裸名词 套餐订购/套餐订购页面）。
2) 叠加防变体：扩展操作教程/激活/改密/重启/实名特征（无强订购祈使时否决）、否定劝阻订购语境否决、无交易动作词否决。
3) judge_guidance 进 AI 前先按同一非引导口径过滤候选；全为非引导时直接返回 guided=False（deterministic 侧判 invalid_no_guidance 去星），
   AI 连看到教程候选的机会都没有；打分/阈值/异常返回 available=False 的原逻辑逐行保持不变。

本模块纯源码字符串，不 import 任何业务模块，供 patch_370_pyrt.py 与测试共同引用，防止规则源漂移。
"""

# 与 1.1.365 完全一致的 31 个动作型正向词（无纯名词 套餐订购 / 套餐订购页面 / 进入套餐订购页面）
POS_370 = (
    '重新订购套餐', '重新订购设备套餐', '重新订购', '订购套餐', '订购设备套餐', '订购新的套餐', '订购新套餐',
    '续费', '复机', '催充值', '请充值', '请及时充值', '充值即可', '充值后',
    '支付链接', 'billNo=zb', 'pay.html', 'jump_billz', '款项说明',
    '扫码下单', '去支付宝扫码', '扫码支付', '扫码充值',
    '二维码进行订购', '扫码进行订购', '扫码订购', '扫描二维码订购', '扫二维码订购', '二维码订购',
    '进行订购即可', '订购即可',
)

# 1.1.356/365 的 21 个硬负面词（含 上网手机号验证 / 网络设置 / 切卡 / 操作视频 等）
NEG_HARD_370 = (
    '退款', '电池购买链接', '请问一下你现在有在用什么套餐',
    '按天计算', '不是1号到30号', '流量清零', '清零不累计',
    '可以看到剩余流量', '查看剩余流量', '查询剩余流量', '剩余流量和时长',
    '网络设置', '切卡', '操作视频', '验证一下', '退回费用', '核算退回', '支付凭证',
    '上网手机号验证', '安全验证', '手机号验证', '恢复正常',
)

# 强订购祈使（用于区分「纯教程提及名词」与「教程里夹带明确订购指令」）
STRONG_ORDER_370 = (
    '重新订购', '订购套餐', '订购设备套餐', '订购即可', '立即订购', '点击订购', '进行订购',
    '扫码订购', '二维码订购', '去充值', '请充值', '请及时充值', '充值即可', '续费即可',
    '支付链接', 'billNo=zb', 'pay.html', 'jump_billz', '扫码支付', '扫码充值', '款项说明',
)

# 扩展操作教程/售后操作目的特征词（365 词表之外的变体补充）
TUT_MARKERS_370 = (
    '上网验证', '运营商验证', '按提示验证', '重新进网络', '关机半小时',
    '修改密码', '改密码', '重启设备', '重启一下设备', '实名认证', '身份证验证', '人脸识别',
    '激活设备', '设备激活', '接入点', 'APN', '固件升级', '刷新后台', '刷新数据', '后台刷新',
)

# 否定/劝阻订购语境
NEG_ORDER_370 = (
    '不用重新订购', '无需重新订购', '不用订购', '无需订购', '不要订购', '先别订购',
    '不用充值', '先不用充值', '先别充值',
)

# 交易动作词（剥离引号后一个都没有 → 不可能是引导订购/付款指令）
ACTION_WORDS_370 = (
    '订购', '续费', '充值', '支付', '下单', '付款', '购买', '缴费', '买', '扫码',
    'billNo=', 'pay.html', 'jump_billz',
)

# 引号对（在 356 中文三种引号基础上补英文直双引号）
QUOTE_PAIRS_370 = (('“', '”'), ('「', '」'), ('‘', '’'), ('"', '"'))


def _strip_quotes_py():
    return '''
def _ar_strip_quotes_370(c):
    c2 = str(c or '')
    for _q in (QUOTE_PAIRS):
        if _q[0] == _q[1]:
            while _q[0] in c2:
                _a = c2.find(_q[0])
                _b = c2.find(_q[1], _a + 1)
                if _b < 0:
                    break
                c2 = c2[:_a] + c2[_b + 1:]
        else:
            while _q[0] in c2:
                _a = c2.find(_q[0])
                _b = c2.find(_q[1], _a + 1)
                if _b < 0:
                    break
                c2 = c2[:_a] + c2[_b + 1:]
    return c2
'''


def build_non_guide_src():
    return (
        _strip_quotes_py()
        + '''
def _ar_is_non_guide_text_370(c):
    c2 = _ar_strip_quotes_370(c).strip()
    if not c2:
        return True
    if any(x in c2 for x in NEG_HARD):
        return True
    if any(x in c2 for x in NEG_ORDER):
        return True
    if any(x in c2 for x in TUT_MARKERS) and not any(s in c2 for s in STRONG_ORDER):
        return True
    if not any(w in c2 for w in ACTION_WORDS):
        return True
    return False
'''
    )


# 自包含嵌套函数源码（freevars 必须为 ()，外层只用 str/any 内置名）
# 注意：_is_confirmed_guide 与 _is_explanatory 内部各自内联同一套非引导判断，避免引用外层闭包变量。
# 1.1.375 否定陈述动作片段消费（同源生成给 _is_confirmed_guide / _is_explanatory / judge_guidance 三处共用）
# 原则：只消费「陈述否定词 + (再/重新) + 交易动词」直接绑定的动作片段（如 没有订购/还没付款/未下单），
# 不抹「套餐没有了」中修饰名词状态的「没有」；抹完后剩余文本再判 _ng 与正向词，避免否定句里的「订购套餐」子串误判引导。
def _neg_consume_inline(var_name):
    # 局部 import re（存局部变量 _re，不引入闭包 freevars，不改变外层函数 co_code/cellvars）
    return f"""
                        import re as _re
                        _neg_re = r'(?:还没有|没有|还没|尚未|并未|不需要|无需|不用|不必|不要|无|未|没)(?:再|重新|去)?(?:(?:订购|续费|充值|下单|付款|支付|购买|缴费|扫码|订购|买)\\s*)+'
                        _c_eff = _re.sub(_neg_re, ' ', {var_name}).strip()
"""


def _predicate_body_inline(prefix):
    # 返回内联代码片段，结果写入变量 _ng（bool），引号剥离后文本在 _c
    neg_t = repr(NEG_HARD_370)
    neg_o = repr(NEG_ORDER_370)
    tut_t = repr(TUT_MARKERS_370)
    st_o = repr(STRONG_ORDER_370)
    act_t = repr(ACTION_WORDS_370)
    qp_t = repr(QUOTE_PAIRS_370)
    return f'''
                        _c = str(m.get('content') or '')
                        for _q in {qp_t}:
                            while _q[0] in _c:
                                _a = _c.find(_q[0])
                                _b = _c.find(_q[1], _a + 1)
                                if _b < 0:
                                    break
                                _c = _c[:_a] + _c[_b + 1:]
                        _c = _c.strip()
{_neg_consume_inline("_c")}
                        _ng = True
                        if _c and any(x in _c for x in {neg_o}):
                            _ng = True
                        elif not _c_eff:
                            _ng = True
                        elif _c_eff:
                            _ng = False
                            if any(x in _c_eff for x in {neg_t}):
                                _ng = True
                            elif any(x in _c_eff for x in {tut_t}) and not any(s in _c_eff for s in {st_o}):
                                _ng = True
                            elif not any(w in _c_eff for w in {act_t}):
                                _ng = True
'''


SRC_IS_CONFIRMED_GUIDE = (
    'def _is_confirmed_guide(m):\n'
    + _predicate_body_inline('g')
    + f'''
                        if _ng:
                            return False
                        _pos = {repr(POS_370)}
                        if any((x in _c_eff for x in _pos)):
                            return True
                        if '套餐到期' in _c_eff or '到期了' in _c_eff or '快到期' in _c_eff or '流量用完' in _c_eff or '使用完了' in _c_eff or '停机' in _c_eff:
                            if any((x in _c_eff for x in ('重新订购', '订购套餐', '订购即可', '进行订购', '续费', '充值', '再买', '下单', '扫码订购', '扫码充值', '扫码支付'))):
                                return True
                        return False
'''
)

SRC_IS_EXPLANATORY = (
    'def _is_explanatory(m):\n'
    + _predicate_body_inline('e')
    + '''
                        return bool(_ng)
'''
)

# judge_guidance：argcount=2（candidates, context=None），freevars=()，模块级。
# 过滤规则与上面完全同源生成，打分主体逐行复刻原字节码逻辑。
_jg_neg_inline = "\n".join((ln[16:] if ln.strip() else "") for ln in _neg_consume_inline("_c").strip("\n").splitlines())

_jg_filter_body = f'''
    _cands_in = list(candidates or [])
    _kept = []
    for _m in _cands_in:
        _c = str(_m.get('content') or '') if isinstance(_m, dict) else ''
        for _q in {repr(QUOTE_PAIRS_370)}:
            while _q[0] in _c:
                _a = _c.find(_q[0])
                _b = _c.find(_q[1], _a + 1)
                if _b < 0:
                    break
                _c = _c[:_a] + _c[_b + 1:]
        _c = _c.strip()
{_jg_neg_inline}
        _ng = True
        if _c and any(x in _c for x in {repr(NEG_ORDER_370)}):
            _ng = True
        elif not _c_eff:
            _ng = True
        elif _c_eff:
            _ng = False
            if any(x in _c_eff for x in {repr(NEG_HARD_370)}):
                _ng = True
            elif any(x in _c_eff for x in {repr(TUT_MARKERS_370)}) and not any(s in _c_eff for s in {repr(STRONG_ORDER_370)}):
                _ng = True
            elif not any(w in _c_eff for w in {repr(ACTION_WORDS_370)}):
                _ng = True
        if not _ng:
            _kept.append(_m)
    candidates = _kept
    if not candidates:
        return {{'available': True, 'guided': False, 'probability': 0.0, 'msg_id': None, 'scores': [], 'error': 'non_guide_candidates_filtered'}}
'''

SRC_JUDGE_GUIDANCE = (
    'def judge_guidance(candidates, context=None):\n'
    '    _ = context\n'
    + _jg_filter_body
    + '''    if not is_enabled():
        return {'available': False, 'guided': None, 'probability': None, 'msg_id': None, 'scores': [], 'error': 'Jev 未配置（云端未下发 api_key）'}
    try:
        payload = build_guidance_request(candidates)
        response = _post_systemone(payload)
    except Exception as error:
        return {'available': False, 'guided': None, 'probability': None, 'msg_id': None, 'scores': [], 'error': f'{type(error).__name__}: {error}'}
    answers = response.get('answers')
    if not isinstance(answers, dict):
        return {'available': False, 'guided': None, 'probability': None, 'msg_id': None, 'scores': [], 'error': '响应缺少 answers'}
    scores = []
    for index, candidate in enumerate(candidates[:GUIDANCE_MAX_CANDIDATES]):
        answer = answers.get(f'm{index}')
        if not isinstance(answer, dict):
            continue
        value = answer.get('noul')
        if not isinstance(value, (int, float)):
            continue
        scores.append({'msg_id': candidate.get('msg_id'), 'probability': float(value)})
    if not scores:
        return {'available': False, 'guided': None, 'probability': None, 'msg_id': None, 'scores': [], 'error': '响应里没有可用的 noul 概率'}
    best = max(scores, key=lambda s: s['probability'])
    return {
        'available': True,
        'guided': best['probability'] >= GUIDANCE_THRESHOLD,
        'probability': best['probability'],
        'msg_id': best['msg_id'] if best['probability'] >= GUIDANCE_THRESHOLD else None,
        'scores': scores,
        'error': '',
    }
'''
)


# 金标案例库（正反例均来自历史真实误判/确认案例与用户拍板口径）
# kind: 'neg'（非引导） / 'pos'（确认引导）
GOLDEN_CASES = [
    # —— 本次 9570438117 误提交及同族教程变体 ——
    ('neg_9570438117_anchor', '9570438117 上网手机号验证+引号套餐订购页面',
     '亲，麻烦您操作一下运营商的上网手机号验证哈📶\n\n您扫一下设备后盖二维码，进去点右下角【我的】，找到【网络设置】，点【移动旁边的圆圈】会有弹窗-点确定-按提示验证一下。\n\n注意❗❗：验证有效期是30天，到期前“套餐订购页面”会自动弹窗提醒您的，到时候重新操作一次就行~（以下是操作视频）\n注意❗❗：验证完关机半小时开机后，再重新进网络设置切卡，即可正常切网使用✅~、\n'),
    ('neg_tut_only_quote_pos', '引号内含套餐订购但剥离后无交易动作',
     '注意：到期前“套餐订购”会自动弹窗提醒您，按提示验证一下就行~'),
    ('neg_tut_password', '修改密码+网络设置+重启设备教程',
     '亲亲设备开机情况下，扫描设备二维码进入套餐页面，点击我的，网络设置，修改密码成功等待15分钟后重启设备即可'),
    ('neg_tut_realname', '实名认证教程提及续费弹窗',
     '亲，麻烦您先完成一下实名认证，点确认按提示操作，到期后套餐订购页面会提醒您'),
    ('neg_tut_variant_no_neg_word', '运营商验证教程变体（避开365单词但命中扩展特征）',
     '亲亲先操作一下运营商上网验证，点确定按提示步骤完成，好了以后重启一下设备就能上网啦'),
    ('neg_negation_order', '劝阻订购语境',
     '您这个情况不用重新订购，我这边帮您刷新一下后台数据就好'),
    ('neg_pure_quote_noun', '纯引号名词无动作',
     '您点“套餐订购页面”那里看一下哈'),
    # —— 354/356 已拍板负面案例原文 ——
    ('neg_9810444641', '9810444641 套餐界面看剩余流量（356 撤回单）',
     '亲亲，扫设备背面的码输入设备号进入套餐界面就可以看到剩余流量和时长呢。'),
    ('neg_2533423296', '2533423296 按天计算清零说明（356 撤回单）',
     '亲亲，套餐是按天计算的呢，比如您13号去订购的，可以用到下个12号的，不是1号到30号计算的，30天套餐到期流量清零不累计的哈~'),
    ('neg_refund', '退款说明', '亲，您的退款已经原路退回，请注意查收，退款不需要重新操作'),
    ('neg_battery', '电池购买链接', '电池购买链接发您了，点这里拍电池就行'),
    ('neg_ask_plan', '询问当前套餐', '请问一下你现在有在用什么套餐？我帮您看看'),
    ('neg_ask_devno', '索要设备号非引导', '您好亲亲，麻烦您打字发一下设备号（冲值号）给我哦~在设备背面二维码下方'),
    # —— 354 已确认正向金标（必须保持 True，防误杀） ——
    ('pos_expire_reorder', '9500405634 套餐到期重新订购',
     '这边查询到您的设备套餐到期了，亲亲重新订购套餐就可以使用了哈'),
    ('pos_stop_reorder', '999500879678 停机重新订购设备套餐',
     '您设备套餐还没有到期  但是设备套餐使用完了导致停机 这种需要您重新订购设备套餐就可以使用了哈'),
    ('pos_scan_order', '56443543 扫码进行订购即可',
     '套餐到期了亲扫描设备后方二维码进行订购即可'),
    ('pos_custom_note', '8663423933 款项说明+支付链接',
     '款项说明\n订购200赠送50\n\n费用：200\n支付了以后请截图发我，支付链接：http://mobile.andwifi.com/kyhl-'),
    ('pos_refund_then_order', '80623411 退回未使用月份后扫码订购套餐',
     '给您退回未使用月份了哈，亲亲后续需要使用再自行扫二维码订购套餐就可以了'),
    ('pos_expire_pay', '套餐快到期及时充值',
     '亲亲，您的套餐快到期了，请及时充值以免影响使用'),
    ('pos_qr_order', '二维码进行订购',
     '亲，直接扫描二维码进行订购就可以使用了'),
    # —— 1.1.375 用户拍板追加（只增不改：保留上方全部原案例原文不动） ——
    ('neg_80609259_no_order_stmt', '80609259 这边看到是没有订购套餐呢（否定陈述，内含子串订购套餐被误豁免）',
     '这边看到是没有订购套餐呢'),
]
