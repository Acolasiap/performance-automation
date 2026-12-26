# -*- coding: utf-8 -*-
"""1.1.372：修复「点击暂停没有反应」（批间空档误判未工作 + noteRunStatus 覆盖 paused 竞态 + confirm 阻塞）。

改动仅限两个 JS 文件（pyrt 不动）：
1) plugin.bundle.js：
   - bindPause 的 auto 分支改为按总开关 __arAutoState==='working'（或 runmode==='register'）判断值守中，
     批间 completed 空档期同样允许暂停；同步先写 localStorage.__arAutoState='paused' 并立即改状态文本「已暂停」；
     去掉 window.confirm 阻塞，直接 POST /proxy/claim-auto/stop，再 toast 成功提示。非 auto 按钮原逻辑不动。
   - 面板刷新：wa 定义与状态文本区分「工作中（running）」「巡检待命（__arAutoState=working 但批间未 running）」
     「已暂停（__arAutoState=paused）」，杜绝灯显示工作与暂停说未工作的矛盾。
2) automation.bundle.js：
   - noteRunStatus：只要 localStorage.__arAutoState === 'paused' 绝不回写 working，且清掉续跑 timer；
     非 paused 时也不再每次 running/completed 强写 working（仅 ls 为空未初始化时写一次），消除单一总开关被轮询覆盖竞态。
   - idleDelay：st==='stopped' 仅在 ls!=='working' 时置 paused（ls==='working' 视为非手动中断走退避续跑），
     stopped 纳入 completed/failed 的退避调度分支。
"""
import hashlib
import os
import shutil
import subprocess

ASAR_MOD = r'D:/upgrade_343/asar_new/modules'
PLUGIN = os.path.join(ASAR_MOD, 'plugin.bundle.js')
BUNDLE = os.path.join(ASAR_MOD, 'automation.bundle.js')

pb = open(PLUGIN, 'rb').read()
bb = open(BUNDLE, 'rb').read()
p_md5 = hashlib.md5(pb).hexdigest()
b_md5 = hashlib.md5(bb).hexdigest()
assert p_md5 == '277053e609b8e1262626468f1561873c', f'unexpected plugin base md5 {p_md5}'
assert b_md5 == 'f8f81e467d3ca9b55e97fa5ca59edf19', f'unexpected bundle base md5 {b_md5}'

for src in (PLUGIN, BUNDLE):
    bak = src + '.bak-before-372'
    if not os.path.exists(bak):
        shutil.copy2(src, bak)


def rep_once(s, old, new, label):
    cnt = s.count(old)
    assert cnt == 1, f'{label}: expected count 1, got {cnt}'
    return s.replace(old, new, 1)


# ---------------- plugin.bundle.js ----------------
p = pb.decode('utf-8').replace('\r\n', '\n')

# 1) bindPause onclick body
OLD_ONCLICK = """    b.onclick=function(e){
      e.stopPropagation();
      var mode=which==='auto'?'register':(which==='pickup'?'recheck':'leak');
      var nm=which==='auto'?'业绩自动化':(which==='pickup'?'尾量补漏':(which==='custom'?'自定义订单':'捡漏'));
      if(window.__AR_TS_RUNMODE__!==mode || (mode==='leak' && ((which==='custom')!==(window.__AR_TS_SOURCE__==='custom')))){
        if(window.AR_toast)window.AR_toast('当前'+nm+'未在工作','info');
        return;
      }
      if(!window.confirm('确认暂停'+nm+'？已处理的结果会保留。'))return;try{localStorage.setItem('__arAutoState','paused');window.__arManualPauseAt=Date.now()}catch(_){}
      var h={'Content-Type':'application/json','X-Zhima-Token':String(window.AR_localToken||'')};
      fetch('http://localhost:9900/proxy/claim-auto/stop',{method:'POST',headers:h,body:JSON.stringify({reason:'用户暂停'+nm})})
        .then(function(r){return r.json()})
        .then(function(d2){if(window.AR_toast)window.AR_toast(d2&&d2.ok?'已暂停':'暂停失败:'+((d2&&d2.error)||'未知'),d2&&d2.ok?'success':'error');window.__AR_TS_REFRESH__&&window.__AR_TS_REFRESH__();})
        .catch(function(err){if(window.AR_toast)window.AR_toast('暂停失败:'+err.message,'error');});
    };"""

NEW_ONCLICK = """    b.onclick=function(e){
      e.stopPropagation();
      var mode=which==='auto'?'register':(which==='pickup'?'recheck':'leak');
      var nm=which==='auto'?'业绩自动化':(which==='pickup'?'尾量补漏':(which==='custom'?'自定义订单':'捡漏'));
      if(which==='auto'){
        var lsAuto='';try{lsAuto=localStorage.getItem('__arAutoState')||''}catch(_e){}
        if(lsAuto!=='working' && window.__AR_TS_RUNMODE__!=='register'){
          try{localStorage.setItem('__arAutoState','paused')}catch(_e){}
          if(window.AR_toast)window.AR_toast('业绩自动化已是暂停状态','info');
          window.__AR_TS_REFRESH__&&window.__AR_TS_REFRESH__();
          return;
        }
        try{
          localStorage.setItem('__arAutoState','paused');
          window.__arManualPauseAt=Date.now();
          window.__arAutoContinueOff=true;
          if(window.__arAutoContinueTimer){clearTimeout(window.__arAutoContinueTimer);window.__arAutoContinueTimer=null}
        }catch(_e){}
        try{
          var stEl0=document.getElementById('ar-ts-auto-state');
          if(stEl0){stEl0.textContent='已暂停';stEl0.style.color='#f59e0b'}
        }catch(_e){}
        if(window.AR_toast)window.AR_toast('正在暂停业绩自动化…','info');
        var h0={'Content-Type':'application/json','X-Zhima-Token':String(window.AR_localToken||'')};
        fetch('http://localhost:9900/proxy/claim-auto/stop',{method:'POST',headers:h0,body:JSON.stringify({reason:'用户暂停业绩自动化'})})
          .then(function(r){return r.json()})
          .then(function(d2){
            if(window.AR_toast){
              if(d2&&d2.ok)window.AR_toast('已暂停（结果已保留），点「业绩自动化」按钮可恢复','success');
              else window.AR_toast('已暂停自动续跑（当前批次停止返回:'+((d2&&d2.error)||'未知')+'，可再点一次）','info');
            }
            window.__AR_TS_REFRESH__&&window.__AR_TS_REFRESH__();
          })
          .catch(function(err){if(window.AR_toast)window.AR_toast('自动续跑已停，当前批次停止接口异常:'+err.message,'error')});
        return;
      }
      if(window.__AR_TS_RUNMODE__!==mode || (mode==='leak' && ((which==='custom')!==(window.__AR_TS_SOURCE__==='custom')))){
        if(window.AR_toast)window.AR_toast('当前'+nm+'未在工作','info');
        return;
      }
      if(!window.confirm('确认暂停'+nm+'？已处理的结果会保留。'))return;
      var h={'Content-Type':'application/json','X-Zhima-Token':String(window.AR_localToken||'')};
      fetch('http://localhost:9900/proxy/claim-auto/stop',{method:'POST',headers:h,body:JSON.stringify({reason:'用户暂停'+nm})})
        .then(function(r){return r.json()})
        .then(function(d2){if(window.AR_toast)window.AR_toast(d2&&d2.ok?'已暂停':'暂停失败:'+((d2&&d2.error)||'未知'),d2&&d2.ok?'success':'error');window.__AR_TS_REFRESH__&&window.__AR_TS_REFRESH__();})
        .catch(function(err){if(window.AR_toast)window.AR_toast('暂停失败:'+err.message,'error');});
    };"""
p = rep_once(p, OLD_ONCLICK, NEW_ONCLICK, 'plugin bindPause onclick')

# 2) wa + state text
OLD_WA = "var wa=!!(run&&run.mode==='register'&&(run.status==='running'||(run.status==='completed'&&_ast==='working')));"
NEW_WA = "var wa=(_ast!=='paused')&&((_ast==='working')||!!(run&&run.mode==='register'&&run.status==='running'));"
p = rep_once(p, OLD_WA, NEW_WA, 'plugin wa calc')

OLD_SET_CALL = "        set('auto',wa,ca);set('leak',wl,cl);set('custom',wc,cc);set('pickup',wp,cp);"
NEW_SET_CALL = """        set('auto',wa,ca);set('leak',wl,cl);set('custom',wc,cc);set('pickup',wp,cp);
        try{
          var _stA=document.getElementById('ar-ts-auto-state'),_dtA=document.getElementById('ar-ts-auto-dot');
          if(_stA){
            if(_ast==='paused'){_stA.textContent='已暂停';_stA.style.color='#f59e0b';if(_dtA)_dtA.style.background='#f59e0b'}
            else if(wa&&(!run||run.status!=='running')){_stA.textContent='巡检待命';_stA.style.color='#4ade80';if(_dtA)_dtA.style.background='#4ade80'}
          }
        }catch(_e){}"""
p = rep_once(p, OLD_SET_CALL, NEW_SET_CALL, 'plugin set auto state label')

# 3) start button also clear manual pause off & timer
OLD_START = 'g.AR_toast("业绩任务启动中…","success");try{localStorage.setItem("__arAutoState","working")}catch(_){}'
NEW_START = 'g.AR_toast("业绩任务启动中…","success");try{localStorage.setItem("__arAutoState","working");window.__arManualPauseAt=null;window.__arAutoContinueOff=false;if(window.__arAutoContinueTimer){clearTimeout(window.__arAutoContinueTimer);window.__arAutoContinueTimer=null}}catch(_){}'
p = rep_once(p, OLD_START, NEW_START, 'plugin start reset flags')

p_out = p.encode('utf-8')
open(PLUGIN, 'wb').write(p_out)
print('plugin.bundle.js 372 written, bytes=', len(p_out), 'md5=', hashlib.md5(p_out).hexdigest())

# ---------------- automation.bundle.js ----------------
b = bb.decode('utf-8')

OLD_NOTE = 'noteRunStatus(e){const t=e.run?`${e.run.run_id}:${e.run.status}`:"idle";if(e.run){var stn=e.run.status,md=e.run.mode||"";try{if(stn==="running"){window.__arAutoContinueOff=false;if(md==="register"){window.__arAutoFailStreak=0;localStorage.setItem("__arAutoState","working")}}else if(stn==="completed"){if(md==="register"){window.__arAutoContinueOff=false;localStorage.setItem("__arAutoState","working")}}else if(stn==="stopped"){localStorage.setItem("__arAutoState","paused");window.__arAutoContinueOff=true;if(window.__arAutoContinueTimer){clearTimeout(window.__arAutoContinueTimer);window.__arAutoContinueTimer=null}}}catch(_){}}t!==this.lastRunStatus&&(this.lastRunStatus=t,this.log(`运行状态 ${t}`))}'

NEW_NOTE = 'noteRunStatus(e){const t=e.run?`${e.run.run_id}:${e.run.status}`:"idle";if(e.run){try{var ls=localStorage.getItem("__arAutoState")||"";if(ls==="paused"){window.__arAutoContinueOff=true;if(window.__arAutoContinueTimer){clearTimeout(window.__arAutoContinueTimer);window.__arAutoContinueTimer=null}}else{var stn=e.run.status,md=e.run.mode||"";if(stn==="running"||stn==="completed"){window.__arAutoContinueOff=false;if(md==="register")window.__arAutoFailStreak=0}if(!ls){localStorage.setItem("__arAutoState","working")}}}catch(_){}}t!==this.lastRunStatus&&(this.lastRunStatus=t,this.log(`运行状态 ${t}`))}'
b = rep_once(b, OLD_NOTE, NEW_NOTE, 'bundle noteRunStatus')

OLD_STOP_D = 'if(st==="stopped"){localStorage.setItem("__arAutoState","paused");ls="paused"}'
NEW_STOP_D = 'if(st==="stopped"&&ls!=="working"){try{localStorage.setItem("__arAutoState","paused")}catch(_){}ls="paused"}'
b = rep_once(b, OLD_STOP_D, NEW_STOP_D, 'bundle idleDelay stopped guard')

OLD_SCHED = 'if(st==="completed"||st==="failed"){var delay=20000;if(st==="failed"){'
NEW_SCHED = 'if(st==="completed"||st==="failed"||st==="stopped"){var delay=20000;if(st==="failed"){'
b = rep_once(b, OLD_SCHED, NEW_SCHED, 'bundle idleDelay sched branch')

b_out = b.encode('utf-8')
open(BUNDLE, 'wb').write(b_out)
print('automation.bundle.js 372 written, bytes=', len(b_out), 'md5=', hashlib.md5(b_out).hexdigest())

# syntax check with node
for f in (PLUGIN, BUNDLE):
    subprocess.run(['node', '--check', f], check=True)
print('node --check OK for both bundles')

# update plugin-integrity.json
import json
m_path = r'D:/upgrade_343/asar_new/build/plugin-integrity.json'
m = json.load(open(m_path, encoding='utf-8'))
m['automation.bundle.js'] = hashlib.sha256(b_out).hexdigest()
m['plugin.bundle.js'] = hashlib.sha256(p_out).hexdigest()
open(m_path, 'w', encoding='utf-8').write(json.dumps(m, indent=2))
print('plugin-integrity.json updated')
