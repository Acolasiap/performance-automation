# -*- coding: utf-8 -*-
"""原子式停客户端 -> 覆盖运行/热更文件 -> 启动（消除外部快捷方式/拉起脚本的间隙竞争）。"""
import os, shutil, subprocess, time, socket, sys

D = r'C:/Users/Administrator/AppData/Local/Programs/回声工作台-veb354419c1/回声工作台/zhima-desktop'
HP = r'C:/Users/Administrator/AppData/Roaming/zhima-desktop/zhima-hotpatch'

def kill_all():
    for name in ('zhima-pyrt.exe', '客服小助手.exe'):
        subprocess.run(['taskkill', '/F', '/T', '/IM', name], capture_output=True, timeout=15)

def copy_with_retry(src, dst, tries=20):
    for i in range(tries):
        try:
            shutil.copy2(src, dst)
            return True
        except PermissionError:
            kill_all()
            time.sleep(0.5)
    raise RuntimeError('still locked: ' + dst)

def main(exe_src, asar_src, mod_dir, ver):
    kill_all()
    time.sleep(1.5)
    kill_all()
    copy_with_retry(exe_src, os.path.join(HP, 'pyrt', 'zhima-pyrt.exe'))
    copy_with_retry(os.path.join(mod_dir, 'automation.bundle.js'), os.path.join(HP, 'modules', 'automation.bundle.js'))
    copy_with_retry(os.path.join(mod_dir, 'plugin.bundle.js'), os.path.join(HP, 'modules', 'plugin.bundle.js'))
    copy_with_retry(exe_src, os.path.join(D, 'resources', 'pyrt', 'zhima-pyrt.exe'))
    copy_with_retry(asar_src, os.path.join(D, 'resources', 'app.asar'))
    open(os.path.join(HP, 'VERSION'), 'w', encoding='utf-8').write(ver)
    open(os.path.join(D, 'resources', 'VERSION'), 'w', encoding='utf-8').write(ver)
    print('files copied', ver, flush=True)

    p = subprocess.Popen([os.path.join(D, '客服小助手.exe'), '--remote-debugging-port=9222', '--remote-allow-origins=*'],
                         cwd=D, creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP)
    print('launched', p.pid, flush=True)
    t0 = time.time()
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
            return 0
        time.sleep(2)
    print('ports timeout', ok, flush=True)
    return 1

if __name__ == '__main__':
    # args: exe_src asar_src mod_dir ver
    sys.exit(main(*sys.argv[1:5]))
