# -*- coding: utf-8 -*-
"""监控业绩自动化新增 50 轮后暂停并汇总进度。"""
import os as _self_os, sys as _self_sys
_self_dir = _self_os.path.dirname(_self_os.path.abspath(__file__))
if _self_dir not in _self_sys.path:
    _self_sys.path.insert(0, _self_dir)
import sqlite3, json, time, datetime, urllib.request, os

import sys
from patch_io import env_path
DB = env_path('DB', r'C:\Users\Administrator\AppData\Local\芝麻助手\claim_automation.sqlite')
TOKEN_FILE = env_path('TOKEN_FILE', r'C:\Users\Administrator\AppData\Local\芝麻助手\api_token.json')
TARGET = int(sys.argv[1]) if len(sys.argv) > 1 else 50
LOG = r'D:\2026-12-04-23-31-49\monitor_%d_rounds.log' % TARGET
KEYS = ('collected', 'skipped', 'waiting', 'invalid', 'hit', 'renewing',
        'failed', 'evidence', 'evidence_failed', 'registered', 'registered_double',
        'register_failed', 'register_unverified', 'manual')


def log(msg):
    line = datetime.datetime.now().strftime('%H:%M:%S') + ' ' + msg
    print(line, flush=True)
    with open(LOG, 'a', encoding='utf-8') as f:
        f.write(line + '\n')


def get_baseline():
    c = sqlite3.connect(DB)
    rows = c.execute("SELECT run_id, status FROM auto_runs WHERE mode='register' ORDER BY rowid").fetchall()
    c.close()
    return set(r[0] for r in rows)


def get_new_runs(base):
    c = sqlite3.connect(DB)
    rows = c.execute("SELECT run_id, status, stats, started_at, finished_at FROM auto_runs WHERE mode='register' ORDER BY rowid").fetchall()
    c.close()
    return [r for r in rows if r[0] not in base]


def stop_engine():
    tok = json.load(open(TOKEN_FILE, encoding='utf-8'))['token']
    body = json.dumps({'reason': '监控满50轮后暂停'}).encode('utf-8')
    req = urllib.request.Request('http://127.0.0.1:9900/proxy/claim-auto/stop',
                                 data=body,
                                 headers={'Content-Type': 'application/json', 'X-Zhima-Token': tok},
                                 method='POST')
    try:
        r = urllib.request.urlopen(req, timeout=15)
        return 'HTTP %s %s' % (r.status, r.read().decode('utf-8', 'replace')[:300])
    except Exception as e:
        return 'STOP_FAIL %s %s' % (type(e).__name__, str(e)[:120])


def main():
    open(LOG, 'w', encoding='utf-8').write('')
    base = get_baseline()
    log('基准 register run 数: %d，目标新增 %d 轮' % (len(base), TARGET))
    last_report = 0
    start = time.time()
    while True:
        new = get_new_runs(base)
        n = len(new)
        if n - last_report >= 10 or (n >= TARGET and last_report < TARGET):
            log('进度: 新增 %d/%d 轮（已运行 %.1f 分钟）' % (n, TARGET, (time.time() - start) / 60))
            last_report = n
        if n >= TARGET:
            log('达到 %d 轮，执行暂停' % TARGET)
            log('stop 响应: ' + stop_engine())
            break
        if time.time() - start > 3600:
            log('超时 60 分钟，停止监控（未达目标，新增 %d 轮）' % n)
            break
        time.sleep(10)
    # 暂停后等 5 秒再汇总，确保最后一轮落库
    time.sleep(5)
    new = get_new_runs(base)
    tot = {k: 0 for k in KEYS}
    completed = 0
    for run_id, status, stats, started, finished in new:
        try:
            st = json.loads(stats or '{}')
        except Exception:
            st = {}
        for k in KEYS:
            try:
                tot[k] += int(st.get(k) or 0)
            except Exception:
                pass
        if status == 'completed':
            completed += 1
    log('=== 汇总（新增 %d 轮，completed %d）===' % (len(new), completed))
    log('起止: %s ~ %s' % (
        datetime.datetime.fromtimestamp(new[0][3]).strftime('%H:%M:%S') if new and new[0][3] else '-',
        datetime.datetime.fromtimestamp(new[-1][3]).strftime('%H:%M:%S') if new and new[-1][3] else '-'))
    log('累计: ' + ', '.join('%s=%d' % (k, v) for k, v in tot.items() if v))
    c = sqlite3.connect(DB)
    bad = 0
    for (s,) in c.execute("SELECT device_nos FROM auto_customers"):
        try:
            a = json.loads(s or '[]')
        except Exception:
            a = []
        if a and all(len(str(x)) == 1 for x in a):
            bad += 1
    log('坏设备号剩余: %d' % bad)
    c.close()
    log('DONE')


if __name__ == '__main__':
    main()
