# -*- coding: utf-8 -*-
"""1.1.358：尾量补漏跳过星标/主流程客户（pyrt 358 + automation bundle 补丁）。
生成 stage / 热更 zip / release-site / 安装器载荷。"""
import os, shutil, zipfile, json, sys
sys.path.insert(0, r'D:/2026-12-04-23-31-49')
import make_installer as mi

EXE = r'D:/upgrade_343/out/zhima-pyrt-359.exe'
ASAR = r'D:/upgrade_343/out/app.asar'
STAGE = r'D:/upgrade_343/stage/zhima-desktop'
UPD = r'C:/Users/Administrator/workbench-updates'
SITE = r'D:/2026-12-01-23-48-01/release-site'
OLD = r'D:/release-site-old-zhima'
V = '1.1.359'

shutil.copy2(EXE, os.path.join(STAGE, 'resources', 'pyrt', 'zhima-pyrt.exe'))
shutil.copy2(ASAR, os.path.join(STAGE, 'resources', 'app.asar'))
open(os.path.join(STAGE, 'resources', 'VERSION'), 'w', encoding='utf-8').write(V)

os.makedirs(UPD, exist_ok=True)
with zipfile.ZipFile(os.path.join(UPD, 'zhima-bundle-%s.zip' % V), 'w', zipfile.ZIP_DEFLATED, compresslevel=6) as z:
    z.write(r'D:/upgrade_343/asar_new/modules/automation.bundle.js', 'modules/automation.bundle.js')
    z.write(r'D:/upgrade_343/asar_new/modules/plugin.bundle.js', 'modules/plugin.bundle.js')
with zipfile.ZipFile(os.path.join(UPD, 'zhima-pyrt-%s.zip' % V), 'w', zipfile.ZIP_DEFLATED, compresslevel=6) as z:
    z.write(EXE, 'pyrt/zhima-pyrt.exe')
man = {'version': V, 'bundle_file': 'zhima-bundle-%s.zip' % V, 'pyrt_file': 'zhima-pyrt-%s.zip' % V}
open(os.path.join(UPD, 'zhima-hotpatch.json'), 'w', encoding='utf-8').write(json.dumps(man, ensure_ascii=False, indent=2))

os.makedirs(OLD, exist_ok=True)
for f in list(os.listdir(SITE)):
    if (f.startswith('zhima-bundle-') or f.startswith('zhima-pyrt-')) and V not in f:
        shutil.move(os.path.join(SITE, f), os.path.join(OLD, f))
for f in ('zhima-hotpatch.json', 'zhima-bundle-%s.zip' % V, 'zhima-pyrt-%s.zip' % V):
    shutil.copy2(os.path.join(UPD, f), os.path.join(SITE, f))
ip = os.path.join(SITE, 'index.html')
s = open(ip, encoding='utf-8').read().replace('1.1.358', V).replace('1.1.357', V)
open(ip, 'w', encoding='utf-8').write(s)

open(r'D:/2026-12-04-23-31-49/VERSION', 'w', encoding='utf-8').write(V)

WORK = r'D:/2026-12-04-23-31-49/installer_build'
ZIP = os.path.join(WORK, 'zhima_payload.zip')
n = 0
with zipfile.ZipFile(ZIP, 'w', zipfile.ZIP_DEFLATED, compresslevel=6) as z:
    for root, dirs, files in os.walk(STAGE):
        for f in files:
            if f in mi.EXCLUDE_NAMES or '.bak' in f or f.endswith('.disabled'):
                continue
            full = os.path.join(root, f)
            z.write(full, os.path.relpath(full, STAGE))
            n += 1
open(os.path.join(WORK, 'installer_main.py'), 'w', encoding='utf-8').write(mi.INSTALLER_SRC)
print('artifacts ready', V, 'payload files', n, 'site entries', sorted([x for x in os.listdir(SITE) if x.startswith('zhima-')]))
