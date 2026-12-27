# -*- coding: utf-8 -*-
"""1.1.378 本机部署：换 pyrt 378（判定后新单回炉/元数据刷新/实时查单优先）+ 保持 automation377/plugin377 + 三处 VERSION。"""
import os
import time
import json
import shutil
import hashlib
import sqlite3
import subprocess
import urllib.request

VERSION = '1.1.378'
PYRT_SRC = r'D:/upgrade_343/out/zhima-pyrt-378.exe'
AUTO_NEW = r'D:/upgrade_343/out/automation-377.js'
PLUGIN_NEW = r'D:/upgrade_343/out/plugin-377.js'
EXPECT_PYRT_MD5 = '55f21fc07cb8c4285b580c73bec7b4e9'
EXPECT_AUTO_MD5 = '8541153107f1777b628a0ae400bc838e'
EXPECT_PLUGIN_MD5 = 'd06447555a75520538b4d2cf31d72308'

HOT = r'C:/Users/Administrator/AppData/Roaming/zhima-desktop/zhima-hotpatch'
RES = r'C:/Users/Administrator/AppData/Local/Programs/回声工作台-veb354419c1/回声工作台/zhima-desktop/resources'
WS = r'D:/2026-12-04-23-31-49'
DB = r'C:/Users/Administrator/AppData/Local/芝麻助手/claim_automation.sqlite'


def md5_file(p):
    return hashlib.md5(open(p, 'rb').read()).hexdigest()


def atomic_write(dst, data_bytes):
    tmp = dst + '.new378'
    with open(tmp, 'wb') as f:
        f.write(data_bytes)
    os.replace(tmp, dst)


def pids(image):
    r = subprocess.run(['tasklist', '/NH', '/FO', 'CSV', '/FI', f'IMAGENAME eq {image}'], capture_output=True, timeout=15)
    out = r.stdout.decode('gbk', 'ignore') if r.stdout else ''
    res = []
    for line in out.splitlines():
        parts = [x.strip('"') for x in line.split('","')]
        if len(parts) >= 2 and parts[0].lower() == image.lower() and parts[1].isdigit():
            res.append(int(parts[1]))
    return res


def running_procs():
    return sorted(set(pids('zhima-pyrt.exe') + pids('客服小助手.exe')))


def main():
    assert md5_file(PYRT_SRC) == EXPECT_PYRT_MD5
    assert md5_file(AUTO_NEW) == EXPECT_AUTO_MD5
    assert md5_file(PLUGIN_NEW) == EXPECT_PLUGIN_MD5

    ts = time.strftime('%Y%m%d_%H%M%S')
    db_bak = rf'C:/Users/Administrator/AppData/Local/芝麻助手/claim_automation.bak-before-378-{ts}.sqlite'
    s = sqlite3.connect(DB, timeout=20)
    d = sqlite3.connect(db_bak)
    s.backup(d)
    d.close()
    s.close()
    print('SQLite backup OK:', db_bak, flush=True)

    targets = [
        (os.path.join(HOT, 'pyrt', 'zhima-pyrt.exe'), PYRT_SRC),
        (os.path.join(RES, 'pyrt', 'zhima-pyrt.exe'), PYRT_SRC),
        (os.path.join(HOT, 'modules', 'automation.bundle.js'), AUTO_NEW),
        (os.path.join(HOT, 'modules', 'plugin.bundle.js'), PLUGIN_NEW),
    ]
    baks = {}
    for dp, _ in targets + [(os.path.join(HOT, 'VERSION'), None), (os.path.join(RES, 'VERSION'), None), (os.path.join(WS, 'VERSION'), None)]:
        bp = dp + '.bak-before-378'
        if os.path.isfile(dp):
            shutil.copy2(dp, bp)
            baks[dp] = bp

    subprocess.run(['taskkill', '/F', '/T', '/IM', '客服小助手.exe'], capture_output=True)
    time.sleep(2)
    subprocess.run(['taskkill', '/F', '/IM', 'zhima-pyrt.exe'], capture_output=True)
    deadline = time.time() + 30
    while time.time() < deadline and running_procs():
        time.sleep(1)
    assert not running_procs(), f'still running: {running_procs()}'

    try:
        for dp, sp in targets:
            atomic_write(dp, open(sp, 'rb').read())
        for vp in (os.path.join(HOT, 'VERSION'), os.path.join(RES, 'VERSION'), os.path.join(WS, 'VERSION')):
            atomic_write(vp, VERSION.encode('ascii'))
        for dp, sp in targets:
            assert md5_file(dp) == md5_file(sp)
        print('all 4 target files replaced & md5 verified, VERSION=1.1.378', flush=True)
    except Exception as e:
        print('ROLLBACK:', e, flush=True)
        for dp, bp in baks.items():
            atomic_write(dp, open(bp, 'rb').read())
        subprocess.run(['D:/py312/python.exe', os.path.join(WS, 'launcher_9222.py')], capture_output=True)
        raise

    subprocess.run(['D:/py312/python.exe', os.path.join(WS, 'launcher_9222.py')], check=True)
    tok = json.load(open(r'C:/Users/Administrator/AppData/Local/芝麻助手/api_token.json'))['token']
    deadline = time.time() + 120
    ok = False
    while time.time() < deadline:
        try:
            req = urllib.request.Request('http://127.0.0.1:9900/proxy/claim-auto/status', headers={'X-Zhima-Token': tok})
            j = json.loads(urllib.request.urlopen(req, timeout=5).read().decode())
            if j.get('ok'):
                ok = True
                break
        except Exception:
            pass
        time.sleep(3)
    print('api ready:', ok, flush=True)
    assert ok, 'API not ready after deploy'


if __name__ == '__main__':
    main()
