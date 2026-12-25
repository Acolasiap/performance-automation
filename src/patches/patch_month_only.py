# -*- coding: utf-8 -*-
"""按用户口径：只扫当前自然月星标客户（沿用自研 since_ts 早停）。
- 滚到已加载列表最近 30 条的最小 last_chat_time < 本月 1 日即停（本月已取全）
- 快照只存本月条目，体积大幅缩小
"""
import os as _self_os, sys as _self_sys
_self_dir = _self_os.path.dirname(_self_os.path.abspath(__file__))
if _self_dir not in _self_sys.path:
    _self_sys.path.insert(0, _self_dir)
import os, shutil, subprocess, hashlib
from patch_io import env_path

WORK = env_path('WORK', r'D:/asar_check_work')
P = os.path.join(WORK, 'modules', 'automation.bundle.js')
BACKUP = env_path('BACKUP', r'D:/asar_custom_work/modules/automation.bundle.js.bak-before-monthonly')
OUT_ASAR = env_path('OUT_ASAR', r'D:/wb_asar_month.asar')
REPS = [
    ('const n=new Set(t),o=new Set,i=[];let a=0,c=0,pg=0;const _nw=new Date();',
     'const n=new Set(t),o=new Set,i=[];let a=0,c=0,pg=0;const _nw=new Date(),_m0=new Date(_nw.getFullYear(),_nw.getMonth(),1).getTime();'),
    ('i.push(cc)}}c=await T(r)?0:c+1}',
     'i.push(cc)}}const _tts=all.slice(-30).map(x=>Number($(x))||0).filter(v=>v>0);'
     'if(_tts.length&&Math.min.apply(null,_tts)<_m0){c=8;break}c=await T(r)?0:c+1}'),
    ('try{const _snap={at:Date.now(),complete:c<8&&pg<120,items:w(r).map(C)};',
     'try{const _snap={at:Date.now(),complete:c<8&&pg<120,'
     'items:w(r).map(C).filter(x=>{const tm=Number(x.last_chat_time_ms)||0;'
     'return !tm||(new Date(tm).getFullYear()===_nw.getFullYear()&&new Date(tm).getMonth()===_nw.getMonth())})};'),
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
