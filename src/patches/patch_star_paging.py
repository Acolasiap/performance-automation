# -*- coding: utf-8 -*-
"""前端收集改造：星标列表有界滚动加载全部页（最多 12 轮 / 240 条），解决只读首页 30 条漏客户。"""
import os as _self_os, sys as _self_sys
_self_dir = _self_os.path.dirname(_self_os.path.abspath(__file__))
if _self_dir not in _self_sys.path:
    _self_sys.path.insert(0, _self_dir)
import os, shutil, subprocess, hashlib
from patch_io import env_path

WORK = env_path('WORK', r'D:/asar_check_work')
P = os.path.join(WORK, 'modules', 'automation.bundle.js')
BACKUP = env_path('BACKUP', r'D:/asar_custom_work/modules/automation.bundle.js.bak-before-paging')
OUT_ASAR = env_path('OUT_ASAR', r'D:/wb_asar_paging.asar')
OLD_COLLECT = """const n=new Set(t),o=new Set,i=[];let a=0,c=0;const all=w(r);a=all.length;for(const r of all){if(i.length>=e)break;const t=A(r);if(!t||"::"===t||o.has(t))continue;o.add(t);const aa=String(r.openid||"");if(aa&&!n.has(aa)){var cc=C(r),tm=Number(cc.last_chat_time_ms)||0;if(tm>0){var dt=new Date(tm),nw=new Date();if(dt.getFullYear()!==nw.getFullYear()||dt.getMonth()!==nw.getMonth())continue}i.push(cc)}}c=3;"""

NEW_COLLECT = """const n=new Set(t),o=new Set,i=[];let a=0,c=0;const CAP=Math.max(e,240);for(;i.length<CAP&&c<6;){const all=w(r);a=Math.max(a,all.length);for(const r of all){const t=A(r);if(!t||"::"===t||o.has(t))continue;o.add(t);const aa=String(r.openid||"");if(aa&&!n.has(aa)){var cc=C(r),tm=Number(cc.last_chat_time_ms)||0;if(tm>0){var dt=new Date(tm),nw=new Date();if(dt.getFullYear()!==nw.getFullYear()||dt.getMonth()!==nw.getMonth())continue}i.push(cc);if(i.length>=CAP)break}}if(i.length>=CAP)break;c=await T(r)?0:c+1}"""

def main():
    d = open(P, encoding='utf-8').read()
    if OLD_COLLECT not in d:
        raise SystemExit('收集段锚点未找到')
    if d.count('l(()=>w(e).length>r,3e3,250)') != 1:
        raise SystemExit('滚动等待锚点未找到')
    if d.count('exhausted:c>=3') != 1:
        raise SystemExit('exhausted 锚点未找到')

    shutil.copy2(P, BACKUP)
    d = d.replace('l(()=>w(e).length>r,3e3,250)', 'l(()=>w(e).length>r,6e3,250)', 1)
    d = d.replace(OLD_COLLECT, NEW_COLLECT, 1)
    d = d.replace('exhausted:c>=3', 'exhausted:c>=6', 1)
    d = d.replace("window.__AR_SEARCH_BACKFILL__(8,Array.from(n))",
                  "window.__AR_SEARCH_BACKFILL__(16,Array.from(n))", 1)
    open(P, 'w', encoding='utf-8').write(d)
    shutil.copy2(P, r'D:/asar_custom_work/modules/automation.bundle.js')

    r = subprocess.run(['node', '--check', P], capture_output=True, text=True)
    print('node --check:', r.returncode, r.stderr[:300])
    if r.returncode != 0:
        raise SystemExit('JS 语法错误，未打包 asar')

    r2 = subprocess.run(['npx', '--yes', '@electron/asar', 'pack', WORK, OUT_ASAR],
                        capture_output=True, text=True)
    print('asar pack:', r2.returncode, r2.stderr[-300:])
    if r2.returncode != 0:
        raise SystemExit('asar 打包失败')
    print('写出', OUT_ASAR, os.path.getsize(OUT_ASAR),
          'bundle md5', hashlib.md5(open(P, 'rb').read()).hexdigest())

if __name__ == '__main__':
    main()
