# -*- coding: utf-8 -*-
"""1.1.368 automation.bundle.js：收集路由复位 + 永不死睡的自动续跑（基于 367 bundle）。

只替换 3 处精确文本（各断言 count==1）：
1) q(e,t) 头部：收集前强制复位到 #/chat/receive 并等待 .list-filter-tab；若已在聊天 hash 但 DOM 卡住则切换 type 参数重挂载；
   内部找星标入口超时 8s -> 12s。不改 q 的「本月筛选 + skip_ids」业务收集口径。
2) idleDelay(e)：删除 collected<=20 永久关闸（__arAutoContinueOff）和 mode!=="register" 阻断。
   - completed(register)：有收集 20s 接下一批；0 收集空轮退避 45s/90s/180s 封顶继续巡检（永不暂停）。
   - failed：退避 60s/120s/300s 封顶自动重开。
   - completed/failed(非 register)：只要 __arAutoState !== 'paused'，20s 后接回 register（补漏跑完自动回主轮）。
   - stopped 或 __arAutoState==='paused'：清掉待执行续跑 timer，保持暂停（尊重用户手动停止）。
   - 单 timer（window.__arAutoContinueTimer）防重复堆叠；触发前二次查 /status 确认无 running run 且非 paused 才 POST start。
3) noteRunStatus(e)：只在 register running/completed 写 'working'；非 register 运行不改开关状态；stopped 才写 'paused'；failed 永不写 'paused'。
"""
import sys
import hashlib
import shutil
import os

sys.path[:0] = ['D:/2026-12-04-23-31-49']
from patch_io import env_path, write_output

BUNDLE = env_path('BUNDLE_368_SRC', r'D:/upgrade_343/asar_new/modules/automation.bundle.js')
OUT = env_path('BUNDLE_368_OUT', BUNDLE)

Q_OLD = (
    'async function q(e,t){const r=p();if(!r)throw new Error("页面 store 不可用");\n'
    ' if(await async function(e){if(e.state.receive?.lable===u)return;const t=await async function(){const e=Date.now()+8e3;'
)

Q_NEW = (
    'async function q(e,t){\n'
    ' // 1.1.368：收集前强制复位到聊天接待视图，避免搜索/切页残留找不到星标入口而判死整轮\n'
    ' try{\n'
    '  var _chatH="#/chat/receive?wechatapp_id=506998&type=2";\n'
    '  if(location.hash.indexOf("/chat/receive")<0){location.hash=_chatH}\n'
    '  for(var _w0=0;_w0<40;_w0++){if(location.hash.indexOf("/chat/receive")>=0&&p())break;await d(200)}\n'
    '  if(!document.querySelector(".list-filter-tabs .list-filter-tab")){\n'
    '   for(var _w1=0;_w1<15;_w1++){if(document.querySelector(".list-filter-tabs .list-filter-tab"))break;await d(200)}\n'
    '   if(!document.querySelector(".list-filter-tabs .list-filter-tab")){\n'
    '    try{location.hash="#/chat/receive?wechatapp_id=506998&type=1";await d(500);location.hash=_chatH}catch(_){}\n'
    '   }\n'
    '  }\n'
    '  for(var _w2=0;_w2<75;_w2++){if(N()||(p()&&p().state&&p().state.receive&&p().state.receive.lable===u))break;await d(200)}\n'
    ' }catch(_){}\n'
    ' const r=p();if(!r)throw new Error("页面 store 不可用");\n'
    ' if(await async function(e){if(e.state.receive?.lable===u)return;const t=await async function(){const e=Date.now()+12e3;'
)

IDLE_OLD = 'idleDelay(e){var st=e.run&&e.run.status;if(st==="completed"&&!0!==window.__arAutoContinueOff){var self=this;setTimeout(function(){try{if(self.stopped||!0===window.__arAutoContinueOff)return;fetch("http://localhost:9900/proxy/claim-auto/status",{headers:{"X-Zhima-Token":String(window.AR_localToken||"")}}).then(function(r){return r.json()}).then(function(d){if(d&&d.run&&d.run.status==="completed"){if(d.run.mode!=="register")return;var sc=(d.run.stats&&d.run.stats.collected)||0;if(sc<=20){window.__arAutoContinueOff=true;try{localStorage.setItem("__arAutoState","paused")}catch(_){}return}window.__arEmptyRounds=0;if(window.__arEmptyRounds>=3){window.__arAutoContinueOff=true;return}{window.__arLastAutoStart=Date.now();return fetch("http://localhost:9900/proxy/claim-auto/start",{method:"POST",headers:{"Content-Type":"application/json","X-Zhima-Token":String(window.AR_localToken||"")},body:JSON.stringify({limit:0,mode:"register"})})}}}).catch(function(){})}catch(_){}},20000);return 22000}return"number"==typeof e.retry_after_ms&&e.retry_after_ms>0?e.retry_after_ms:function(e){const t=null==e?"":String(e);return""!==t&&!R.includes(t)}(st)?500:5e3}'

IDLE_NEW = (
    'idleDelay(e){'
    'var self=this,st=e&&e.run&&e.run.status,md=e&&e.run&&e.run.mode||"";'
    'var pollDelay="number"==typeof e.retry_after_ms&&e.retry_after_ms>0?e.retry_after_ms:function(t){const n=null==t?"":String(t);return""!==n&&!R.includes(t)}(st)?500:5e3;'
    'try{'
    'var ls=localStorage.getItem("__arAutoState")||"";'
    'if(st==="stopped"){localStorage.setItem("__arAutoState","paused");ls="paused"}'
    'if(ls==="paused"){'
    'if(window.__arAutoContinueTimer){clearTimeout(window.__arAutoContinueTimer);window.__arAutoContinueTimer=null}'
    'return pollDelay'
    '}'
    'if(st==="completed"||st==="failed"){'
    'var delay=20000;'
    'if(st==="failed"){'
    'var fs=(window.__arAutoFailStreak||0)+1;window.__arAutoFailStreak=fs;'
    'delay=fs<=1?60000:(fs===2?120000:300000)'
    '}else if(md==="register"){'
    'var col=(e.run.stats&&e.run.stats.collected)||0;'
    'if(col<=0){var es=(window.__arEmptyStreak||0)+1;window.__arEmptyStreak=es;delay=es<=1?45000:(es===2?90000:180000)}'
    'else{window.__arEmptyStreak=0;window.__arAutoFailStreak=0;delay=20000}'
    '}else{'
    'window.__arEmptyStreak=0;window.__arAutoFailStreak=0;delay=20000'
    '}'
    'if(window.__arAutoContinueTimer)clearTimeout(window.__arAutoContinueTimer);'
    'window.__arAutoContinueTimer=setTimeout(function(){'
    'window.__arAutoContinueTimer=null;'
    'try{'
    'if(self.stopped)return;'
    'if((localStorage.getItem("__arAutoState")||"")==="paused")return;'
    'if(window.__arLastAutoStart&&Date.now()-window.__arLastAutoStart<20000)return;'
    'fetch("http://localhost:9900/proxy/claim-auto/status",{headers:{"X-Zhima-Token":String(window.AR_localToken||"")}}).then(function(r){return r.json()}).then(function(d){'
    'try{'
    'if((localStorage.getItem("__arAutoState")||"")==="paused")return;'
    'if(d&&d.run&&d.run.status==="running")return;'
    'window.__arLastAutoStart=Date.now();'
    'fetch("http://localhost:9900/proxy/claim-auto/start",{method:"POST",headers:{"Content-Type":"application/json","X-Zhima-Token":String(window.AR_localToken||"")},body:JSON.stringify({limit:0,mode:"register"})}).catch(function(){})'
    '}catch(_){}'
    '}).catch(function(){})'
    '}catch(_){}'
    '},delay);'
    'return Math.min(pollDelay,20000)'
    '}'
    '}catch(_){}'
    'return pollDelay'
    '}')

NOTE_OLD = 'noteRunStatus(e){const t=e.run?`${e.run.run_id}:${e.run.status}`:"idle";if(e.run){var stn=e.run.status,md=e.run.mode||"";if(md==="register"){if(stn==="running"){var last=window.__arLastAutoStart||0;if(!last||Date.now()-last>30000){window.__arAutoContinueOff=false;window.__arEmptyRounds=0}try{localStorage.setItem("__arAutoState","working")}catch(_){}}else if(stn==="completed"){var scn=(e.run.stats&&e.run.stats.collected)||0;if(scn<=20){window.__arAutoContinueOff=true;window.__arEmptyRounds=0;try{localStorage.setItem("__arAutoState","paused")}catch(_){}}else{window.__arAutoContinueOff=false;window.__arEmptyRounds=0;try{localStorage.setItem("__arAutoState","working")}catch(_){}}}else{try{localStorage.setItem("__arAutoState","paused")}catch(_){}}}else{try{localStorage.setItem("__arAutoState","idle")}catch(_){}}}t!==this.lastRunStatus&&(this.lastRunStatus=t,this.log(`运行状态 ${t}`))}'

NOTE_NEW = (
    'noteRunStatus(e){'
    'const t=e.run?`${e.run.run_id}:${e.run.status}`:"idle";'
    'if(e.run){'
    'var stn=e.run.status,md=e.run.mode||"";'
    'try{'
    'if(stn==="running"){'
    'window.__arAutoContinueOff=false;'
    'if(md==="register"){window.__arAutoFailStreak=0;localStorage.setItem("__arAutoState","working")}'
    '}else if(stn==="completed"){'
    'if(md==="register"){window.__arAutoContinueOff=false;localStorage.setItem("__arAutoState","working")}'
    '}else if(stn==="stopped"){'
    'localStorage.setItem("__arAutoState","paused");window.__arAutoContinueOff=true;'
    'if(window.__arAutoContinueTimer){clearTimeout(window.__arAutoContinueTimer);window.__arAutoContinueTimer=null}'
    '}'
    '}catch(_){}'
    '}'
    't!==this.lastRunStatus&&(this.lastRunStatus=t,this.log(`运行状态 ${t}`))'
    '}'
)


def main():
    s = open(BUNDLE, encoding='utf-8').read()
    if os.path.abspath(BUNDLE) == os.path.abspath(OUT):
        bak = os.path.join(os.path.dirname(BUNDLE), 'automation.bundle.js.bak-367')
        if not os.path.exists(bak):
            shutil.copy2(BUNDLE, bak)
    for label, old in [('Q_OLD', Q_OLD), ('IDLE_OLD', IDLE_OLD), ('NOTE_OLD', NOTE_OLD)]:
        assert s.count(old) == 1, f'{label} count={s.count(old)}'
    s = s.replace(Q_OLD, Q_NEW, 1).replace(IDLE_OLD, IDLE_NEW, 1).replace(NOTE_OLD, NOTE_NEW, 1)
    # 语法自检：用 node --check 校验整包（通过临时 .js 文件）
    tmp = r'D:/upgrade_343/_check_368_bundle.js'
    open(tmp, 'w', encoding='utf-8').write(s)
    import subprocess
    r = subprocess.run(['node', '--check', tmp], capture_output=True, text=True)
    assert r.returncode == 0, f'node syntax check failed: {r.stderr}'
    try:
        os.remove(tmp)
    except Exception:
        pass
    raw_out = s.encode('utf-8')
    write_output(OUT, raw_out)
    print('bundle 368 written', OUT, len(raw_out), 'md5', hashlib.md5(raw_out).hexdigest())


if __name__ == '__main__':
    main()
