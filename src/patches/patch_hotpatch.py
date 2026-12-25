# -*- coding: utf-8 -*-
"""沿用回声工作台 updater.ts 架构，接入客服小助手热更加载点。"""
import os as _self_os, sys as _self_sys
_self_dir = _self_os.path.dirname(_self_os.path.abspath(__file__))
if _self_dir not in _self_sys.path:
    _self_sys.path.insert(0, _self_dir)
import os, subprocess
from patch_io import env_path

WORK = env_path('WORK', r'D:/asar_check_work')
LIB = os.path.join(WORK, 'build', 'lib')

def patch(fn, reps):
    p = os.path.join(LIB, fn) if fn != 'main.js' else os.path.join(WORK, 'build', 'main.js')
    d = open(p, encoding='utf-8').read()
    for old, new in reps:
        if d.count(old) != 1:
            raise SystemExit(f'{fn} 锚点命中 {d.count(old)} 次: {old[:100]}')
        d = d.replace(old, new, 1)
    open(p, 'w', encoding='utf-8').write(d)
    r = subprocess.run(['node', '--check', p], capture_output=True, text=True)
    print(f'node --check {fn}:', r.returncode, r.stderr[:200])
    if r.returncode != 0:
        raise SystemExit(f'{fn} 语法错误')

def main():
    # 1) inject.js: 热更 modules 目录优先
    patch('inject.js', [
        ('"use strict";', '"use strict";const hotpatch_1=require("./hotpatch");'),
        ('const candidates=[path.join(layout_1.APP_ROOT,"modules",fileName),',
         'const candidates=[path.join((0,hotpatch_1.modulesDir)(),fileName),path.join(layout_1.APP_ROOT,"modules",fileName),'),
    ])
    # 2) daemon.js: 热更 pyrt.exe 优先
    patch('daemon.js', [
        ('const path=require("path");', 'const path=require("path");const fs=require("fs");const hotpatch_1=require("./hotpatch");'),
        ('function pythonPath(){if(electron_1.app.isPackaged){return path.join(process.resourcesPath,"pyrt",exports.PYDAEMON_EXE)}',
         'function pythonPath(){const _hp=(0,hotpatch_1.pyrtPath)();if(electron_1.app.isPackaged&&fs.existsSync(_hp))return _hp;if(electron_1.app.isPackaged){return path.join(process.resourcesPath,"pyrt",exports.PYDAEMON_EXE)}'),
    ])
    # 3) main.js: 启动 daemons 之前应用热更
    patch('main.js', [
        ('const update_1=require("./lib/update");',
         'const update_1=require("./lib/update");const hotpatch_1=require("./lib/hotpatch");'),
        ('(0,proxy_1.installLocalApiProxy)();const afterUpdate=',
         '(0,proxy_1.installLocalApiProxy)();await (0,hotpatch_1.applyHotpatch)(log.info);const afterUpdate='),
    ])
    print('热更接入完成')

if __name__ == '__main__':
    main()
