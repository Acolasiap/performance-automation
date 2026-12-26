# -*- coding: utf-8 -*-
"""1.1.368 asar build/main.js：进入正常应用（登录初始化）后自动打开离屏 perfWindow（安装器层兜底）。
说明：分机热更不更新 build/main.js，分机靠 plugin.bundle.js 368 看门狗自动开窗；本补丁随安装器生效。
"""
import shutil
import os
import hashlib

P = r'D:/upgrade_343/asar_new/build/main.js'

OLD = 'function enterNormalApp(){state_1.state.startupUpdateActive=false;state_1.state.startupUpdateProgress=null;void(0,ipc_1.initializeSession)().then(update_window_1.updateSessionInitialized)}'
NEW = (
    'function enterNormalApp(){state_1.state.startupUpdateActive=false;state_1.state.startupUpdateProgress=null;'
    'void(0,ipc_1.initializeSession)().then(update_window_1.updateSessionInitialized);'
    'setTimeout(()=>{try{if(!state_1.state.shuttingDown&&!state_1.state.perfWindow)(0,perf_window_1.openPerfWindow)()}catch(e){log.error("[desktop] 启动自动打开自动化窗口失败: "+e.message)}},15000)'
    '}'
)


def main():
    bak = P + '.bak-before-368'
    if not os.path.exists(bak):
        shutil.copy2(P, bak)
    s = open(P, encoding='utf-8').read()
    if NEW in s:
        print('main.js already patched')
        return
    assert s.count(OLD) == 1, f'enterNormalApp count={s.count(OLD)}'
    s = s.replace(OLD, NEW, 1)
    open(P, 'w', encoding='utf-8').write(s)
    import subprocess
    r = subprocess.run(['node', '--check', P], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    print('main.js patched, md5', hashlib.md5(s.encode('utf-8')).hexdigest())


if __name__ == '__main__':
    main()
