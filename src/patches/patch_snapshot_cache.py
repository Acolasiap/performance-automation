# -*- coding: utf-8 -*-
"""快照缓存放宽：加载过 >=200 条即写快照，命中时按 30 分钟 TTL 复用并合并实时首页。"""
import os as _self_os, sys as _self_sys
_self_dir = _self_os.path.dirname(_self_os.path.abspath(__file__))
if _self_dir not in _self_sys.path:
    _self_sys.path.insert(0, _self_dir)
import os, shutil, subprocess, hashlib
from patch_io import env_path

WORK = env_path('WORK', r'D:/asar_check_work')
P = os.path.join(WORK, 'modules', 'automation.bundle.js')
BACKUP = env_path('BACKUP', r'D:/asar_custom_work/modules/automation.bundle.js.bak-before-snapcache')
OUT_ASAR = env_path('OUT_ASAR', r'D:/wb_asar_snapcache.asar')
REPS = [
    ('if(_snap&&_snap.complete&&Date.now()-_snap.at<18e5){',
     'if(_snap&&(_snap.complete||(_snap.items||[]).length>=200)&&Date.now()-_snap.at<18e5){'),
    ('if(_snap.complete){window.__arStarCache=_snap;localStorage.setItem("__arStarCache",JSON.stringify(_snap))}}catch(_){}',
     'if(w(r).length>=200){window.__arStarCache=_snap;localStorage.setItem("__arStarCache",JSON.stringify(_snap))}}catch(_){}'),
]


def main():
    d = open(P, encoding='utf-8').read()
    for old, new in REPS:
        if d.count(old) != 1:
            raise SystemExit(f'锚点命中 {d.count(old)} 次: {old[:100]}')
    shutil.copy2(P, BACKUP)
    for old, new in REPS:
        d = d.replace(old, new, 1)
    open(P, 'w', encoding='utf-8').write(d)
    shutil.copy2(P, r'D:/asar_custom_work/modules/automation.bundle.js')
    r = subprocess.run(['node', '--check', P], capture_output=True, text=True)
    print('node --check:', r.returncode, r.stderr[:300])
    if r.returncode != 0:
        raise SystemExit('JS 语法错误')
    print('bundle md5', hashlib.md5(open(P, 'rb').read()).hexdigest())


if __name__ == '__main__':
    main()
