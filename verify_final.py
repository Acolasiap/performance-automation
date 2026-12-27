# -*- coding: utf-8 -*-
"""最终版全面核实：从最终 exe 提取所有改动模块，检查关键函数完整性。"""
import os as _self_os, sys as _self_sys
_self_dir = _self_os.path.dirname(_self_os.path.abspath(__file__))
if _self_dir not in _self_sys.path:
    _self_sys.path.insert(0, _self_dir)
import struct, marshal, zlib, os, types, json
from patch_io import env_path

EXE = env_path('EXE', r"C:/Users/Administrator/AppData/Local/Programs/回声工作台-veb354419c1/回声工作台/zhima-desktop/resources/pyrt/zhima-pyrt.exe")
ASAR = env_path('ASAR', r"C:/Users/Administrator/AppData/Local/Programs/回声工作台-veb354419c1/回声工作台/zhima-desktop/resources/app.asar")
MAGIC = b"MEI\014\013\012\013\016"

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
        entries.append({'name': name, 'off': epos, 'clen': clen})
        pos += elen
    return pkg_start, entries

def load_pyz(exe):
    data = open(exe,'rb').read()
    ps, entries = parse_exe(data)
    pe = next(e for e in entries if e['name']=='PYZ.pyz')
    pyz = data[ps+pe['off']:ps+pe['off']+pe['clen']]
    tp = struct.unpack('!i', pyz[8:12])[0]
    toc = dict(marshal.loads(pyz[tp:]))
    return pyz, toc, data, ps, pe

def get_mod(pyz, toc, name):
    t, mp, ml = toc[name]
    raw = zlib.decompress(pyz[mp:mp+ml])
    header = raw[:16] if raw[:4]==bytes.fromhex('cb0d0d0a') else b''
    return marshal.loads(raw[len(header):])

def find_code(co, name):
    s = [co]
    while s:
        cur = s.pop()
        for k in cur.co_consts:
            if isinstance(k, types.CodeType):
                if k.co_name == name: return k
                s.append(k)
    return None

def main():
    pyz, toc, data, ps, pe = load_pyz(EXE)
    results = []
    def chk(label, cond, detail=''):
        status = 'OK' if cond else 'FAIL'
        results.append((status, label, detail))
        print(f'[{status}] {label} {detail}')

    # 1. claim_leak: source 参数 + _custom_fetch_rows
    co = get_mod(pyz, toc, 'api_server.claim.claim_leak')
    f = find_code(co, 'fetch_commission_rows')
    chk('claim_leak.fetch 有 source 参数', f and 'source' in f.co_varnames, f'kwonly={f.co_kwonlyargcount if f else "?"}')
    chk('claim_leak 有 _custom_fetch_rows', find_code(co,'_custom_fetch_rows') is not None)
    cf = find_code(co, '_custom_fetch_rows')
    chk('custom_fetch 用 /zengzhibill/grid.do', cf and any('zengzhibill' in str(c) for c in cf.co_consts))
    chk('custom_fetch 包含匹配（用户名复合格式）', cf and any('in' in str(c) for c in cf.co_consts))

    # 2. claim_screen: 自定义查单函数（在 custom_bridge）
    co = get_mod(pyz, toc, 'api_server.claim.custom_bridge')
    chk('custom_bridge 存在', co is not None)
    for fn in ['fetch_custom_orders','match_order','infer_recharge_type','build_submit_order','build_payload','upload_screenshot_async']:
        chk(f'custom_bridge.{fn}', find_code(co, fn) is not None)
    fo = find_code(co, 'fetch_custom_orders')
    chk('查单用 promotion_custom_collection', fo and any('promotion_custom_collection' in str(c) for c in fo.co_consts))
    fu = find_code(co, 'upload_screenshot_async')
    def all_consts(c):
        out = []
        for k in c.co_consts:
            if isinstance(k, types.CodeType): out.extend(all_consts(k))
            else: out.append(k)
        return out
    fuc = all_consts(fu) if fu else []
    chk('上传用 ledger_shots', any('ledger_shots' in str(c) for c in fuc))
    chk('上传用 access-key', any('x-wb-webapp-access-key' in str(c) for c in fuc))
    fb = find_code(co, 'build_payload')
    chk('提交体字段在顶层', fb and any('customCollectionRechargeType' in str(c) for c in fb.co_consts))

    # 3. base.__init__ 属性完整
    co = get_mod(pyz, toc, 'api_server.claim.runner.base')
    fi = find_code(co, '__init__')
    need = ['_stats','_customers','_seq','_issued_at','_current_since_ms','_source','_lock','_store','run_id']
    missing = [a for a in need if fi and a not in fi.co_names]
    chk('base.__init__ 关键属性齐全', not missing, f'缺:{missing}')

    # 4. leak_flow: source 透传 + 查单分支
    co = get_mod(pyz, toc, 'api_server.claim.runner.leak_flow')
    fs = find_code(co, 'start_leak')
    chk('start_leak 有 source 参数', fs and 'source' in fs.co_varnames)
    fj = find_code(co, '_judge_leak')
    chk('_judge_leak 用 custom_bridge', fj and 'custom_bridge' in fj.co_names)

    # 5. submit: 提交体分支 + 上传
    co = get_mod(pyz, toc, 'api_server.claim.runner.submit')
    fsub = find_code(co, '_submit_claim')
    chk('_submit_claim 用 custom_bridge', fsub and 'custom_bridge' in fsub.co_names)
    ff = find_code(co, '_finish_submit')
    for k in ['record_submit_result','set_commission_outcome','_bump','_merge_item_detail','log_event']:
        chk(f'_finish_submit 保留 {k}', ff and k in ff.co_names)
    chk('_finish_submit 不多余上传 ledger_shots（1.1.375 起）', ff and 'custom_bridge' not in ff.co_names and 'upload_screenshot_async' not in ff.co_names)

    # 6. evidence: custom 不要求 card_expanded
    co = get_mod(pyz, toc, 'api_server.claim.runner.evidence')
    fe = find_code(co, '_on_prepare_evidence')
    chk('evidence.custom 判定', fe and any('custom' in str(c) for c in fe.co_consts))
    chk('evidence 保留 anchor_visible', fe and any('anchor_visible' in str(c) for c in fe.co_consts))

    # 7. verdict: 确定性引导判定 + 状态回写完整
    co = get_mod(pyz, toc, 'api_server.claim.runner.verdict')
    fv = find_code(co, '_record_verdict')
    chk('verdict 有 custom 确定性判定', fv and any('custom_payment_link' in str(c) for c in fv.co_consts))
    for k in ['_settle','_note_leak_outcome','_bump','_queue_star']:
        chk(f'_record_verdict 保留 {k}', fv and k in fv.co_names)
    chk('verdict 保留 jev AI（普通订单）', fv and 'jev' in fv.co_names)

    # 8. claim_automation: status handler 安全版
    co = get_mod(pyz, toc, 'api_server.claim.claim_automation')
    fst = find_code(co, '_handle_claim_auto_status')
    chk('status handler 有 _errors 保护', fst and any('_errors' in str(c) for c in fst.co_consts))
    chk('status handler 有 recent_runs', fst and any('recent_runs' in str(c) for c in fst.co_consts))
    flk = find_code(co, '_handle_claim_auto_leak')
    chk('leak handler 有 source 读取', flk and any('source' in str(c) for c in flk.co_consts))

    # 9. jev: 云端规则读取（未改动，确认）
    co = get_mod(pyz, toc, 'api_server.jev')
    fj = find_code(co, '_post_systemone')
    chk('jev 读云端 judge_rules', fj and any('judge_rules' in str(c) for c in fj.co_consts))
    chk('jev 用 deepseek-v4-flash', fj and any('deepseek' in str(c) for c in fj.co_consts))

    # 10. 前端 asar
    import zipfile
    # asar 不是 zip，直接读二进制搜关键串
    ad = open(ASAR,'rb').read()
    for label, key in [('自定义订单按钮', b'ar-claim-custom'), ('Tab 切换', b'ar-ts-tab'),
                       ('三栏标签', '自定义订单'.encode()), ('支付链接跳过展开', b"startsWith('zb')"),
                       ('display:none 修复', b'display:none;')]:
        chk(f'asar 含{label}', key in ad)

    # 11. 引导规则金标与端到端防回退门禁（1.1.370 起铁律：禁止用旧 .txt 快照整函数覆盖 _record_verdict）
    try:
        _tests_dir = os.path.join(_self_dir, 'tests')
        if _tests_dir not in _self_sys.path:
            _self_sys.path.insert(0, _tests_dir)
        # 历史构建脚本目录只作兜底，禁止插到最前遮蔽本项目 tests/ 与规则源
        if 'D:/upgrade_343' not in _self_sys.path:
            _self_sys.path.append('D:/upgrade_343')
        import test_pyrt_370_guide as _g370
        import test_pyrt_371_goto as _g371
        import test_pyrt_373_leak as _l373
        import test_pyrt_374_no_manual as _n374
        import test_pyrt_375_negation as _t375
        import test_pyrt_376_tiered_leak as _t376
        import test_pyrt_378_new_order_reconcile as _t378
        import test_pyrt_379_refund_first_charge as _t379
        # 规则源自包含 + 防漂移：唯一权威为本项目 tests/guide_rules_370.py
        import hashlib as _hl
        _rule_local = os.path.join(_tests_dir, 'guide_rules_370.py')
        assert os.path.exists(_rule_local), '规则源缺失：tests/guide_rules_370.py 不存在，门禁不得依赖外部目录'
        assert os.path.dirname(os.path.abspath(_g370.rules.__file__)) == os.path.abspath(_tests_dir), (
            '规则源被外部目录遮蔽：' + _g370.rules.__file__)
        _rule_legacy = 'D:/upgrade_343/guide_rules_370.py'
        if os.path.exists(_rule_legacy):
            _md5 = lambda p: _hl.md5(open(p, 'rb').read()).hexdigest()
            assert _md5(_rule_local) == _md5(_rule_legacy), '规则源漂移：本项目与 upgrade_343 副本不一致，禁止发版'
        _n_g = _g370.run_suite(EXE)
        _n_371 = _g371.run_suite(EXE)
        _l373.run_all(EXE)
        _n_374 = _n374.run_suite(EXE)
        _n_375 = _t375.run_suite(EXE)
        _n_376 = _t376.run_suite(EXE)
        _n_378 = _t378.run_suite(EXE)
        _n_379 = _t379.run_suite(EXE)
        _hp = r'C:/Users/Administrator/AppData/Roaming/zhima-desktop/zhima-hotpatch/pyrt/zhima-pyrt.exe'
        if os.path.exists(_hp) and os.path.abspath(_hp) != os.path.abspath(EXE) and open(_hp, 'rb').read() != open(EXE, 'rb').read():
            _g370.run_suite(_hp)
            _g371.run_suite(_hp)
            _l373.run_all(_hp)
            _n374.run_suite(_hp)
            _t375.run_suite(_hp)
            _t376.run_suite(_hp)
            _t378.run_suite(_hp)
            _t379.run_suite(_hp)
        chk('引导金标+主轮回退冷却+捡漏候选门禁通过', True, f'golden={_n_g},goto={_n_371},leak373=OK,manual374={_n_374}groups,neg375={_n_375}groups,tier376={_n_376}groups,neworder378={_n_378}groups,refundfirst379={_n_379}groups')
    except Exception as _ge:
        chk('引导金标+主轮回退冷却+捡漏候选门禁通过', False, (type(_ge).__name__ + ': ' + str(_ge))[:200])

    # 汇总
    fails = [r for r in results if r[0]=='FAIL']
    print('\n=== 汇总 ===')
    print('总检查', len(results), '通过', len(results)-len(fails), '失败', len(fails))
    for f in fails: print(' FAIL:', f[1], f[2])

if __name__ == '__main__':
    main()
