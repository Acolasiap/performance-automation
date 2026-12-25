# -*- coding: utf-8 -*-
"""部署 1.1.359 到本机运行目录 + 热更落地目录并启动应用（先停进程树）。"""
import os, shutil, subprocess, time, socket

D = r'C:/Users/Administrator/AppData/Local/Programs/回声工作台-veb354419c1/回声工作台/zhima-desktop'
HP = r'C:/Users/Administrator/AppData/Roaming/zhima-desktop/zhima-hotpatch'
EXE = r'D:/upgrade_343/out/zhima-pyrt-359.exe'
ASAR = r'D:/upgrade_343/out/app.asar'
B = r'D:/upgrade_343/asar_new/modules'
V = '1.1.359'

old = os.path.join(D, 'resources', 'app.asar')
if os.path.exists(old) and not os.path.exists(old + '.bak-before-359'):
    shutil.copy2(old, old + '.bak-before-359')
old_exe = os.path.join(D, 'resources', 'pyrt', 'zhima-pyrt.exe')
if os.path.exists(old_exe) and not os.path.exists(old_exe + '.bak-before-359'):
    shutil.copy2(old_exe, old_exe + '.bak-before-359')

shutil.copy2(EXE, os.path.join(HP, 'pyrt', 'zhima-pyrt.exe'))
shutil.copy2(os.path.join(B, 'automation.bundle.js'), os.path.join(HP, 'modules', 'automation.bundle.js'))
shutil.copy2(os.path.join(B, 'plugin.bundle.js'), os.path.join(HP, 'modules', 'plugin.bundle.js'))
open(os.path.join(HP, 'VERSION'), 'w', encoding='utf-8').write(V)

shutil.copy2(EXE, os.path.join(D, 'resources', 'pyrt', 'zhima-pyrt.exe'))
shutil.copy2(ASAR, os.path.join(D, 'resources', 'app.asar'))
open(os.path.join(D, 'resources', 'VERSION'), 'w', encoding='utf-8').write(V)
print('copied local files', V, flush=True)

p = subprocess.Popen([os.path.join(D, '客服小助手.exe'), '--remote-debugging-port=9222', '--remote-allow-origins=*'],
                     cwd=D, creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP)
print('launched', p.pid, flush=True)
t0 = time.time()
ok = []
while time.time() - t0 < 90:
    ok = []
    for port in (9222, 9900, 9901):
        s = socket.socket(); s.settimeout(0.5)
        try:
            s.connect(('127.0.0.1', port)); ok.append(port)
        except Exception:
            pass
        s.close()
    if len(ok) == 3:
        print('ports ready', round(time.time() - t0, 1), 's', flush=True)
        break
    time.sleep(2)
else:
    print('timeout', ok, flush=True)
