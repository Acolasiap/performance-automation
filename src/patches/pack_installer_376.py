# -*- coding: utf-8 -*-
"""1.1.376 安装器构建：干净 .bak-before-374 基线 + 单一 376 热更同步块（同步 pyrt + automation + plugin + VERSION），PyInstaller 打包。"""
import os
import shutil
import hashlib
import zipfile
import subprocess

SRC = r'C:/Users/Administrator/AppData/Local/Programs/回声工作台-veb354419c1/回声工作台/zhima-desktop'
BUILD = r'D:/2026-12-04-23-31-49/installer_build'
DIST_EXE = r'D:/2026-12-04-23-31-49/dist/客服小助手-改造版安装器.exe'
PYRT_SRC = r'D:/upgrade_343/out/zhima-pyrt-376.exe'
AUTO_SRC = r'D:/upgrade_343/out/automation-374.js'
PLUGIN_SRC = r'D:/upgrade_343/out/plugin-376.js'
VER = '1.1.376'
EXPECT_PYRT_MD5 = 'd22fa75e9953f23f587b78fd5b1a093c'
EXPECT_AUTO_MD5 = '0489f03ebca1bdf0a1e0606b47fdd8f9'
EXPECT_PLUGIN_MD5 = '9c8662c3bdb1a075133da21fc81a40a5'


def md5_bytes(b):
    return hashlib.md5(b).hexdigest()


def md5_file(p):
    return md5_bytes(open(p, 'rb').read())


def build_payload():
    assert md5_file(PYRT_SRC) == EXPECT_PYRT_MD5
    assert md5_file(AUTO_SRC) == EXPECT_AUTO_MD5
    assert md5_file(PLUGIN_SRC) == EXPECT_PLUGIN_MD5
    zip_path = os.path.join(BUILD, 'zhima_payload.zip')
    if os.path.exists(zip_path):
        shutil.copy2(zip_path, zip_path + '.bak-before-376')
    pyrt_md5 = md5_file(PYRT_SRC)
    auto_md5 = md5_file(AUTO_SRC)
    plugin_md5 = md5_file(PLUGIN_SRC)
    n = 0
    with zipfile.ZipFile(zip_path, 'w', zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for root, dirs, files in os.walk(SRC):
            dirs[:] = [d for d in dirs if '.bak' not in d and not d.startswith('payload_staging_')]
            for f in files:
                if '.bak' in f or f.endswith('.disabled') or f.endswith('.new376') or f.endswith('.new375') or f.endswith('.new374'):
                    continue
                full = os.path.join(root, f)
                z.write(full, os.path.relpath(full, SRC))
                n += 1
        z.write(AUTO_SRC, 'payload_staging_376/automation.bundle.js')
        z.write(PLUGIN_SRC, 'payload_staging_376/plugin.bundle.js')
        z.writestr('payload_staging_376/VERSION', VER)
    print(f'payload zip packed: {n} files, size={os.path.getsize(zip_path)}', flush=True)

    with zipfile.ZipFile(zip_path) as z:
        assert md5_bytes(z.read('resources/pyrt/zhima-pyrt.exe')) == pyrt_md5
        assert z.read('resources/VERSION').decode('ascii') == VER
        assert md5_bytes(z.read('payload_staging_376/automation.bundle.js')) == auto_md5
        assert md5_bytes(z.read('payload_staging_376/plugin.bundle.js')) == plugin_md5
    print('payload hard checks PASS (pyrt 376, VERSION 1.1.376, automation + plugin md5)', flush=True)


def write_installer_main():
    clean_bak = os.path.join(BUILD, 'installer_main.py.bak-before-374')
    s = open(clean_bak, encoding='utf-8').read()
    assert 'payload_staging_' not in s and 'zhima-hotpatch' not in s
    target_line = '    reset_pool_once()\n'
    assert s.count(target_line) == 1
    extra = (
        "    # 1.1.376 同步热更目录防旧版残留：覆盖 zhima-hotpatch 下的 pyrt、automation.bundle.js、plugin.bundle.js 及 VERSION\n"
        "    try:\n"
        "        _appd = os.environ.get('APPDATA') or os.path.join(os.path.expanduser('~'), 'AppData', 'Roaming')\n"
        "        _hpdir = os.path.join(_appd, 'zhima-desktop', 'zhima-hotpatch')\n"
        "        _pyrt_dest_dir = os.path.join(_hpdir, 'pyrt')\n"
        "        _mod_dest_dir = os.path.join(_hpdir, 'modules')\n"
        "        os.makedirs(_pyrt_dest_dir, exist_ok=True)\n"
        "        os.makedirs(_mod_dest_dir, exist_ok=True)\n"
        "        import shutil as _sh376\n"
        "        _src_pyrt = os.path.join(target, 'resources', 'pyrt', 'zhima-pyrt.exe')\n"
        "        _stg376 = os.path.join(target, 'payload_staging_376')\n"
        "        if os.path.isfile(_src_pyrt):\n"
        "            _sh376.copy2(_src_pyrt, os.path.join(_pyrt_dest_dir, 'zhima-pyrt.exe.new376'))\n"
        "            os.replace(os.path.join(_pyrt_dest_dir, 'zhima-pyrt.exe.new376'), os.path.join(_pyrt_dest_dir, 'zhima-pyrt.exe'))\n"
        "        for _fn376 in ('automation.bundle.js', 'plugin.bundle.js'):\n"
        "            _s376 = os.path.join(_stg376, _fn376)\n"
        "            if os.path.isfile(_s376):\n"
        "                _d376 = os.path.join(_mod_dest_dir, _fn376)\n"
        "                _sh376.copy2(_s376, _d376 + '.new376')\n"
        "                os.replace(_d376 + '.new376', _d376)\n"
        "        with open(os.path.join(_hpdir, 'VERSION'), 'w', encoding='utf-8') as _vf:\n"
        "            _vf.write('1.1.376')\n"
        "        for _nm in ('_internal', 'bootstrap_manifest.json'):\n"
        "            _sd = os.path.join(target, 'resources', 'pyrt', _nm)\n"
        "            _dd = os.path.join(_pyrt_dest_dir, _nm)\n"
        "            if not os.path.exists(_dd) and os.path.exists(_sd):\n"
        "                if os.path.isdir(_sd): _sh376.copytree(_sd, _dd)\n"
        "                else: _sh376.copy2(_sd, _dd)\n"
        "        print('热更目录已同步为 1.1.376（pyrt + automation + plugin + VERSION）')\n"
        "    except Exception as _he376:\n"
        "        print('热更目录同步跳过（不影响安装）:', _he376)\n"
    )
    s_new = s.replace(target_line, target_line + extra, 1)
    assert s_new.count('同步热更目录防旧版残留') == 1 and "_vf.write('1.1.376')" in s_new
    with open(os.path.join(BUILD, 'installer_main.py'), 'w', encoding='utf-8') as f:
        f.write(s_new)
    print('installer_main.py written cleanly (single 1.1.376 sync block incl plugin.bundle.js)', flush=True)


def run_pyinstaller():
    if os.path.isfile(DIST_EXE):
        shutil.copy2(DIST_EXE, DIST_EXE + '.bak-before-376')
    cmd = [r'D:/py312full/python.exe', '-m', 'PyInstaller', '--noconfirm', '--clean', '客服小助手-改造版安装器.spec']
    print('running:', ' '.join(cmd), flush=True)
    r = subprocess.run(cmd, cwd=BUILD)
    if r.returncode != 0:
        raise RuntimeError(f'PyInstaller failed rc={r.returncode}')
    built = os.path.join(BUILD, 'dist', '客服小助手-改造版安装器.exe')
    assert os.path.isfile(built) and os.path.getsize(built) > 100 * 1024 * 1024
    shutil.copy2(built, DIST_EXE)
    print('INSTALLER BUILT:', DIST_EXE, 'size=', os.path.getsize(DIST_EXE), 'md5=', md5_file(DIST_EXE), flush=True)


if __name__ == '__main__':
    build_payload()
    write_installer_main()
    run_pyinstaller()
