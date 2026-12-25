# -*- coding: utf-8 -*-
"""系统性重构 q()：沿用自研「全量快照 + 复用」机制。
- 首次滚到星标列表真正尽头（连续 8 次无新增 / 最多 120 页），缓存全量快照到 window + localStorage（30 分钟 TTL）
- 后续轮次直接复用快照 + 合并实时首页，不再每轮重滚 2873 条
- 不再用 CAP=400 截断，按「本月 + skip_ids」过滤后一次返回全部活跃星标
"""
import os as _self_os, sys as _self_sys
_self_dir = _self_os.path.dirname(_self_os.path.abspath(__file__))
if _self_dir not in _self_sys.path:
    _self_sys.path.insert(0, _self_dir)
import os, shutil, subprocess, hashlib
from patch_io import env_path

WORK = env_path('WORK', r'D:/asar_check_work')
P = os.path.join(WORK, 'modules', 'automation.bundle.js')
BACKUP = env_path('BACKUP', r'D:/asar_custom_work/modules/automation.bundle.js.bak-before-snapshot')
OUT_ASAR = env_path('OUT_ASAR', r'D:/wb_asar_snapshot.asar')
OLD_CACHE = ('if(window.__arStarCache&&Date.now()-window.__arStarCache.at<6e4&&(window.__arStarCache.items||[]).length>=200&&r.state.receive?.lable===u){'
             'const cc=window.__arStarCache.items||[],live=w(r),n=new Set(t),o=new Set,i=[];'
             'for(const x of live.concat(cc)){const k=A(x);if(!k||"::"===k||o.has(k))continue;o.add(k);'
             'const tm=Number($(x))||0;if(tm>0){const dd=new Date(tm),nw=new Date();'
             'if(dd.getFullYear()!==nw.getFullYear()||dd.getMonth()!==nw.getMonth())continue}'
             'if(String(x.openid||"")&&!n.has(String(x.openid||""))){i.push(x);if(i.length>=Math.max(e,400))break}}'
             'return{items:i,scanned:Math.max(cc.length,live.length),exhausted:!1}}')

NEW_CACHE = ('if(r.state.receive?.lable===u){'
             'let _snap=window.__arStarCache;'
             'if(!_snap||Date.now()-_snap.at>=18e5){try{const _s=localStorage.getItem("__arStarCache");'
             'if(_s){const _j=JSON.parse(_s);if(_j&&_j.complete&&Date.now()-_j.at<18e5)_snap=_j}}catch(_){}}'
             'if(_snap&&_snap.complete&&Date.now()-_snap.at<18e5){'
             'const cc=_snap.items||[],live=w(r),n=new Set(t),o=new Set,i=[];'
             'const _nw=new Date();'
             'for(const x of live.concat(cc)){const k=A(x);if(!k||"::"===k||o.has(k))continue;o.add(k);'
             'const tm=Number($(x))||0;if(tm>0){const dd=new Date(tm);'
             'if(dd.getFullYear()!==_nw.getFullYear()||dd.getMonth()!==_nw.getMonth())continue}'
             'if(String(x.openid||"")&&!n.has(String(x.openid||"")))i.push(x)}'
             'return{items:i,scanned:Math.max(cc.length,live.length),exhausted:!1}}}')

OLD_LOOP = ('const n=new Set(t),o=new Set,i=[];let a=0,c=0;const CAP=Math.max(e,400);const _nw=new Date();'
            'for(;i.length<CAP&&c<10;){const all=w(r);a=Math.max(a,all.length);'
            'for(const r of all){const t=A(r);if(!t||"::"===t||o.has(t))continue;o.add(t);'
            'const aa=String(r.openid||"");if(aa&&!n.has(aa)){var cc=C(r),tm=Number(cc.last_chat_time_ms)||0;'
            'if(tm>0){var dt=new Date(tm);if(dt.getFullYear()!==_nw.getFullYear()||dt.getMonth()!==_nw.getMonth())continue}'
            'i.push(cc);if(i.length>=CAP)break}}if(i.length>=CAP)break;c=await T(r)?0:c+1}'
            'try{if(w(r).length>=200)window.__arStarCache={at:Date.now(),items:w(r).map(C)}}catch(_){}')

NEW_LOOP = ('const n=new Set(t),o=new Set,i=[];let a=0,c=0,pg=0;const _nw=new Date();'
            'for(;c<8&&pg<120;){pg++;const all=w(r);a=Math.max(a,all.length);'
            'for(const r of all){'
            'const t=A(r);if(!t||"::"===t||o.has(t))continue;o.add(t);'
            'const aa=String(r.openid||"");if(aa&&!n.has(aa)){var cc=C(r),tm=Number(cc.last_chat_time_ms)||0;'
            'if(tm>0){var dt=new Date(tm);if(dt.getFullYear()!==_nw.getFullYear()||dt.getMonth()!==_nw.getMonth())continue}'
            'i.push(cc)}}c=await T(r)?0:c+1}'
            'try{const _snap={at:Date.now(),complete:c<8&&pg<120,items:w(r).map(C)};'
            'if(_snap.complete){window.__arStarCache=_snap;localStorage.setItem("__arStarCache",JSON.stringify(_snap))}}catch(_){}')

REPS = [(OLD_CACHE, NEW_CACHE), (OLD_LOOP, NEW_LOOP)]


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
