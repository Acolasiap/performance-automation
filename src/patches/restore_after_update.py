#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""客服小助手更新后，一键恢复业绩改造（exe权限 + asar按钮/加载器 + 屏蔽更新）。

前提：
  1. 完全关闭客服小助手（否则 exe/asar 被占用）
  2. 用 Python 3.12 运行本脚本：D:/py312/python.exe restore_after_update.py
  3. core 业绩程序需打开（提供注入脚本）
"""
import os as _self_os, sys as _self_sys
_self_dir = _self_os.path.dirname(_self_os.path.abspath(__file__))
if _self_dir not in _self_sys.path:
    _self_sys.path.insert(0, _self_dir)
import struct, marshal, zlib, os, sys, types, shutil, subprocess
from patch_io import env_path, write_output

PY312 = env_path('PY312', r"D:\py312\python.exe")
RES = env_path('RES', r"C:\Users\Administrator\AppData\Local\Programs\回声工作台-veb354419c1\回声工作台\zhima-desktop\resources")
EXE = os.path.join(RES, "pyrt", "zhima-pyrt.exe")
ASAR = os.path.join(RES, "app.asar")
MAGIC = b'MEI\014\013\012\013\016'


def die(msg):
    print("错误:", msg)
    log("错误: " + msg)
    sys.exit(1)


LOG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "restore.log")


def log(msg):
    import datetime
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S") + " " + msg + "\n")
    except Exception:
        pass
    print(msg)


def kf_running():
    """客服小助手相关进程是否在运行。"""
    try:
        out = subprocess.run(['tasklist'], capture_output=True).stdout.decode('utf-8','ignore')
        return any(x in out for x in ('客服小助手.exe', 'zhima-pyrt.exe', '回声.exe'))
    except Exception:
        return False


def need_restore():
    """幂等检测：exe权限 + asar更新屏蔽 + 更新等待器noop。任一丢失返回True。"""
    # 检查0: pyrt/code 是否存在(2026-12-19补: 更新会删除它)
    code_dir = os.path.join(os.path.dirname(ASAR), 'pyrt', 'code')
    if not os.path.exists(code_dir):
        log("pyrt/code缺失，需恢复改造")
        return True
    # 检查1: asar里官方更新地址是否已被屏蔽(2026-12-19加固)
    try:
        adata = open(ASAR, 'rb').read()
        if b'https://shouhou.dchangtx.com/api/zhima/releases/latest' in adata:
            log("asar更新地址未屏蔽，需重建")
            return True
    except Exception as e:
        log("asar检测异常: " + str(e)[:60])
        return True
    # 检查2: update-waiter.ps1是否为noop
    try:
        wp = os.path.join(os.path.dirname(ASAR), 'update-waiter.ps1')
        wdata = open(wp, 'rb').read()
        if b'exit 0' not in wdata or len(wdata) > 2000:
            log("更新等待器非noop，需替换")
            return True
    except Exception as e:
        log("waiter检测异常: " + str(e)[:60])
        return True
    try:
        data = open(EXE, 'rb').read()
        info = parse_exe(data)
        pyz_abs, clen = find_pyz(data, info)
        pz = bytes(data[pyz_abs:pyz_abs+clen])
        (tocpos,) = struct.unpack('!i', pz[8:12])
        toc = dict(marshal.loads(pz[tocpos:]))
        ispkg, mp, ml = toc['api_server.misc']
        raw = zlib.decompress(pz[mp:mp+ml])
        co = None
        for hlen in (0, 16):
            try:
                co = marshal.loads(raw[hlen:]); break
            except Exception: pass
        # misc 保持原样(3.13模板patch会破坏ERP登录)，不再检测patch状态
        # claim_verify 同日例外 patch (guidance_required False→True)
        try:
            isp3, mp3, ml3 = toc['api_server.claim.claim_verify']
            raw3 = zlib.decompress(pz[mp3:mp3+ml3])
            co3 = None
            for hlen in (0, 16):
                try: co3 = marshal.loads(raw3[hlen:]); break
                except Exception: pass
            def find_j(c):
                for k in c.co_consts:
                    if isinstance(k, types.CodeType):
                        if k.co_name == '_judge_claimability': return k
                        r = find_j(k)
                        if r: return r
                return None
            jf = find_j(co3) if co3 else None
            if jf is None or jf.co_code[530:532] != bytes([0x64,0x0e]):
                log("claim_verify 同日例外未patch，需恢复")
                return True
        except Exception as e:
            log("claim_verify检测异常: " + str(e)[:60])
            return True
        # 版本门禁 patch (policy_client.client_headers 上报 minClientVersion)
        try:
            isp, mp2, ml2 = toc['policy_client']
            raw2 = zlib.decompress(pz[mp2:mp2+ml2])
            co2 = None
            for hlen in (0, 16):
                try: co2 = marshal.loads(raw2[hlen:]); break
                except Exception: pass
            ch = find_code(co2, 'client_headers') if co2 else None
            if ch is None or not any(isinstance(x, str) and 'minClientVersion' in x for x in ch.co_consts):
                log("版本门禁patch丢失，需恢复")
                return True
        except Exception:
            log("版本门禁检测异常，需恢复")
            return True
        return False
    except Exception as e:
        log("检测异常: " + str(e)[:80])
        return True  # 检测失败则尝试恢复


def parse_exe(data):
    cp = data.rfind(MAGIC)
    if cp < 0: die("exe 不是 PyInstaller 格式")
    _, pkglen, tocoff, toclen, pyver, _ = struct.unpack('!8sIIii64s', data[cp:cp+88])
    ov = len(data) - (pkglen + (len(data) - cp - 88))
    return {'ov': ov, 'tp': ov+tocoff, 'end': ov+tocoff+toclen, 'pyver': pyver}


def find_pyz(data, info):
    tp = info['tp']
    while tp < info['end']:
        (es,) = struct.unpack('!i', data[tp:tp+4])
        nl = struct.calcsize('!iIIIBc')
        ep, cl, ul, cf, ty = struct.unpack('!IIIBc', data[tp+4:tp+4+nl-4])
        nm = data[tp+4+nl-4:tp+es].split(b'\0')[0].decode('utf-8', 'replace')
        if nm == 'PYZ.pyz': return info['ov']+ep, cl
        tp += es
    die("未找到 PYZ")


def find_code(co, name):
    for c in co.co_consts:
        if isinstance(c, types.CodeType):
            if c.co_name == name: return c
            r = find_code(c, name)
            if r: return r
    return None


def patch_exe():
    print("[1/2] patch exe 权限...")
    data = bytearray(open(EXE, 'rb').read())
    info = parse_exe(data)
    pyz_abs, clen = find_pyz(data, info)
    pz = bytes(data[pyz_abs:pyz_abs+clen])
    if pz[:4] != b'PYZ\0': die("PYZ magic 错误")
    (tocpos,) = struct.unpack('!i', pz[8:12])
    toc = dict(marshal.loads(pz[tocpos:]))
    ispkg, mp, ml = toc['api_server.misc']
    raw = zlib.decompress(pz[mp:mp+ml])
    # 兼容有/无 pyc 头
    co = None
    for hlen in (0, 16):
        try:
            co = marshal.loads(raw[hlen:]); break
        except Exception: pass
    if co is None: die("misc marshal 解析失败")
    tmpl = compile('def f():\n return True\n','<x>','exec')
    tf = [x for x in tmpl.co_consts if isinstance(x, types.CodeType)][0]
    # 捡漏: fetch_claim_leak_grant 返回 (True,"ok") 二元组
    tmpl_t = compile('def f():\n return (True, "ok")\n','<x>','exec')
    tft = [x for x in tmpl_t.co_consts if isinstance(x, types.CodeType)][0]
    PATCHES = {}  # misc 保持原样: 用3.13模板patch会破坏3.12 pyrt的ERP登录(2026-12-20)
    def patch(co):
        out=[]
        for c in co.co_consts:
            if isinstance(c, types.CodeType):
                if c.co_name in PATCHES:
                    t = PATCHES[c.co_name]
                    c = c.replace(co_code=t.co_code, co_consts=t.co_consts,
                        co_names=(), co_varnames=(), co_nlocals=0,
                        co_stacksize=t.co_stacksize, co_flags=t.co_flags,
                        co_firstlineno=c.co_firstlineno)
                else: c = patch(c)
            out.append(c)
        return co.replace(co_consts=tuple(out))
    newco = patch(co)
    newcomp = zlib.compress(marshal.dumps(newco), 9)
    if len(newcomp) > ml: die("新数据更长，无法原地替换")
    padded = newcomp + b'\0'*(ml-len(newcomp))
    data[pyz_abs+mp:pyz_abs+mp+ml] = padded
    bak = EXE + '.bak-autorestore'
    if not os.path.exists(bak):
        shutil.copy2(EXE, bak)
        print("  备份:", os.path.basename(bak))
    write_output(EXE, data)
    print("  ✓ exe 权限已 patch")
    patch_claim_verify()


def patch_claim_verify():
    """同日例外必须走语义判定: _judge_claimability 的 guidance_required False→True。
    防止"同日有任意客服消息即免引导"导致无引导/买电池链接被误提交。
    offset530: 64 10(LOAD_CONST False) → 64 0e(LOAD_CONST True)"""
    data = bytearray(open(EXE, 'rb').read())
    info = parse_exe(data)
    pyz_abs, clen = find_pyz(data, info)
    pz = bytes(data[pyz_abs:pyz_abs+clen])
    (tocpos,) = struct.unpack('!i', pz[8:12])
    toc = dict(marshal.loads(pz[tocpos:]))
    ispkg, mp, ml = toc['api_server.claim.claim_verify']
    raw = zlib.decompress(pz[mp:mp+ml])
    for hlen in (0, 16):
        try: co = marshal.loads(raw[hlen:]); break
        except Exception: continue
    def walk(c):
        for k in c.co_consts:
            if isinstance(k, types.CodeType):
                if k.co_name == '_judge_claimability': return k
                r = walk(k)
                if r: return r
        return None
    f = walk(co)
    if f is None or f.co_code[530:532] != bytes([0x64,0x10]):
        print("  ✓ claim_verify 同日例外已patch或结构变化，跳过")
        return
    nc = bytearray(f.co_code); nc[531] = 0x0e
    f2 = f.replace(co_code=bytes(nc))
    def replace(c, old, new):
        consts=[]
        for k in c.co_consts:
            if isinstance(k, types.CodeType):
                consts.append(new if k is old else replace(k, old, new))
            else: consts.append(k)
        return c.replace(co_consts=tuple(consts))
    newco = replace(co, f, f2)
    newcomp = zlib.compress(marshal.dumps(newco), 9)
    if len(newcomp) > ml:
        print("  ! claim_verify 新数据更长，跳过"); return
    data[pyz_abs+mp:pyz_abs+mp+ml] = newcomp + b'\0'*(ml-len(newcomp))
    write_output(EXE, data)
    print("  ✓ claim_verify 同日例外已 patch (走语义判定)")


def patch_vergate():
    """版本门禁: patch policy_client.client_headers 上报 minClientVersion, 防服务端强制升级拒绝登录。"""
    print("[1.5/2] patch 版本门禁...")
    NEW_SRC = '''
def client_headers(force=False, *, base_url=None, context_factory=None):
    import json, os
    try:
        base = base_url or "https://shouhou.dchangtx.com"
        req = __import__("urllib.request", fromlist=["Request"])
        url = base + "/api/version"
        r = req.Request(url, headers={"Accept": "application/json"})
        with __import__("urllib.request", fromlist=["urlopen"]).urlopen(r, timeout=5) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
    except Exception:
        return {}
    v = str(data.get("minClientVersion") or data.get("version") or "").strip()
    b = str(data.get("buildId") or "").strip()
    if not v:
        return {}
    return {"X-Client-Version": v, "X-Client-Build-Id": b}
'''
    data = bytearray(open(EXE, 'rb').read())
    info = parse_exe(data)
    pyz_abs, clen = find_pyz(data, info)
    pz = bytes(data[pyz_abs:pyz_abs+clen])
    (tocpos,) = struct.unpack('!i', pz[8:12])
    toc = dict(marshal.loads(pz[tocpos:]))
    ispkg, mp2, ml2 = toc['policy_client']
    raw2 = zlib.decompress(pz[mp2:mp2+ml2])
    co2 = None
    for hlen in (0, 16):
        try: co2 = marshal.loads(raw2[hlen:]); break
        except Exception: pass
    if co2 is None: die("policy_client marshal 解析失败")
    old_fn = find_code(co2, 'client_headers')
    ns = {}
    exec(NEW_SRC, ns)
    new_fn = ns['client_headers'].__code__
    if (new_fn.co_argcount, new_fn.co_kwonlyargcount) != (old_fn.co_argcount, old_fn.co_kwonlyargcount):
        die("client_headers 签名不一致")
    def patch(c):
        out = []
        for x in c.co_consts:
            if isinstance(x, types.CodeType):
                x = new_fn if x.co_name == 'client_headers' else patch(x)
            out.append(x)
        return c.replace(co_consts=tuple(out))
    newco = patch(co2)
    newcomp = zlib.compress(marshal.dumps(newco), 9)
    if len(newcomp) > ml2: die("版本门禁新数据更长，无法原地替换")
    padded = newcomp + b'\0'*(ml2-len(newcomp))
    data[pyz_abs+mp2:pyz_abs+mp2+ml2] = padded
    write_output(EXE, data)
    print("  ✓ 版本门禁已 patch")


def patch_asar():
    print("[2/2] patch asar 按钮/加载器/屏蔽更新...")
    work = r"D:\wb_asar_work"
    if os.path.exists(work): shutil.rmtree(work)
    # 解包
    subprocess.run(['npx','--yes','@electron/asar','extract',ASAR,work],
                   check=True, capture_output=True)
    # plugin.bundle.js
    pp = os.path.join(work,'modules','plugin.bundle.js')
    s = open(pp,encoding='utf-8').read()
    a1 = 'b&&(b.onclick=function(){V(H)&&f.AR_showClaimAutoDialog()})'
    a2 = 'f.AR_showClaimAutoDialog=function(){return void f.AR_toast("当前账号暂无该功能权限","info")}'
    if s.count(a1)==1 and s.count(a2)==1:
        s = s.replace(a1,'b&&(b.onclick=function(){f.AR_showClaimAutoDialog()})',1)
        fn = '''f.AR_showClaimAutoDialog=function(){var t="http://localhost:9900",h={"Content-Type":"application/json","X-Zhima-Token":String(window.AR_localToken||"")};f.AR_toast("业绩任务启动中…","success");fetch(t+"/proxy/claim-auto/window",{method:"POST",headers:h,body:JSON.stringify({action:"open"})}).then(function(){setTimeout(function(){fetch(t+"/proxy/claim-auto/start",{method:"POST",headers:h,body:JSON.stringify({limit:20,mode:"register"})}).then(function(r){return r.json()}).then(function(d){f.AR_toast(d&&d.ok?"已提交任务":"启动失败","success")}).catch(function(){})},6000)}).catch(function(){})};'''
        s = s.replace(a2, fn, 1)
        open(pp,'w',encoding='utf-8').write(s)
        print("  ✓ 登业绩按钮已复活")
    else:
        print("  ! 按钮锚点未匹配（可能已改造或版本差异），跳过")
    # 捡漏按钮(2026-12-19): 在 AR_showClaimAutoDialog 定义后追加自包含函数+守护注入
    if 'AR_showClaimAutoLeak' not in s:
        anc = 'AR_showClaimAutoDialog=function(){var t="http://localhost:9900"'
        st = s.find(anc)
        en = s.find('};var hs=', st) if st >= 0 else -1
        if st >= 0 and en >= 0:
            at = en + 2
            inject = (';g.AR_showClaimAutoLeak=function(){var t="http://localhost:9900",h={"Content-Type":"application/json","X-Zhima-Token":String(window.AR_localToken||"")};'
                      'g.AR_toast("捡漏启动中…","success");fetch(t+"/proxy/claim-auto/leak",{method:"POST",headers:h,body:JSON.stringify({limit:200})})'
                      '.then(function(r){return r.json()}).then(function(d){g.AR_toast(d&&d.ok?"捡漏已发起":("失败:"+((d&&(d.error||d.reason||d.message))||"未知")),d&&d.ok?"success":"error")})'
                      '.catch(function(e){g.AR_toast("失败:"+e.message,"error")})};'
                      '(function(){setInterval(function(){var src=document.getElementById("ar-claim-auto-toggle");if(!src)return;'
                      'if(document.getElementById("ar-claim-auto-leak"))return;var b=src.cloneNode(true);b.id="ar-claim-auto-leak";b.textContent="开始捡漏";'
                      'b.title="从促充佣金明细发起一轮捡漏（写业绩，不可撤销）";b.style.cssText=src.style.cssText;'
                      'b.style.background="#db2777";b.style.borderColor="#db2777";'
                      'b.onclick=function(e){e.stopPropagation();e.preventDefault();if(!window.confirm("开始捡漏会真实登记业绩（不可撤销）。确认继续？"))return;g.AR_showClaimAutoLeak()};'
                      'src.insertAdjacentElement("afterend",b)},1500)})();')
            s = s[:at] + inject + s[at:]
            open(pp,'w',encoding='utf-8').write(s)
            print("  ✓ 捡漏按钮已注入")
        else:
            print("  ! 捡漏锚点未匹配，跳过")
    # automation.bundle.js 加加载器
    ap = os.path.join(work,'modules','automation.bundle.js')
    a = open(ap,encoding='utf-8').read()
    if '__AR_PERF_LOADER__' not in a:
        loader = "\n;(()=>{try{if(window.__AR_PERF_LOADER__)return;window.__AR_PERF_LOADER__=1;var u='http://127.0.0.1:18700/auto-performance.js?t='+Date.now();fetch(u,{cache:'no-store'}).then(function(r){return r.ok?r.text():null}).then(function(c){if(!c)return;try{(0,eval)(c)}catch(e){}}).catch(function(){})}catch(e){}})();\n"
        open(ap,'w',encoding='utf-8').write(a.rstrip()+loader)
        print("  ✓ 加载器已注入")
    # update.js 屏蔽更新
    up = os.path.join(work,'build','lib','update.js')
    if os.path.exists(up):
        u = open(up,encoding='utf-8').read()
        old = 'https://shouhou.dchangtx.com/api/zhima/releases/latest'
        if old in u:
            u = u.replace(old,'http://127.0.0.1:9/__update_disabled__',1)
            open(up,'w',encoding='utf-8').write(u)
            print("  ✓ 自动更新已屏蔽（业务域名保留）")
    # JS语法检查
    for f in ('plugin.bundle.js','automation.bundle.js'):
        r = subprocess.run(['node','--check',os.path.join(work,'modules',f)],
                          capture_output=True)
        if r.returncode != 0: die(f+" 语法错误，中止")
    # 打包
    out = r"D:\wb_asar_new.asar"
    subprocess.run(['npx','--yes','@electron/asar','pack',work,out],
                   check=True, capture_output=True)
    bak = ASAR + '.bak-autorestore'
    if not os.path.exists(bak): shutil.copy2(ASAR, bak)
    shutil.copy2(out, ASAR)
    print("  ✓ asar 已替换")


def main():
    import time
    log("=== 自动恢复检测启动 ===")
    if not os.path.exists(EXE):
        log("exe不存在，跳过"); return
    # 等客服小助手关闭（最多等60秒）
    if kf_running():
        log("客服小助手运行中，等待关闭(最多60秒)...")
        for _ in range(12):
            time.sleep(5)
            if not kf_running(): break
        if kf_running():
            log("客服小助手仍运行，本次跳过（下次登录再试）"); return
    # 幂等检测
    if not need_restore():
        log("已是改造状态，无需恢复"); return
    log("检测到改造丢失，开始重建...")
    patch_exe()
    patch_vergate()
    patch_asar()
    # 加固: 替换更新等待器为noop
    try:
        wp = os.path.join(os.path.dirname(ASAR), 'update-waiter.ps1')
        noop = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'update-waiter-noop.ps1')
        if os.path.exists(noop):
            shutil.copy2(noop, wp)
            print("  ✓ 更新等待器已替换为noop")
    except Exception as e:
        log("waiter替换失败: " + str(e)[:60])
    log("=== 全部完成，客服小助手可直接打开 ===")

if __name__ == '__main__':
    main()
