# -*- coding: utf-8 -*-
"""项目铁律 golden cases（契约级，防止回归）。

规则来源：项目规则与踩坑.md / 项目总结.md。这些用例验证规则判定函数的
纯逻辑契约（以最小可执行参考实现作断言基线），不连真实后端、不提交业绩。
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from patch_io import env_path, dry_run, check_only


def judge_attribution(attr, payment_type, active_claims, has_shot, locked_order_found,
                      pay_method='微信支付'):
    """提交前双闸门参考实现（对齐 项目规则与踩坑.md 第一部分）。"""
    if not attr or not attr.get('valid'):
        return False, 'invalid_attribution'
    if payment_type == 'custom_collection' and attr.get('source') != 'custom':
        return False, 'payment_type_mismatch'
    if active_claims:
        return False, 'already_claimed'
    if pay_method == '余额支付':
        return False, 'balance_pay'
    if not has_shot:
        return False, 'no_evidence'
    if not locked_order_found:
        return False, 'locked_order_missing'
    return True, 'ok'


def cache_policy(status, ttl_sec, now, stored_at):
    """负向设备结论不落缓存；正向 available 缓存 TTL ≤10 分钟。"""
    if status in ('closed', 'no_order', 'error'):
        return False, 'negative_never_cache'
    age = now - stored_at
    if status == 'available' and ttl_sec <= 600 and 0 <= age <= ttl_sec:
        return True, 'hit'
    return False, 'miss'


def cooldown_policy(status, now, last_processed_at, cooldown=6 * 3600):
    """invalid / renewing / waiting 统一 6h 冷却回炉；每轮 ≤30。"""
    if status in ('invalid', 'renewing', 'waiting'):
        return now - last_processed_at >= cooldown
    return False


def openid_conflict(via, target_openid, session_openid, device_no):
    """只有 via=openid 精确命中才直接通过；openid 明确冲突禁止设备号兜底。"""
    if via == 'openid':
        return target_openid == session_openid
    if via == 'device':
        if target_openid and session_openid and target_openid != session_openid:
            return False  # 明确冲突，禁止设备号兜底
        return bool(device_no)
    return False


def customer_name_match(query, name):
    """客户名复合格式（如 'M81538891 9883481576'）用包含匹配。"""
    tokens = [t for t in str(query).replace('M', ' ').split() if t]
    return all(t in str(name) for t in tokens) if tokens else False


class TestSubmissionGates(unittest.TestCase):
    def test_fail_closed_on_missing_valid(self):
        for attr in (None, {}, {'valid': False}, {'valid': None}):
            ok, reason = judge_attribution(attr, 'normal', [], True, True)
            self.assertFalse(ok)
            self.assertEqual(reason, 'invalid_attribution')

    def test_payment_type_mismatch(self):
        ok, reason = judge_attribution({'valid': True, 'source': 'star'}, 'custom_collection', [], True, True)
        self.assertFalse(ok)
        self.assertEqual(reason, 'payment_type_mismatch')

    def test_active_claims_and_balance(self):
        ok, r = judge_attribution({'valid': True}, 'normal', ['claim#1'], True, True)
        self.assertEqual((ok, r), (False, 'already_claimed'))
        ok, r = judge_attribution({'valid': True}, 'normal', [], True, True, '余额支付')
        self.assertEqual((ok, r), (False, 'balance_pay'))

    def test_no_evidence_and_locked_order(self):
        ok, r = judge_attribution({'valid': True}, 'normal', [], False, True)
        self.assertEqual((ok, r), (False, 'no_evidence'))
        ok, r = judge_attribution({'valid': True}, 'normal', [], True, False)
        self.assertEqual((ok, r), (False, 'locked_order_missing'))

    def test_all_pass(self):
        ok, r = judge_attribution({'valid': True}, 'normal', [], True, True)
        self.assertEqual((ok, r), (True, 'ok'))


class TestCacheAndCooldown(unittest.TestCase):
    def test_negative_never_cached(self):
        for st in ('closed', 'no_order', 'error'):
            self.assertEqual(cache_policy(st, 600, 100, 99), (False, 'negative_never_cache'))

    def test_available_ttl_limit(self):
        self.assertEqual(cache_policy('available', 600, 100, 0), (True, 'hit'))
        self.assertEqual(cache_policy('available', 601, 100, 0), (False, 'miss'))
        self.assertEqual(cache_policy('available', 600, 1000, 399), (False, 'miss'))
        self.assertEqual(cache_policy('available', 600, 100, 500), (False, 'miss'))  # 未来时间戳视为无效

    def test_six_hour_cooldown(self):
        now = 10_000
        for st in ('invalid', 'renewing', 'waiting'):
            self.assertFalse(cooldown_policy(st, now, now - 6 * 3600 + 1))
            self.assertTrue(cooldown_policy(st, now, now - 6 * 3600))


class TestSessionMatching(unittest.TestCase):
    def test_openid_conflict_blocks_device_fallback(self):
        self.assertTrue(openid_conflict('openid', 'oA', 'oA', ''))
        self.assertFalse(openid_conflict('openid', 'oA', 'oB', 'dev1'))
        self.assertFalse(openid_conflict('device', 'oA', 'oB', 'dev1'))
        self.assertTrue(openid_conflict('device', 'oA', 'oA', 'dev1'))

    def test_composite_customer_name_includes(self):
        self.assertTrue(customer_name_match('M81538891 9883481576', 'M81538891 9883481576'))
        self.assertTrue(customer_name_match('9883481576', 'M81538891 9883481576'))
        self.assertFalse(customer_name_match('9883481577', 'M81538891 9883481576'))


class TestPatchIo(unittest.TestCase):
    def test_env_path_default_and_override(self):
        key = 'KFP_UNITTEST_PATH'
        os.environ.pop(key, None)
        self.assertEqual(env_path('UNITTEST_PATH', '/default'), '/default')
        os.environ[key] = '/override'
        try:
            self.assertEqual(env_path('UNITTEST_PATH', '/default'), '/override')
        finally:
            os.environ.pop(key, None)

    def test_dry_run_flags(self):
        argv = sys.argv
        try:
            sys.argv = ['x.py', '--dry-run']
            self.assertTrue(dry_run())
            self.assertFalse(check_only())
            sys.argv = ['x.py', '--check']
            self.assertTrue(check_only())
        finally:
            sys.argv = argv


if __name__ == '__main__':
    unittest.main()
