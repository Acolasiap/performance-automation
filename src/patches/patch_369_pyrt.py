# -*- coding: utf-8 -*-
"""1.1.369 pyrt：防自停与防卡死（基于 367，md5 46797e0aeceba7c8df0c88926253d1a8）。

改动范围严格限定 5 个函数（1.1.368 为中间构建，热更清单未入 GitHub 安装器，统一并入口径发 1.1.369），其余函数 co_code/co_consts/co_names 零改动：
1) claim_store.reset_processing_customers：
   原实现只 UPDATE status='pending'，不改 last_processed_at、不写 outbox，
   云端 _sync_pull 按 LWW 会把本地 pending 重新盖回 processing。
   改为：每行 last_processed_at = max(now, 旧值+1) + queue_sync('customer', ...) 推云，返回成功更新行数。
2) base._reset_in_flight_customers：
   原实现首行 `if self._recheck_scope: return`，导致 recheck/pickup 轮被 stop 时 49 个 processing 永不回收。
   去掉该跳过（单 run 串行，进入收尾时本 run 已结束，不会误放其他 run 的在途客户），并包 try/except 不影响收尾。
3) base._finish_run：
   原正常完成路径未调用 _reset_in_flight_customers，补上调用（保留原收尾/推云/更新 run/日志顺序）。
4) base._fail_run：
   原「收集失败：未找到星标筛选入口 / 列表未渲染完 / 切换星标失败 / 列表加载超时 / store 不可用」直接判整轮 failed。
   改为：180s 窗口内前 4 次拦截并记录日志直接返回（_on_collect 随后立即 return，保持 _collecting=True，
   下一拍 _advance 自动重新下发 collect_customers）；第 5 次或非视图类错误才执行原 fail 收尾。
"""
import sys
import struct
import zlib
import marshal
import hashlib
import types

sys.path[:0] = ['D:/2026-12-04-23-31-49', 'D:/2026-12-04-23-31-49/tests', 'D:/upgrade_343']
from patch_io import env_path, write_output
import patch_custom_v5 as v5
import patch_339_pickup as p339

SRC = env_path('PYRT_367_SRC', r'D:/upgrade_343/out/zhima-pyrt-367.exe')
OUT = env_path('PYRT_369_OUT', r'D:/upgrade_343/out/zhima-pyrt-369.exe')
SRC_MD5 = '46797e0aeceba7c8df0c88926253d1a8'

MOD_STORE = 'api_server.claim.claim_store'
MOD_BASE = 'api_server.claim.runner.base'
MOD_AUTO = 'api_server.claim.claim_automation'

SRC_RESET_STORE = r'''
def reset_processing_customers(self):
    """启动/收尾调用：processing 打回 pending，同步刷新 last_processed_at 并写 outbox，防云端 LWW 盖回（1.1.368）。"""
    stamp = int(_now_seconds() or 0)
    updated = []
    with self._lock:
        with self._connect() as connection:
            rows = connection.execute('SELECT * FROM auto_customers WHERE status = ?', (CUSTOMER_PROCESSING,)).fetchall()
            for row in rows:
                prev = int(row['last_processed_at'] or 0)
                ts = max(stamp, prev + 1)
                cur = connection.execute(
                    'UPDATE auto_customers SET status = ?, last_processed_at = ? WHERE openid = ? AND app_id = ? AND status = ?',
                    (CUSTOMER_PENDING, ts, row['openid'], row['app_id'], CUSTOMER_PROCESSING)
                )
                if int(cur.rowcount or 0) > 0:
                    updated.append((row, ts))
    for row, ts in updated:
        try:
            self.queue_sync('customer', {
                'openid': row['openid'],
                'app_id': row['app_id'],
                'nickname': str(row['nickname'] or ''),
                'device_nos': json.loads(row['device_nos'] or '[]'),
                'status': CUSTOMER_PENDING,
                'first_seen_at': int(row['first_seen_at'] or 0),
                'last_processed_at': ts,
            })
        except Exception:
            pass
    return len(updated)
'''

SRC_RESET_IN_FLIGHT = r'''
def _reset_in_flight_customers(self, phase, reason):
    """收尾回收 processing→pending（1.1.368：不再跳过 recheck/pickup；异常不影响收尾主流程）。"""
    try:
        reset = self._store.reset_processing_customers()
        if reset:
            self._store.log_event(phase, f'{reason}：processing→pending {reset} 个（下一轮会重新收进来）', run_id=self.run_id)
    except Exception:
        pass
'''

SRC_FINISH_RUN = r'''
def _finish_run(self):
    """正常完成收尾（保持原顺序），补一次未结算 processing 回收（1.1.368）。"""
    self._drain_sync()
    self._release_cloud_lock()
    self._finished = True
    self._terminal_status = claim_store.RUN_COMPLETED
    self._reset_in_flight_customers('finish', '本轮完成')
    self._store.update_run(str(self.run_id), status=claim_store.RUN_COMPLETED, stats=self._stats)
    self._store.log_event('finish', f'stats={self._stats}', run_id=str(self.run_id))
'''

SRC_FAIL_RUN = r'''
def _fail_run(self, message):
    """失败收尾（1.1.368）：星标视图未就绪类收集失败在 180s 内前 4 次不判死，交回 _collecting 自动重发收集。"""
    import time as _t
    msg = str(message or '')
    _view_keys = ('星标筛选入口', '列表未渲染完', '不在聊天视图', '切换星标筛选失败', '星标列表加载超时', '页面 store 不可用')
    if msg.startswith('收集失败：') and any(k in msg for k in _view_keys) and self.run_id and not self._finished:
        now = _t.time()
        hist = [float(t) for t in list(getattr(self, '_collect_view_fail_ts', []) or []) if now - float(t) < 180]
        if len(hist) < 4:
            hist.append(now)
            self._collect_view_fail_ts = hist
            try:
                self._store.log_event('collect', f'星标视图未就绪，保持运行并自动重试收集（180s 内第 {len(hist)}/4 次）: {msg[:120]}', run_id=str(self.run_id))
            except Exception:
                pass
            return
        self._collect_view_fail_ts = hist
    self._drain_sync()
    self._release_cloud_lock()
    self._finished = True
    self._terminal_status = claim_store.RUN_FAILED
    self._failure = message
    self._current = None
    self._reset_in_flight_customers('fail', message)
    self._store.update_run(str(self.run_id), status=claim_store.RUN_FAILED, stats=self._stats)
    self._store.log_event('fail', message, run_id=str(self.run_id))
'''



SRC_CLAIM_ENGINE = r"""
def claim_engine():
    global _ENGINE, _RECOVERED
    store = claim_store_instance()
    if _ENGINE is None:
        _ENGINE = runner.ClaimRunEngine(store, log=lambda message: erp.append_proxy_log(message, tag='CLAIM_AUTO'))
    if not _RECOVERED:
        _RECOVERED = True
        try:
            boot_reset = store.reset_processing_customers()
            if boot_reset:
                store.log_event('recover', f'启动回收孤儿 processing→pending {boot_reset} 个（含历史已 stopped 轮次残留）')
        except Exception as _boot_err:
            erp.append_proxy_log(f'启动回收 processing 异常: {_boot_err}', tag='CLAIM_AUTO')
        interrupted = store.active_run()
        if interrupted:
            run_id = str(interrupted['run_id'])
            store.update_run(run_id, status=claim_store.RUN_STOPPED)
            interrupted_handled = store.mark_run_interrupted(run_id)
            reset = store.reset_processing_customers()
            try:
                released = claim_cloud.lock('release')
            except Exception as error:
                released = None
                erp.append_proxy_log(f'释放云端运行锁异常（交给 TTL 兜底）: {error}', tag='CLAIM_AUTO')
            store.log_event('recover', f'进程重启：运行 {run_id} 置为 stopped（已处理 {interrupted_handled} 个，可续跑），processing→pending {reset} 个，释放云端锁={bool(released)}', run_id=run_id)
    return _ENGINE
"""


def compile_fn(src, name):
    ns = {}
    exec(compile('from __future__ import annotations\n' + src.strip(), '<patch_368>', 'exec'), ns)
    return ns[name].__code__


def load_mod(data, mod):
    cp, ps, pl, to, tl, pyver, pylib, entries = v5.parse_exe(data)
    pe = next(e for e in entries if e['name'] == 'PYZ.pyz')
    pyz = data[ps + pe['off']:ps + pe['off'] + pe['clen']]
    magic4 = pyz[4:8]
    assert magic4 == bytes.fromhex('cb0d0d0a')
    tp = struct.unpack('!i', pyz[8:12])[0]
    toc = list(marshal.loads(pyz[tp:]))
    td = dict(toc)
    t, mp, ml = td[mod]
    raw = zlib.decompress(pyz[mp:mp + ml])
    hdr = raw[:16] if raw[:4] == bytes.fromhex('cb0d0d0a') else b''
    return marshal.loads(raw[len(hdr):]), (entries, ps, pyz, toc, pyver, pylib, magic4)


def count_code(co, name):
    n = 0
    for k in co.co_consts:
        if isinstance(k, types.CodeType):
            if k.co_name == name:
                n += 1
            n += count_code(k, name)
    return n


def replace_code_checked(co, name, new_code):
    assert count_code(co, name) == 1, f'{name} count={count_code(co, name)}, expected 1'

    def _rep(c):
        out = []
        for k in c.co_consts:
            if isinstance(k, types.CodeType):
                out.append(new_code if k.co_name == name else _rep(k))
            else:
                out.append(k)
        return c.replace(co_consts=tuple(out))

    return _rep(co)


def assert_only_targets_changed(before, after, targets):
    """除被替换目标函数整棵子树外，其余所有代码节点 code/names/非code常量/varnames 完全不变。"""
    def collect(co, path='', acc=None, skip=False):
        if acc is None:
            acc = {}
        p = path + '/' + co.co_name
        in_target = skip or (co.co_name in targets)
        if not in_target:
            non_code = tuple(x for x in co.co_consts if not isinstance(x, types.CodeType))
            acc.setdefault(p, []).append((co.co_code, co.co_names, co.co_varnames, non_code))
        for k in co.co_consts:
            if isinstance(k, types.CodeType):
                collect(k, p, acc, in_target)
        return acc

    b_map, a_map = collect(before), collect(after)
    for t in targets:
        assert count_code(before, t) == 1 and count_code(after, t) == 1, f'target {t} not unique'
    assert set(b_map.keys()) == set(a_map.keys()), 'non-target code tree paths changed: ' + str(set(b_map) ^ set(a_map))
    for k in b_map:
        assert b_map[k] == a_map[k], f'unexpected collateral change at {k}'


def main():
    data = open(SRC, 'rb').read()
    assert hashlib.md5(data).hexdigest() == SRC_MD5, 'SRC md5 mismatch'

    # 1) claim_store.reset_processing_customers
    co_store, ctx_store = load_mod(data, MOD_STORE)
    new_store_co = compile_fn(SRC_RESET_STORE, 'reset_processing_customers')
    co_store2 = replace_code_checked(co_store, 'reset_processing_customers', new_store_co)
    assert_only_targets_changed(co_store, co_store2, {'reset_processing_customers'})
    data = p339.rebuild(data, MOD_STORE, co_store2, ctx_store[0], ctx_store[1], ctx_store[2], ctx_store[3], ctx_store[4], ctx_store[5], ctx_store[6])

    # 2) base: _reset_in_flight_customers / _finish_run / _fail_run（同一模块一起替换后一次 rebuild）
    co_base, ctx_base = load_mod(data, MOD_BASE)
    co_base2 = replace_code_checked(co_base, '_reset_in_flight_customers', compile_fn(SRC_RESET_IN_FLIGHT, '_reset_in_flight_customers'))
    co_base2 = replace_code_checked(co_base2, '_finish_run', compile_fn(SRC_FINISH_RUN, '_finish_run'))
    co_base2 = replace_code_checked(co_base2, '_fail_run', compile_fn(SRC_FAIL_RUN, '_fail_run'))
    assert_only_targets_changed(co_base, co_base2, {'_reset_in_flight_customers', '_finish_run', '_fail_run'})
    data = p339.rebuild(data, MOD_BASE, co_base2, ctx_base[0], ctx_base[1], ctx_base[2], ctx_base[3], ctx_base[4], ctx_base[5], ctx_base[6])

    # claim_engine: 启动无条件回收孤儿 processing
    co_auto, ctx_auto = load_mod(data, MOD_AUTO)
    new_auto_co = compile_fn(SRC_CLAIM_ENGINE, 'claim_engine')
    co_auto2 = replace_code_checked(co_auto, 'claim_engine', new_auto_co)
    assert_only_targets_changed(co_auto, co_auto2, {'claim_engine'})
    data = p339.rebuild(data, MOD_AUTO, co_auto2, ctx_auto[0], ctx_auto[1], ctx_auto[2], ctx_auto[3], ctx_auto[4], ctx_auto[5], ctx_auto[6])

    # 回读校验字节码已真实写入 PYZ
    import patch_deterministic_guide as v12
    co_s_chk, _ = load_mod(data, MOD_STORE)
    co_b_chk, _ = load_mod(data, MOD_BASE)
    for fn_name in ('reset_processing_customers',):
        f = v12.find_code(co_s_chk, fn_name)
        assert f and f.co_code == new_store_co.co_code, f'{fn_name} bytecode mismatch'
    for fn_name, src, nm in (
        ('_reset_in_flight_customers', SRC_RESET_IN_FLIGHT, '_reset_in_flight_customers'),
        ('_finish_run', SRC_FINISH_RUN, '_finish_run'),
        ('_fail_run', SRC_FAIL_RUN, '_fail_run'),
    ):
        f = v12.find_code(co_b_chk, fn_name)
        assert f and f.co_code == compile_fn(src, nm).co_code, f'{fn_name} bytecode mismatch'

    co_a_chk, _ = load_mod(data, MOD_AUTO)
    import patch_deterministic_guide as _v12
    _f = _v12.find_code(co_a_chk, 'claim_engine')
    assert _f and _f.co_code == new_auto_co.co_code, 'claim_engine bytecode mismatch'

    write_output(OUT, data)
    print('pyrt 369 written', OUT, len(data), 'md5', hashlib.md5(data).hexdigest())


if __name__ == '__main__':
    main()
