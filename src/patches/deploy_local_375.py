# -*- coding: utf-8 -*-
"""1.1.375 本机部署：只换 pyrt（热更+安装目录）与三处 VERSION，automation.bundle.js 沿用 1.1.374 已验证版本。"""
import os
import time
import json
import shutil
import hashlib
import sqlite3
import subprocess
import urllib.request

VERSION = '1.1.375'
PYRT_NEW = r'D:/upgrade_343/out/zhima-pyrt-375.exe'
EXPECT_PYRT_MD5 = '65b16f02dcf49c5f068cf05ca0c857df'
EXPECT_AUTO374_MD5 = '0489f03ebca1bdf0a1e0606b47fdd8f9'

HOT = r'C:/Users/Administrator/AppData/Roaming/zhima-desktop/zhima-hotpatch'
RES = r'C:/Users/Administrator/AppData/Local/Programs/回声工作台-veb354419c1/回声工作台/zhima-desktop/resources'
WS = r'D:/2026-12-04-23-31-49'
DB = r'C:/Users/Administrator/AppData/Local/芝麻助手/claim_automation.sqlite'

TARGETS = [
    (os.path.join(HOT, 'pyrt', 'zhima-pyrt.exe'), PYRT_NEW),
    (os.path.join(RES, 'pyrt', 'zhima-pyrt.exe'), PYRT_NEW),
]


def md5_file(p):
    return hashlib.md5(open(p, 'rb').read()).hexdigest()


def atomic_write(dst, data_bytes):
    tmp = dst + '.new375'
    with open(tmp, 'wb') as f:
        f.write(data_bytes)
    os.replace(tmp, dst)


def procs_running():
    ids = []
    for im in ('zhima-pyrt.exe', '客服小助手.exe'):
        r = subprocess.run(['tasklist', '/NH', '/FO', 'CSV', '/FI', f'IMAGENAME eq {im}'], capture_output=True, text=True, timeout=15)
        for line in (r.stdout or '').splitlines():
            parts = [x.strip('"') for x in line.split('","')]
            if len(parts) >= 2 and parts[0].lower() == im.lower() and parts[1].isdigit():
                ids.append(int(parts[1]))
    return sorted(set(ids))


def main():
    assert md5_file(PYRT_NEW) == EXPECT_PYRT_MD5, f'PYRT_NEW md5 mismatch: {md5_file(PYRT_NEW)}'
    hot_auto = os.path.join(HOT, 'modules', 'automation.bundle.js')
    assert md5_file(hot_auto) == EXPECT_AUTO374_MD5, f'hot automation.bundle.js not expected 374 version: {md5_file(hot_auto)}'
    print('expected pyrt md5:', EXPECT_PYRT_MD5, 'automation(keep 374) md5:', EXPECT_AUTO374_MD5, flush=True)

    ts = time.strftime('%Y%m%d_%H%M%S')
    db_bak = rf'C:/Users/Administrator/AppData/Local/芝麻助手/claim_automation.bak-before-375-{ts}.sqlite'
    src = sqlite3.connect(DB, timeout=20)
    dst = sqlite3.connect(db_bak)
    src.backup(dst)
    dst.close()
    src.close()
    print('SQLite online backup OK:', db_bak, os.path.getsize(db_bak), flush=True)

    backups = {}
    for dst_p, _ in TARGETS + [(os.path.join(HOT, 'VERSION'), None), (os.path.join(RES, 'VERSION'), None), (os.path.join(WS, 'VERSION'), None)]:
        bak = dst_p + '.bak-before-375'
        if os.path.isfile(dst_p):
            shutil.copy2(dst_p, bak)
            backups[dst_p] = bak
    print(f'backed up {len(backups)} files', flush=True)

    print('stopping client processes...', flush=True)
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
    print('remaining processes:', procs_running(), flush=True)
    assert not procs_running(), 'processes still running before replace'

    try:
        for dst_p, src_p in TARGETS:
            atomic_write(dst_p, open(src_p, 'rb').read())
            print('replaced:', dst_p, flush=True)
        for vp in (os.path.join(HOT, 'VERSION'), os.path.join(RES, 'VERSION'), os.path.join(WS, 'VERSION')):
            atomic_write(vp, VERSION.encode('ascii'))
            print('version written:', vp, flush=True)
        for dst_p, src_p in TARGETS:
            assert md5_file(dst_p) == md5_file(src_p)
        assert md5_file(hot_auto) == EXPECT_AUTO374_MD5
        print('all file md5 verified', flush=True)
    except Exception as e:
        print('REPLACE FAILED, rolling back:', e, flush=True)
        for dst_p, bak in backups.items():
            atomic_write(dst_p, open(bak, 'rb').read())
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
        raise RuntimeError('API did not come up within 120s after 1.1.375 deploy')


if __name__ == '__main__':
    main()
