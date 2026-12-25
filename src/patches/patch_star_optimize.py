# -*- coding: utf-8 -*-
"""沿用自研 _load_all_stars 的三个关键点并入 q()：
1) 滚轮兜底（scrollTop 不增长时派发真实 WheelEvent）
2) 时间窗早停（已加载最旧一条早于本月 1 日即停）
3) 星标列表内存缓存（5 分钟 TTL，只缓存列表不缓存判定）
"""
import os as _self_os, sys as _self_sys
_self_dir = _self_os.path.dirname(_self_os.path.abspath(__file__))
if _self_dir not in _self_sys.path:
    _self_sys.path.insert(0, _self_dir)
import os, shutil, subprocess, hashlib
from patch_io import env_path

WORK = env_path('WORK', r'D:/asar_check_work')
P = os.path.join(WORK, 'modules', 'automation.bundle.js')
BACKUP = env_path('BACKUP', r'D:/asar_custom_work/modules/automation.bundle.js.bak-before-optimize')
OUT_ASAR = env_path('OUT_ASAR', r'D:/wb_asar_optimize.asar')
OLD_T = 'async function T(e){const t=document.querySelector(".receive-list-box .__panel");if(!t)return!1;const r=w(e).length;return t.scrollTop=t.scrollHeight,l(()=>w(e).length>r,6e3,250)}'
NEW_T = ('async function T(e){const t=document.querySelector(".receive-list-box .__panel");if(!t)return!1;const r=w(e).length;'
         't.scrollTop=t.scrollHeight;if(!await l(()=>w(e).length>r,1500,200)){'
         'try{t.dispatchEvent(new WheelEvent("wheel",{deltaY:900,bubbles:!0,cancelable:!0}));'
         't.dispatchEvent(new WheelEvent("wheel",{deltaY:900,bubbles:!0,cancelable:!0}))}catch(_){}'
         't.scrollTop=t.scrollHeight}return l(()=>w(e).length>r,5e3,250)}')

OLD_HEAD = 'async function q(e,t){const r=p();if(!r)throw new Error("页面 store 不可用");'
NEW_HEAD = ('async function q(e,t){const r=p();if(!r)throw new Error("页面 store 不可用");'
            'if(window.__arStarCache&&Date.now()-window.__arStarCache.at<3e5&&r.state.receive?.lable===u){'
            'const cc=window.__arStarCache.items||[],n=new Set(t),o=new Set,i=[];'
            'for(const x of cc){const k=A(x);if(!k||"::"===k||o.has(k))continue;o.add(k);'
            'if(String(x.openid||"")&&!n.has(String(x.openid||""))){i.push(x);if(i.length>=Math.max(e,240))break}}'
            'return{items:i,scanned:cc.length,exhausted:!1}}')

OLD_LOOP = ('const n=new Set(t),o=new Set,i=[];let a=0,c=0;const CAP=Math.max(e,240);'
            'for(;i.length<CAP&&c<6;){const all=w(r);a=Math.max(a,all.length);'
            'for(const r of all){const t=A(r);if(!t||"::"===t||o.has(t))continue;o.add(t);'
            'const aa=String(r.openid||"");if(aa&&!n.has(aa)){var cc=C(r),tm=Number(cc.last_chat_time_ms)||0;'
            'if(tm>0){var dt=new Date(tm),nw=new Date();if(dt.getFullYear()!==nw.getFullYear()||dt.getMonth()!==nw.getMonth())continue}'
            'i.push(cc);if(i.length>=CAP)break}}if(i.length>=CAP)break;c=await T(r)?0:c+1}')

NEW_LOOP = ('const n=new Set(t),o=new Set,i=[];let a=0,c=0;const CAP=Math.max(e,240);'
            'const _nw=new Date(),_m0=new Date(_nw.getFullYear(),_nw.getMonth(),1).getTime();'
            'for(;i.length<CAP&&c<6;){const all=w(r);a=Math.max(a,all.length);'
            'for(const r of all){const t=A(r);if(!t||"::"===t||o.has(t))continue;o.add(t);'
            'const aa=String(r.openid||"");if(aa&&!n.has(aa)){var cc=C(r),tm=Number(cc.last_chat_time_ms)||0;'
            'if(tm>0){var dt=new Date(tm);if(dt.getFullYear()!==_nw.getFullYear()||dt.getMonth()!==_nw.getMonth())continue}'
            'i.push(cc);if(i.length>=CAP)break}}'
            'if(i.length>=CAP)break;'
            'const _tail=$(all[all.length-1]||{});if(_tail>0&&_tail<_m0)break;'
            'c=await T(r)?0:c+1}'
            'try{window.__arStarCache={at:Date.now(),items:w(r).map(C)}}catch(_){}')


def main():
    d = open(P, encoding='utf-8').read()
    for label, s in [('T', OLD_T), ('HEAD', OLD_HEAD), ('LOOP', OLD_LOOP)]:
        if d.count(s) != 1:
            raise SystemExit(f'{label} 锚点命中 {d.count(s)} 次（期望 1）')
    shutil.copy2(P, BACKUP)
    d = d.replace(OLD_T, NEW_T, 1).replace(OLD_HEAD, NEW_HEAD, 1).replace(OLD_LOOP, NEW_LOOP, 1)
    open(P, 'w', encoding='utf-8').write(d)
    shutil.copy2(P, r'D:/asar_custom_work/modules/automation.bundle.js')
    r = subprocess.run(['node', '--check', P], capture_output=True, text=True)
    print('node --check:', r.returncode, r.stderr[:300])
    if r.returncode != 0:
        raise SystemExit('JS 语法错误')
    print('bundle size', os.path.getsize(P), 'md5', hashlib.md5(open(P, 'rb').read()).hexdigest())


if __name__ == '__main__':
    main()
