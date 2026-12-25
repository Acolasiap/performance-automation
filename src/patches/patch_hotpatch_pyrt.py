# -*- coding: utf-8 -*-
"""修复 pyrt 热更：zhima-pyrt.exe 为 onedir 模式，需补齐 _internal 依赖并覆盖 exe（不删目录）。"""
import os as _self_os, sys as _self_sys
_self_dir = _self_os.path.dirname(_self_os.path.abspath(__file__))
if _self_dir not in _self_sys.path:
    _self_sys.path.insert(0, _self_dir)
import subprocess
from patch_io import env_path

P = env_path('P', r'D:/asar_check_work/build/lib/hotpatch.js')
d = open(P, encoding='utf-8').read()

NEW_FN = '''async function applyPyrtZip(zip, version, log) {
  const tmp = path.join(hotpatchDir(), "pyrt.tmp");
  try {
    rmrf(tmp); fs.mkdirSync(tmp, { recursive: true });
    await unzip(zip, tmp);
    const rootSub = findSub(tmp, "pyrt");
    if (!rootSub) throw new Error("热更包缺少 pyrt 目录");
    const srcExe = path.join(rootSub, "pyrt", PYRT_NAME);
    if (!fs.existsSync(srcExe)) throw new Error("热更包缺少 " + PYRT_NAME);
    const dest = path.join(hotpatchDir(), "pyrt");
    fs.mkdirSync(dest, { recursive: true });
    const baseDir = path.join(process.resourcesPath, "pyrt");
    for (const name of ["_internal", "bootstrap_manifest.json"]) {
      const dst = path.join(dest, name);
      if (!fs.existsSync(dst) && fs.existsSync(path.join(baseDir, name))) {
        fs.cpSync(path.join(baseDir, name), dst, { recursive: true });
      }
    }
    const dstExe = path.join(dest, PYRT_NAME);
    const tmpExe = `${dstExe}.new`;
    const oldExe = `${dstExe}.old`;
    fs.copyFileSync(srcExe, tmpExe);
    rmrf(oldExe);
    if (fs.existsSync(dstExe)) fs.renameSync(dstExe, oldExe);
    fs.renameSync(tmpExe, dstExe);
    rmrf(oldExe); rmrf(tmp);
    fs.writeFileSync(path.join(hotpatchDir(), "VERSION"), version, "utf-8");
    log(`[hotpatch] 已应用 ${version} -> ${dstExe}`);
    return true;
  } catch (e) {
    rmrf(tmp);
    log(`[hotpatch] 应用 pyrt 失败: ${String(e)}`);
    return false;
  }
}
'''

anchor = 'async function applyHotpatch(log = () => {}) {'
assert d.count(anchor) == 1
d = d.replace(anchor, NEW_FN + anchor, 1)

old_call = 'pyrtOk = await applyZipSub(zip, "pyrt", path.join(hotpatchDir(), "pyrt"), target, log);'
new_call = 'pyrtOk = await applyPyrtZip(zip, target, log);'
assert d.count(old_call) == 1
d = d.replace(old_call, new_call, 1)

open(P, 'w', encoding='utf-8').write(d)
r = subprocess.run(['node', '--check', P], capture_output=True, text=True)
print('node --check hotpatch.js:', r.returncode, r.stderr[:200])
