# -*- coding: utf-8 -*-
"""客服小助手（业绩自动化+捡漏 改造版）自解压安装器。

- 优先用环境变量 KEFU_TARGET_DIR 指定安装目录
- 否则解析桌面快捷方式的目标路径（装到快捷方式指向的目录，保证双击即新版）
- 再否则探测已安装的 zhima-desktop 目录
- 都没有则装到 %LOCALAPPDATA%/Programs/客服小助手-改造版
安装前把旧目录改名备份（可回退），完成后给桌面快捷方式补 9222 参数并启动。
"""
import os, sys, zipfile, subprocess, glob, struct, sqlite3, time, json
from datetime import datetime

ARGS = '--remote-debugging-port=9222 --remote-allow-origins=*'
RESET_MARK = '.claim_pool_reset_v13.done'
RESET_REASONS = ('invalid_no_guidance', 'guidance_unavailable')

def resource(rel):
    base = getattr(sys, '_MEIPASS', os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, rel)

def read_lnk_target(lnk):
    """从 .lnk 读取目标 exe 路径（LinkInfo.LocalBasePath）。"""
    try:
        data = open(lnk, 'rb').read()
        if len(data) < 76: return None
        flags = struct.unpack_from('<I', data, 20)[0]
        pos = 76
        if flags & (1 << 0):
            pos += 2 + struct.unpack_from('<H', data, pos)[0]
        if flags & (1 << 1):
            li_size = struct.unpack_from('<I', data, pos)[0]
            li = data[pos:pos+li_size]
            if len(li) >= 24:
                off = struct.unpack_from('<I', li, 16)[0]  # LocalBasePathOffset
                if 0 < off < len(li):
                    raw = li[off:].split(b'\0')[0]
                    for enc in ('gbk', 'utf-8', 'latin1'):
                        try:
                            s = raw.decode(enc)
                            if s.lower().endswith('.exe'): return s
                        except Exception:
                            pass
    except Exception:
        pass
    return None

def desktop_lnk():
    for base in (os.path.join(os.environ.get('USERPROFILE',''), 'Desktop'),
                 os.path.join(os.environ.get('PUBLIC',''), 'Desktop')):
        for name in ('客服小助手.lnk', '芝麻客服.lnk'):
            p = os.path.join(base, name)
            if os.path.isfile(p): return p
    return None

def add_args_to_lnk(lnk):
    """给 .lnk 补 CommandLineArguments（不依赖 COM）。返回是否改动。"""
    try:
        data = bytearray(open(lnk, 'rb').read())
        flags = struct.unpack_from('<I', data, 20)[0]
        if flags & (1 << 5): return False  # 已有 Args
        pos = 76
        if flags & (1 << 0): pos += 2 + struct.unpack_from('<H', data, pos)[0]
        if flags & (1 << 1): pos += struct.unpack_from('<I', data, pos)[0]
        def rd(p):
            n = struct.unpack_from('<H', data, p)[0]
            return p + 2 + n*2
        for bit in (2, 3, 4):  # Name, RelPath, WorkDir
            if flags & (1 << bit): pos = rd(pos)
        seg = struct.pack('<H', len(ARGS)) + ARGS.encode('utf-16le')
        data[pos:pos] = seg
        data[20:24] = struct.pack('<I', flags | (1 << 5))
        open(lnk, 'wb').write(data)
        return True
    except Exception:
        return False

def find_existing_target():
    env = os.environ.get('KEFU_TARGET_DIR', '').strip().strip('"')
    if env: return env
    # 1) 桌面快捷方式指向的目录（最优先，保证双击即新版）
    lnk = desktop_lnk()
    if lnk:
        tgt = read_lnk_target(lnk)
        if tgt and os.path.isfile(tgt): return os.path.dirname(tgt)
    # 2) 探测已安装目录
    local = os.environ.get('LOCALAPPDATA', os.path.expanduser('~'))
    base = os.path.join(local, 'Programs')
    for pat in ('*zhima-desktop*', '*419c1*/**/zhima-desktop', '*客服小助手*'):
        for c in glob.glob(os.path.join(base, pat), recursive=True):
            if os.path.isfile(os.path.join(c, '客服小助手.exe')): return c
    return None

def pick_target():
    existing = find_existing_target()
    if existing: return existing
    local = os.environ.get('LOCALAPPDATA', os.path.expanduser('~'))
    return os.path.join(local, 'Programs', '客服小助手-改造版')

def reset_pool_once():
    """本次安装器独有：一次性把「AI 判定误挡」的终态客户回炉 pending。
    标记文件保证每台机器只执行一次，之后正常跑不会再重置，避免重复扫同一批客户。
    """
    try:
        root = os.path.join(os.environ.get('LOCALAPPDATA', os.path.expanduser('~')), '芝麻助手')
        mark = os.path.join(root, RESET_MARK)
        if os.path.isfile(mark):
            print('客户池已重置过，跳过')
            return
        db = os.path.join(root, 'claim_automation.sqlite')
        if not os.path.isfile(db):
            print('未找到客户池数据库，跳过重置')
            return
        now = int(time.time()) + 2
        conn = sqlite3.connect(db, timeout=10)
        rows = conn.execute("""
            SELECT ac.openid, ac.app_id, ac.nickname, ac.device_nos, ac.first_seen_at
            FROM auto_customers ac
            JOIN auto_run_items ri ON ri.openid = ac.openid AND ri.app_id = ac.app_id
            WHERE ac.status IN ('invalid', 'manual')
              AND ri.updated_at = (SELECT MAX(x.updated_at) FROM auto_run_items x
                                   WHERE x.openid = ac.openid AND x.app_id = ac.app_id)
              AND ri.reason IN (?, ?)
        """, RESET_REASONS).fetchall()
        n = 0
        for openid, app_id, nickname, device_nos, first_seen in rows:
            cur = conn.execute(
                "UPDATE auto_customers SET status='pending', last_processed_at=? "
                "WHERE openid=? AND app_id=? AND status IN ('invalid','manual')",
                (now, openid, app_id))
            if cur.rowcount:
                n += 1
                payload = json.dumps({'openid': openid, 'app_id': app_id, 'nickname': nickname,
                                      'device_nos': json.loads(device_nos or '[]'),
                                      'status': 'pending', 'first_seen_at': first_seen or 0,
                                      'last_processed_at': now}, ensure_ascii=False)
                conn.execute('INSERT INTO auto_sync_outbox (kind, payload, created_at, attempts) '
                             'VALUES (?, ?, ?, 0)', ('customer', payload, now))
        conn.commit()
        conn.close()
        with open(mark, 'w', encoding='utf-8') as fh:
            fh.write(str(int(time.time())))
        print('客户池一次性重置完成：回炉', n, '个客户，标记', mark)
    except Exception as e:
        print('客户池重置跳过（不影响安装）:', e)

def main():
    zip_path = resource('zhima_payload.zip')
    target = pick_target()
    if not os.path.isfile(zip_path):
        print('缺少数据包 zhima_payload.zip'); return 1
    print('安装目标:', target)
    if os.path.isdir(target):
        bak = target + '.bak-' + datetime.now().strftime('%Y%m%d-%H%M%S')
        try:
            os.rename(target, bak)
            print('旧版本已备份:', bak)
        except Exception as e:
            print('备份失败（请先关闭客服小助手）:', e); return 1
    os.makedirs(target, exist_ok=True)
    with zipfile.ZipFile(zip_path) as z:
        z.extractall(target)
    reset_pool_once()
    # 1.1.374 同步热更目录防旧版残留：覆盖 zhima-hotpatch 下的 pyrt 与 automation.bundle.js 及 VERSION
    try:
        _appd = os.environ.get('APPDATA') or os.path.join(os.path.expanduser('~'), 'AppData', 'Roaming')
        _hpdir = os.path.join(_appd, 'zhima-desktop', 'zhima-hotpatch')
        _pyrt_dest_dir = os.path.join(_hpdir, 'pyrt')
        _mod_dest_dir = os.path.join(_hpdir, 'modules')
        os.makedirs(_pyrt_dest_dir, exist_ok=True)
        os.makedirs(_mod_dest_dir, exist_ok=True)
        import shutil as _sh374
        _src_pyrt = os.path.join(target, 'resources', 'pyrt', 'zhima-pyrt.exe')
        _src_auto = os.path.join(target, 'payload_staging_374', 'automation.bundle.js')
        if os.path.isfile(_src_pyrt):
            _sh374.copy2(_src_pyrt, os.path.join(_pyrt_dest_dir, 'zhima-pyrt.exe.new374'))
            os.replace(os.path.join(_pyrt_dest_dir, 'zhima-pyrt.exe.new374'), os.path.join(_pyrt_dest_dir, 'zhima-pyrt.exe'))
        if os.path.isfile(_src_auto):
            _sh374.copy2(_src_auto, os.path.join(_mod_dest_dir, 'automation.bundle.js.new374'))
            os.replace(os.path.join(_mod_dest_dir, 'automation.bundle.js.new374'), os.path.join(_mod_dest_dir, 'automation.bundle.js'))
        with open(os.path.join(_hpdir, 'VERSION'), 'w', encoding='utf-8') as _vf:
            _vf.write('1.1.374')
        # 热更 pyrt 依赖 _internal / bootstrap_manifest.json 若缺失从安装目录补齐
        for _nm in ('_internal', 'bootstrap_manifest.json'):
            _sd = os.path.join(target, 'resources', 'pyrt', _nm)
            _dd = os.path.join(_pyrt_dest_dir, _nm)
            if not os.path.exists(_dd) and os.path.exists(_sd):
                if os.path.isdir(_sd): _sh374.copytree(_sd, _dd)
                else: _sh374.copy2(_sd, _dd)
        print('热更目录已同步为 1.1.374（pyrt + automation.bundle.js + VERSION）')
    except Exception as _he374:
        print('热更目录同步跳过（不影响安装）:', _he374)
    exe = os.path.join(target, '客服小助手.exe')
    if not os.path.isfile(exe):
        print('解压后未找到客服小助手.exe'); return 1
    # 给桌面快捷方式补 9222 参数，并校正其指向（若目标变了则重建指针）
    lnk = desktop_lnk()
    if lnk:
        if add_args_to_lnk(lnk): print('桌面快捷方式已补 CDP 9222 参数')
        else: print('桌面快捷方式已带参数或无需修改')
    print('安装完成，正在启动（带 CDP 9222）...')
    subprocess.Popen([exe, '--remote-debugging-port=9222', '--remote-allow-origins=*'],
                     cwd=target, creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP)
    print('已启动。旧版本备份目录可随时回退。')
    return 0

if __name__ == '__main__':
    sys.exit(main())
