# -*- coding: utf-8 -*-
"""批量上传台账截图到云端 ledger_shots 表。
网页输入设备号即可查到截图。支持增量（已存在的跳过）。
用法: python upload_ledger_shots.py [--limit N]
"""
import os as _self_os, sys as _self_sys
_self_dir = _self_os.path.dirname(_self_os.path.abspath(__file__))
if _self_dir not in _self_sys.path:
    _self_sys.path.insert(0, _self_dir)
import sys, os, json, sqlite3, base64, urllib.request, urllib.error, time
from patch_io import env_path

LEDGER = env_path('LEDGER', r'C:/Users/Administrator/AppData/Roaming/own-workbench/data/workbench.sqlite3')
SHOT_DIR = env_path('SHOT_DIR', r'C:/Users/Administrator/AppData/Roaming/own-workbench/data/claim_screenshots')
INTERNAL_DB = env_path('INTERNAL_DB', r'C:/Users/Administrator/AppData/Local/芝麻助手/claim_automation.sqlite')
EP = 'https://performance-case-library.app.workbuddy.host'
PK = 'wbpk_wmgtIgB5meuQf8iGvpvHcE_2YzjsRSWMs7QYTnW7JbpKF036qsW2yyP'
HDR = {'x-wb-webapp-access-key': PK, 'Content-Type': 'application/json', 'Prefer': 'return=minimal'}

def get_existing():
    req = urllib.request.Request(EP + '/.cloud/database/rest/ledger_shots?select=device_no,order_no&limit=5000', headers=HDR)
    r = urllib.request.urlopen(req, timeout=20)
    rows = json.loads(r.read().decode())
    return {(x['device_no'], x.get('order_no') or '') for x in rows}

def get_ledger_shots():
    c = sqlite3.connect(f'file:{LEDGER}?mode=ro', uri=True)
    rows = c.execute("SELECT device_no, order_no, evidence FROM claim_candidates WHERE evidence LIKE '%screenshots%' ORDER BY created_at DESC").fetchall()
    c.close()
    out = {}
    for dev, order, ev in rows:
        if not dev: continue
        try:
            shots = json.loads(ev).get('screenshots') or []
        except Exception:
            continue
        if not shots: continue
        key = (dev, order or '')
        if key in out: continue
        fp = os.path.join(SHOT_DIR, shots[0]['file'])
        if os.path.exists(fp):
            out[key] = fp
    return out

def get_internal_shots():
    """内置引擎(9900)提交的截图：auto_claims.screenshot_path。"""
    if not os.path.exists(INTERNAL_DB): return {}
    c = sqlite3.connect(f'file:{INTERNAL_DB}?mode=ro', uri=True)
    rows = c.execute("SELECT device_no, order_no, screenshot_path FROM auto_claims WHERE screenshot_path IS NOT NULL AND screenshot_path!=''").fetchall()
    c.close()
    out = {}
    for dev, order, fp in rows:
        if not dev or not fp or not os.path.exists(fp): continue
        key = (dev, order or '')
        if key in out: continue
        out[key] = fp
    return out

def upload(dev, order, fp):
    raw = open(fp, 'rb').read()
    b64 = 'data:image/png;base64,' + base64.b64encode(raw).decode()
    body = json.dumps({'device_no': dev, 'order_no': order or None, 'image_url': b64}).encode()
    req = urllib.request.Request(EP + '/.cloud/database/rest/ledger_shots', data=body, headers=HDR)
    r = urllib.request.urlopen(req, timeout=30)
    return r.status

def main():
    limit = None
    if '--limit' in sys.argv:
        limit = int(sys.argv[sys.argv.index('--limit') + 1])
    print('读取云端已有记录...')
    existing = get_existing()
    print(f'云端已有 {len(existing)} 条')
    print('扫描台账截图...')
    shots = get_ledger_shots()
    print(f'自研台账有 {len(shots)} 条唯一(设备+订单)截图')
    print('扫描内置引擎截图...')
    internal = get_internal_shots()
    print(f'内置引擎有 {len(internal)} 条截图')
    for k, v in internal.items():
        if k not in shots: shots[k] = v
    print(f'合并后共 {len(shots)} 条')
    todo = [(k, v) for k, v in shots.items() if k not in existing]
    if limit: todo = todo[:limit]
    print(f'待上传 {len(todo)} 条')
    ok = fail = 0
    t0 = time.time()
    for i, ((dev, order), fp) in enumerate(todo, 1):
        try:
            upload(dev, order, fp); ok += 1
        except urllib.error.HTTPError as e:
            if e.code == 409: ok += 1  # 已存在
            else: fail += 1; print(f'  [{i}] FAIL {dev} HTTP {e.code}')
        except Exception as e:
            fail += 1; print(f'  [{i}] FAIL {dev} {str(e)[:50]}')
        if i % 20 == 0:
            print(f'  进度 {i}/{len(todo)} 成功{ok} 失败{fail} 用时{round(time.time()-t0)}秒')
    print(f'完成: 成功{ok} 失败{fail} 总用时{round(time.time()-t0)}秒')

if __name__ == '__main__':
    main()
