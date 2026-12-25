# -*- coding: utf-8 -*-
"""pyrt_patch_core 纯函数单测（不读任何真实生产 exe）。"""
import os
import sys
import types
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from fixtures.fake_pyz import make_code_with_nested, make_exe, make_pyz, MAGIC, PYZ_MAGIC4
import pyrt_patch_core as core


class TestParseExe(unittest.TestCase):
    def test_valid_exe_roundtrip(self):
        co = make_code_with_nested()
        pyz = make_pyz({'demo.mod': co})
        data = make_exe(pyz, entries=[{'name': 'BASE.dll', 'data': b'payload'}])
        cp, pkg_start, pkg_len, toc_off, toc_len, pyver, pylib, entries = core.parse_exe(data)
        self.assertEqual(cp, len(data) - 88)
        self.assertEqual(pkg_len, len(data) - pkg_start)
        names = [e['name'] for e in entries]
        self.assertIn('PYZ.pyz', names)
        self.assertIn('BASE.dll', names)
        pe = next(e for e in entries if e['name'] == 'PYZ.pyz')
        self.assertEqual(core.read_pyz(data, pe, pkg_start), pyz)
        m4, toc, toc_dict = core.parse_pyz_toc(pyz)
        self.assertEqual(m4, PYZ_MAGIC4)
        self.assertIn('demo.mod', toc_dict)
        loaded = core.load_module_code(pyz, toc_dict, 'demo.mod')
        self.assertEqual(loaded.co_name, 'outer')

    def test_missing_magic_fails_closed(self):
        with self.assertRaises(ValueError):
            core.parse_exe(b'not-a-pyinstaller-exe')

    def test_truncated_cookie_fails_closed(self):
        with self.assertRaises(ValueError):
            core.parse_exe(b'x' * 20 + MAGIC + b'\0' * 10)

    def test_corrupt_toc_fails_closed(self):
        data = bytearray(make_exe(make_pyz({'demo.mod': make_code_with_nested()})))
        toc_off = 12  # 位于 PYZ 头附近，非合法 TOC
        data[-88 + 8:-88 + 12] = toc_off.to_bytes(4, 'big')
        with self.assertRaises(ValueError):
            core.parse_exe(bytes(data))

    def test_invalid_pyz_header(self):
        with self.assertRaises(ValueError):
            core.parse_pyz_toc(b'XXXX' + b'\0' * 40)

    def test_missing_module_fails_closed(self):
        pyz = make_pyz({'demo.mod': make_code_with_nested()})
        _, _, toc_dict = core.parse_pyz_toc(pyz)
        with self.assertRaises(LookupError):
            core.load_module_code(pyz, toc_dict, 'not.exists')


class TestCodeOps(unittest.TestCase):
    def test_find_code_nested(self):
        co = make_code_with_nested(inner_name='target_fn')
        self.assertIsNotNone(core.find_code(co, 'target_fn'))
        self.assertIsNone(core.find_code(co, 'no_such_fn'))

    def test_replace_code_preserves_order(self):
        co = make_code_with_nested(inner_name='_record_verdict', consts=('old',))
        new_code = compile('def _record_verdict():\n    return "new"\n', '<t>', 'exec').co_consts[0]
        out = core.replace_code(co, '_record_verdict', new_code)
        found = core.find_code(out, '_record_verdict')
        self.assertEqual(found.co_consts[1], 'new')
        self.assertEqual(co.co_consts[-1].co_consts[1], 'old')  # 原对象未变

    def test_extract_func_and_compile(self):
        src = 'def a():\n    return 1\n\ndef b(x):\n    return x + 2\n'
        fn = core.extract_func(src, 'b')
        self.assertIn('return x + 2', fn)
        self.assertNotIn('def a', fn)
        code = core.compile_func(fn, 'b', names=['x'])
        self.assertEqual(code.co_name, 'b')
        with self.assertRaises(LookupError):
            core.extract_func(src, 'missing')

    def test_compile_func_custom_names(self):
        src = 'def f():\n    return claim_verify.REASON_ELIGIBLE_GUIDED\n'
        code = core.compile_func(src, 'f', names=['claim_verify'])
        self.assertEqual(code.co_name, 'f')


class TestRebuild(unittest.TestCase):
    def test_rebuild_exe_preserves_payload(self):
        co = make_code_with_nested(inner_name='_record_verdict', consts=('old',))
        pyz = make_pyz({'demo.mod': co})
        data = make_exe(pyz, entries=[{'name': 'BASE.dll', 'data': b'KEEPME'}])
        _, pkg_start, _, _, _, pyver, pylib, entries = core.parse_exe(data)
        m4, toc, toc_dict = core.parse_pyz_toc(pyz)
        assert m4 == core.PYZ_MAGIC4
        loaded = core.load_module_code(pyz, toc_dict, 'demo.mod', magic4=m4)
        new_code = compile('def _record_verdict():\n    return "patched"\n', '<t>', 'exec').co_consts[0]
        patched = core.replace_code(loaded, '_record_verdict', new_code)
        blob = core.dump_module_code(patched)
        new_pyz = core.rebuild_pyz(pyz, m4, toc, {'demo.mod': blob})
        out = core.rebuild_exe_tail(data, pkg_start, entries, new_pyz, pyver, pylib)
        _, ps2, _, _, _, _, _, en2 = core.parse_exe(out)
        pe2 = next(e for e in en2 if e['name'] == 'PYZ.pyz')
        self.assertEqual(core.read_pyz(out, pe2, ps2), new_pyz)
        be = next(e for e in en2 if e['name'] == 'BASE.dll')
        self.assertEqual(out[ps2 + be['off']:ps2 + be['off'] + be['clen']], b'KEEPME')
        _, _, td2 = core.parse_pyz_toc(new_pyz)
        co2 = core.load_module_code(new_pyz, td2, 'demo.mod', magic4=m4)
        self.assertEqual(core.find_code(co2, '_record_verdict').co_consts[1], 'patched')


if __name__ == '__main__':
    unittest.main()


class TestConstWhitelistGate(unittest.TestCase):
    def test_allows_whitelisted_const_only(self):
        b = compile('MAX_SEARCH_ROWS = 3\nERP_STEPS_PER_TICK = 3\n', '<m>', 'exec')
        a_ok = compile('MAX_SEARCH_ROWS = 3\nERP_STEPS_PER_TICK = 30\n', '<m>', 'exec')
        diffs = core.assert_only_named_consts_changed(b, a_ok, {'ERP_STEPS_PER_TICK'})
        self.assertEqual(diffs, [('ERP_STEPS_PER_TICK', 3, 30)])

    def test_blocks_350_shared_const_collateral_damage(self):
        b = compile('MAX_SEARCH_ROWS = 3\nERP_STEPS_PER_TICK = 3\n', '<m>', 'exec')
        a_bad = compile('MAX_SEARCH_ROWS = 30\nERP_STEPS_PER_TICK = 30\n', '<m>', 'exec')
        with self.assertRaises(AssertionError) as ctx:
            core.assert_only_named_consts_changed(b, a_bad, {'ERP_STEPS_PER_TICK'})
        self.assertIn('MAX_SEARCH_ROWS', str(ctx.exception))
