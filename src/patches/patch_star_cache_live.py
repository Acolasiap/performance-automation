# -*- coding: utf-8 -*-
"""修复 5 分钟缓存挡住新出现在星标首页的客户：缓存命中时合并实时首页 w(r)。"""
import os as _self_os, sys as _self_sys
_self_dir = _self_os.path.dirname(_self_os.path.abspath(__file__))
if _self_dir not in _self_sys.path:
    _self_sys.path.insert(0, _self_dir)
import os, shutil, subprocess, hashlib
from patch_io import env_path

WORK = env_path('WORK', r'D:/asar_check_work')
P = os.path.join(WORK, 'modules', 'automation.bundle.js')
BACKUP = env_path('BACKUP', r'D:/asar_custom_work/modules/automation.bundle.js.bak-before-cachelive')
OUT_ASAR = env_path('OUT_ASAR', r'D:/wb_asar_cachelive.asar')
OLD = ('if(window.__arStarCache&&Date.now()-window.__arStarCache.at<3e5&&r.state.receive?.lable===u){'
       'const cc=window.__arStarCache.items||[],n=new Set(t),o=new Set,i=[];'
       'for(const x of cc){const k=A(x);if(!k||"::"===k||o.has(k))continue;o.add(k);'
       'if(String(x.openid||"")&&!n.has(String(x.openid||""))){i.push(x);if(i.length>=Math.max(e,240))break}}'
       'return{items:i,scanned:cc.length,exhausted:!1}}')

NEW = ('if(window.__arStarCache&&Date.now()-window.__arStarCache.at<3e5&&r.state.receive?.lable===u){'
       'const cc=window.__arStarCache.items||[],live=w(r),n=new Set(t),o=new Set,i=[];'
       'for(const x of live.concat(cc)){const k=A(x);if(!k||"::"===k||o.has(k))continue;o.add(k);'
       'const tm=Number($(x))||0;if(tm>0){const dd=new Date(tm),nw=new Date();'
       'if(dd.getFullYear()!==nw.getFullYear()||dd.getMonth()!==nw.getMonth())continue}'
       'if(String(x.openid||"")&&!n.has(String(x.openid||""))){i.push(x);if(i.length>=Math.max(e,240))break}}'
       'return{items:i,scanned:Math.max(cc.length,live.length),exhausted:!1}}')


def main():
    d = open(P, encoding='utf-8').read()
    if d.count(OLD) != 1:
        raise SystemExit(f'缓存分支锚点命中 {d.count(OLD)} 次')
    shutil.copy2(P, BACKUP)
    d = d.replace(OLD, NEW, 1)
    open(P, 'w', encoding='utf-8').write(d)
    shutil.copy2(P, r'D:/asar_custom_work/modules/automation.bundle.js')
    r = subprocess.run(['node', '--check', P], capture_output=True, text=True)
    print('node --check:', r.returncode, r.stderr[:300])
    if r.returncode != 0:
        raise SystemExit('JS 语法错误')
    print('bundle md5', hashlib.md5(open(P, 'rb').read()).hexdigest())


if __name__ == '__main__':
    main()
