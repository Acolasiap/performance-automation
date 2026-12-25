# -*- coding: utf-8 -*-
"""系统性修复星标收集覆盖：
1) 移除时间窗早停（列表按 response_second 排序，不是时间倒序，早停会误截断）
2) CAP 240→400、连续无新增 6→10，真正滚到列表尽头（覆盖全部星标）
3) 缓存只存全量列表（>=200 条），TTL 5min→60s，命中时仍合并实时首页
"""
import os as _self_os, sys as _self_sys
_self_dir = _self_os.path.dirname(_self_os.path.abspath(__file__))
if _self_dir not in _self_sys.path:
    _self_sys.path.insert(0, _self_dir)
import os, shutil, subprocess, hashlib
from patch_io import env_path

WORK = env_path('WORK', r'D:/asar_check_work')
P = os.path.join(WORK, 'modules', 'automation.bundle.js')
BACKUP = env_path('BACKUP', r'D:/asar_custom_work/modules/automation.bundle.js.bak-before-full')
OUT_ASAR = env_path('OUT_ASAR', r'D:/wb_asar_full.asar')
REPS = [
    ('window.__arStarCache&&Date.now()-window.__arStarCache.at<3e5&&r.state.receive?.lable===u',
     'window.__arStarCache&&Date.now()-window.__arStarCache.at<6e4&&(window.__arStarCache.items||[]).length>=200&&r.state.receive?.lable===u'),
    ('const CAP=Math.max(e,240);const _nw=new Date(),_m0=new Date(_nw.getFullYear(),_nw.getMonth(),1).getTime();for(;i.length<CAP&&c<6;)',
     'const CAP=Math.max(e,400);const _nw=new Date();for(;i.length<CAP&&c<10;)'),
    ('if(i.length>=CAP)break;const _tail=$(all[all.length-1]||{});if(_tail>0&&_tail<_m0)break;c=await T(r)?0:c+1}',
     'if(i.length>=CAP)break;c=await T(r)?0:c+1}'),
    ('try{window.__arStarCache={at:Date.now(),items:w(r).map(C)}}catch(_){}',
     'try{if(w(r).length>=200)window.__arStarCache={at:Date.now(),items:w(r).map(C)}}catch(_){}'),
    ('if(i.length>=Math.max(e,240))break}}return{items:i,scanned:Math.max(cc.length,live.length),exhausted:!1}',
     'if(i.length>=Math.max(e,400))break}}return{items:i,scanned:Math.max(cc.length,live.length),exhausted:!1}'),
]


def main():
    d = open(P, encoding='utf-8').read()
    for old, new in REPS:
        if d.count(old) != 1:
            raise SystemExit(f'锚点命中 {d.count(old)} 次: {old[:80]}')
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
