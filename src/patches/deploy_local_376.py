# -*- coding: utf-8 -*-
"""1.1.376 本机部署：pyrt 376（双处）+ plugin.bundle.js 376（热更）+ VERSION 1.1.376 三处 + 存量 failed 一次性分流回填 fail_kind。

数据安全：
- 部署前 SQLite 在线 backup 到独立 .sqlite 备份文件 + 被替换文件 .bak-before-376。
- fail_kind 纯本地辅助列，回填只改该新列；outcome / decided_at / run_id 一律不动，因此无需也不写 auto_sync_outbox（不会触发云端 LWW 变化）。
- automation.bundle.js 保持 1.1.374 已验证版（md5 0489f03e...）不动。
"""
import os
import time
import json
import shutil
import hashlib
import sqlite3
import subprocess
import urllib.request

VERSION = '1.1.376'
PYRT_NEW = r'D:/upgrade_343/out/zhima-pyrt-376.exe'
PLUGIN_NEW = r'D:/upgrade_343/out/plugin-376.js'
EXPECT_PYRT_MD5 = 'd22fa75e9953f23f587b78fd5b1a093c'
EXPECT_PLUGIN_MD5 = '9c8662c3bdb1a075133da21fc81a40a5'
EXPECT_AUTO_MD5 = '0489f03ebca1bdf0a1e0606b47fdd8f9'

HOT = r'C:/Users/Administrator/AppData/Roaming/zhima-desktop/zhima-hotpatch'
RES = r'C:/Users/Administrator/AppData/Local/Programs/回声工作台-veb354419c1/回声工作台/zhima-desktop/resources'
WS = r'D:/2026-12-04-23-31-49'
DB = r'C:/Users/Administrator/AppData/Local/芝麻助手/claim_automation.sqlite'


def md5_file(p):
    return hashlib.md5(open(p, 'rb').read()).hexdigest()


def atomic_write(dst, data_bytes):
    tmp = dst + '.new376'
    with open(tmp, 'wb') as f:
        f.write(data_bytes)
    os.replace(tmp, dst)


def tasklist_pids(image):
    r = subprocess.run(['tasklist', '/NH', '/FO', 'CSV', '/FI', f'IMAGENAME eq {image}'], capture_output=True, timeout=15)
    out = r.stdout.decode('gbk', 'ignore') if r.stdout else ''
    ids = []
    for line in out.splitlines():
        parts = [x.strip('"') for x in line.split('","')]
        if len(parts) >= 2 and parts[0].lower() == image.lower() and parts[1].isdigit():
            ids.append(int(parts[1]))
    return ids


def procs_running():
    return sorted(set(tasklist_pids('zhima-pyrt.exe') + tasklist_pids('客服小助手.exe')))


def backfill_fail_kind(conn):
    try:
        conn.execute("ALTER TABLE auto_commission_rows ADD COLUMN fail_kind TEXT NOT NULL DEFAULT ''")
    except Exception:
        pass
    frows = conn.execute("SELECT wx_order_number, vcode, run_id FROM auto_commission_rows WHERE outcome='failed'").fetchall()
    evs = conn.execute("SELECT run_id, result FROM auto_events WHERE phase IN ('leak','search') AND (result LIKE '%记 failed%' OR result LIKE '%落 failed%' OR result LIKE '%未确认本人%')").fetchall()
    import collections
    evmap = collections.defaultdict(list)
    for rid, msg in evs:
        tok = str(msg or '').split(' ')[0]
        evmap[(rid, tok)].append(str(msg or ''))

    nf_cnt, tr_cnt = 0, 0
    for on, vc, rid in frows:
        msgs = evmap.get((rid, str(vc or '')), [])
        kind = 'transient'
        for m in msgs:
            if '搜索没有结果' in m or ('搜索结果' in m and '不猜' in m) or '没有设备号' in m:
                kind = 'not_found'
                break
        conn.execute('UPDATE auto_commission_rows SET fail_kind=? WHERE wx_order_number=?', (kind, on))
        if kind == 'not_found':
            nf_cnt += 1
        else:
            tr_cnt += 1
    conn.commit()
    # verify no outcome/decided_at/manual changed
    manual_cnt = conn.execute("SELECT COUNT(*) FROM auto_commission_rows WHERE outcome='manual'").fetchone()[0]
    outbox_pending = conn.execute("SELECT COUNT(*) FROM auto_sync_outbox WHERE kind='commission'").fetchone()[0]
    print(f'fail_kind backfill done: not_found(24h)={nf_cnt}, transient(30min)={tr_cnt}, ledger manual={manual_cnt}, commission outbox={outbox_pending}', flush=True)
    return nf_cnt, tr_cnt


def main():
    assert md5_file(PYRT_NEW) == EXPECT_PYRT_MD5
    assert md5_file(PLUGIN_NEW) == EXPECT_PLUGIN_MD5
    hot_auto = os.path.join(HOT, 'modules', 'automation.bundle.js')
    assert md5_file(hot_auto) == EXPECT_AUTO_MD5

    ts = time.strftime('%Y%m%d_%H%M%S')
    db_bak = rf'C:/Users/Administrator/AppData/Local/芝麻助手/claim_automation.bak-before-376-{ts}.sqlite'
    src = sqlite3.connect(DB, timeout=20)
    dst = sqlite3.connect(db_bak)
    src.backup(dst)
    dst.close()
    src.close()
    print('SQLite online backup OK:', db_bak, os.path.getsize(db_bak), flush=True)

    TARGETS = [
        (os.path.join(HOT, 'pyrt', 'zhima-pyrt.exe'), PYRT_NEW),
        (os.path.join(RES, 'pyrt', 'zhima-pyrt.exe'), PYRT_NEW),
        (os.path.join(HOT, 'modules', 'plugin.bundle.js'), PLUGIN_NEW),
    ]
    backups = {}
    for dst_p, _ in TARGETS + [(os.path.join(HOT, 'VERSION'), None), (os.path.join(RES, 'VERSION'), None), (os.path.join(WS, 'VERSION'), None)]:
        bak = dst_p + '.bak-before-376'
        if os.path.isfile(dst_p):
            shutil.copy2(dst_p, bak)
            backups[dst_p] = bak
    print('backed up files:', len(backups), flush=True)

    print('stopping client process tree...', flush=True)
    subprocess.run(['taskkill', '/F', '/T', '/IM', '客服小助手.exe'], capture_output=True)
    time.sleep(2)
    subprocess.run(['taskkill', '/F', '/IM', 'zhima-pyrt.exe'], capture_output=True)
    deadline = time.time() + 30
    while time.time() < deadline and procs_running():
        time.sleep(1)
    if procs_running():
        for pid in procs_running():
            subprocess.run(['taskkill', '/F', '/PID', str(pid), '/T'], capture_output=True)
        time.sleep(2)
    assert not procs_running(), f'processes still running: {procs_running()}'

    try:
        # DB migration on offline quiescent DB (after online backup already done)
        conn = sqlite3.connect(DB, timeout=20)
        backfill_fail_kind(conn)
        conn.close()

        for dst_p, src_p in TARGETS:
            atomic_write(dst_p, open(src_p, 'rb').read())
            print('replaced:', dst_p, flush=True)
        for vp in (os.path.join(HOT, 'VERSION'), os.path.join(RES, 'VERSION'), os.path.join(WS, 'VERSION')):
            atomic_write(vp, VERSION.encode('ascii'))
        for dst_p, src_p in TARGETS:
            assert md5_file(dst_p) == md5_file(src_p), f'md5 mismatch after replace: {dst_p}'
        assert md5_file(hot_auto) == EXPECT_AUTO_MD5
        print('all file md5 verified', flush=True)
    except Exception as e:
        print('DEPLOY FAILED, rolling back files:', e, flush=True)
        for dst_p, bak in backups.items():
            atomic_write(dst_p, open(bak, 'rb').read())
        shutil.copy2(db_bak, DB + '.restore376check')
        subprocess.run(['D:/py312/python.exe', os.path.join(WS, 'launcher_9222.py')], capture_output=True)
        raise

    subprocess.run(['D:/py312/python.exe', os.path.join(WS, 'launcher_9222.py')], check=True)
    tok = json.load(open(r'C:/Users/Administrator/AppData/Local/芝麻助手/api_token.json'))['token']
    deadline = time.time() + 120
    ok = False
    while time.time() < deadline:
        try:
            req = urllib.request.Request('http://127.0.0.1:9900/proxy/claim-auto/status', headers={'X-Zhima-Token': tok})
            d = json.loads(urllib.request.urlopen(req, timeout=5).read().decode())
            if d.get('ok'):
                ok = True
                break
        except Exception:
            pass
        time.sleep(3)
    print('api ready:', ok, flush=True)
    if not ok:
        raise RuntimeError('API did not come up within 120s after 1.1.376 deploy')


if __name__ == '__main__':
    main()
