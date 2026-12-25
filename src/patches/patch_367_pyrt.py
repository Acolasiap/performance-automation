# -*- coding: utf-8 -*-
"""1.1.367 pyrt：pickup 模式 goto_customer 失败时自动回退一次搜索取人（不直接落 failed）。

基线：D:/upgrade_343/out/zhima-pyrt-366.exe
边界：
- 只对 _recheck_scope == 'pickup' 生效，其他模式与主流程 register 完全不动；
- 每个客户最多回退一次（customer._pickup_search_fb 标记），回退后仍失败落 CUSTOMER_FAILED（不落 invalid）；
- 搜索交接使用 constants.SEARCH_PURPOSE_REGISTER 与现有 _start_search，后续走 362 身份一致性规则（只判 customer.openid 本人会话）。
"""
import sys
import struct
import zlib
import marshal
import hashlib
import textwrap
import types

sys.path[:0] = ['D:/2026-12-04-23-31-49', 'D:/2026-12-04-23-31-49/tests', 'D:/upgrade_343']
from patch_io import env_path, write_output
import patch_custom_v5 as v5
import patch_deterministic_guide as v12
import patch_339_pickup as p339
import patch_366_pyrt as p366

SRC = env_path('PYRT_366_SRC', r'D:/upgrade_343/out/zhima-pyrt-366.exe')
OUT = env_path('PYRT_367_OUT', r'D:/upgrade_343/out/zhima-pyrt-367.exe')
SRC_MD5 = hashlib.md5(open(SRC, 'rb').read()).hexdigest()


def build_on_goto_367():
    s366 = p366.build_on_goto()  # 366 已验证 _on_goto 源码（switch_failed 落 CUSTOMER_FAILED）
    old = (
        "if not ok:\n"
        "                    self._bump('failed')\n"
        "                    # 1.1.366：客户已失效/无法加载多为 getFriendInfo 瞬时返回空，统一落 failed 下轮重试，不误判 invalid 终态\n"
        "                    self._settle(customer, claim_store.CUSTOMER_FAILED, 'switch_failed', {'error': error})\n"
        "                    self._pop_awaiting()\n"
        "                    return"
    )
    assert s366.count(old) == 1, ('old goto block', s366.count(old))
    new = (
        "if not ok:\n"
        "                    if self._recheck_scope == 'pickup' and not getattr(customer, '_pickup_search_fb', False):\n"
        "                        try:\n"
        "                            customer._pickup_search_fb = True\n"
        "                        except Exception:\n"
        "                            pass\n"
        "                        if list(customer.device_nos or []) or str(customer.nickname or '').strip():\n"
        "                            try:\n"
        "                                self._pop_awaiting()\n"
        "                                self._start_search(customer, constants.SEARCH_PURPOSE_REGISTER, {'fallback': 'pickup_goto_failed', 'error': str(error or '')})\n"
        "                                self._store.log_event('recheck', '尾量补漏 goto 失败回退搜索 device=' + str((customer.device_nos or [customer.nickname or ''])[0]), run_id=self.run_id)\n"
        "                                return\n"
        "                            except Exception as _fb_err:\n"
        "                                self._store.log_event('recheck', '尾量补漏回退搜索异常: ' + str(_fb_err), run_id=self.run_id)\n"
        "                    self._bump('failed')\n"
        "                    self._settle(customer, claim_store.CUSTOMER_FAILED, 'switch_failed', {'error': error})\n"
        "                    self._pop_awaiting()\n"
        "                    return"
    )
    s = s366.replace(old, new, 1)
    # 非 pickup 同样保证落 failed 不落 invalid（保留 366 语义）
    assert 'CUSTOMER_INVALID' not in s
    return s


def main():
    raw = open(SRC, 'rb').read()
    out = raw
    mod = 'api_server.claim.runner.collect'
    co_new = p366.compile_src(build_on_goto_367(), '_on_goto')
    out = p366.rebuild_one(out, mod, co_new)
    co_m, _ = p366.extract_mod_co(out, mod)
    f = v12.find_code(co_m, '_on_goto')
    assert f and f.co_code == co_new.co_code
    assert '_start_search' in f.co_names and 'SEARCH_PURPOSE_REGISTER' in f.co_names
    assert 'CUSTOMER_INVALID' not in f.co_names
    write_output(OUT, out)
    print('pyrt 367 written', OUT, len(out), 'md5', hashlib.md5(out).hexdigest())


if __name__ == '__main__':
    main()
