# -*- coding: utf-8 -*-
"""修正：删除 response_second 排序下无效的时间早停，滚到列表真正到底并写完整快照。"""
import os as _self_os, sys as _self_sys
_self_dir = _self_os.path.dirname(_self_os.path.abspath(__file__))
if _self_dir not in _self_sys.path:
    _self_sys.path.insert(0, _self_dir)
import os, shutil, subprocess, hashlib
from patch_io import env_path

WORK = env_path('WORK', r'D:/asar_check_work')
P = os.path.join(WORK, 'modules', 'automation.bundle.js')
BACKUP = env_path('BACKUP', r'D:/asar_custom_work/modules/automation.bundle.js.bak-before-fullfix')
OUT_ASAR = env_path('OUT_ASAR', r'D:/wb_asar_fullfix.asar')
REPS = [
    ('const _nw=new Date(),_m0=new Date(_nw.getFullYear(),_nw.getMonth(),1).getTime();',
     'const _nw=new Date();'),
    ('i.push(cc)}}const _tts=all.slice(-30).map(x=>Number($(x))||0).filter(v=>v>0);'
     'if(_tts.length&&Math.min.apply(null,_tts)<_m0){c=8;break}c=await T(r)?0:c+1}',
     'i.push(cc)}}c=await T(r)?0:c+1}'),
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
