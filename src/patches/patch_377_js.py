# -*- coding: utf-8 -*-
"""1.1.377 JS 补丁：尾量补漏防看门狗回收重载打断 + 任务持久化/重载自动接管 + 实时查询进度显示。

基线：
- automation.bundle.js = 1.1.374 线上热更版（md5 0489f03ebca1bdf0a1e0606b47fdd8f9）
- plugin.bundle.js     = 1.1.376 线上热更版（md5 9c8662c3bdb1a075133da21fc81a40a5）
仅改这两个热更 JS，pyrt 与 app.asar 不动。
"""
import os
import json
import hashlib
import subprocess

AUTO_SRC = r'D:/upgrade_343/out/automation-374.js'
PLUGIN_SRC = r'D:/upgrade_343/out/plugin-376.js'
AUTO_OUT = r'D:/upgrade_343/out/automation-377.js'
PLUGIN_OUT = r'D:/upgrade_343/out/plugin-377.js'

AUTO_MD5 = '0489f03ebca1bdf0a1e0606b47fdd8f9'
PLUGIN_MD5 = '9c8662c3bdb1a075133da21fc81a40a5'


def rep_once(s, old, new, label=''):
    c = s.count(old)
    assert c == 1, f'{label}: anchor count={c} (expected 1)'
    return s.replace(old, new, 1)


NEW_WATCHER = r'''/* __AR_PICKUP_WATCHER_377_START__ */;(function(){
  window.__arPickupWatcher=true;
  window.__arPickupWatcherVer='377';
  var BASE='http://localhost:9900';
  var JOB_KEY='__arPickupJob377';
  var myOwner='pko_'+Date.now()+'_'+Math.random().toString(36).slice(2,8);
  var runningLocal=false,localJobId='',busyTimer=null;

  function readJob(){try{var r=localStorage.getItem(JOB_KEY);return r?JSON.parse(r):null;}catch(e){return null;}}
  function writeJob(j){try{localStorage.setItem(JOB_KEY,JSON.stringify(j));}catch(e){}}
  function hdrs(){return {'Content-Type':'application/json','X-Zhima-Token':String(window.AR_localToken||'')};}

  function lockPerfBusy(on){
    try{
      if(on){
        if(!window.__arPkBusyLocked){
          Object.defineProperty(window,'__arPerfStepBusy',{
            configurable:true,enumerable:true,
            get:function(){return true;},
            set:function(v){}
          });
          window.__arPkBusyLocked=true;
        }
      }else if(window.__arPkBusyLocked){
        Object.defineProperty(window,'__arPerfStepBusy',{
          configurable:true,enumerable:true,writable:true,value:false
        });
        window.__arPkBusyLocked=false;
      }
    }catch(e){ if(!on){try{window.__arPerfStepBusy=false;}catch(_){}} }
  }

  function startBusyKeepAlive(){
    stopBusyKeepAlive();
    function beat(){
      try{
        var now=Date.now();
        window.__arPerfHeartbeat=now;
        var j=readJob();
        if(j&&runningLocal&&j.id===localJobId){j.hb=now;writeJob(j);}
      }catch(e){}
    }
    lockPerfBusy(true);
    beat();
    busyTimer=setInterval(beat,3000);
  }
  function stopBusyKeepAlive(){
    if(busyTimer){try{clearInterval(busyTimer);}catch(e){}busyTimer=null;}
    lockPerfBusy(false);
    try{window.__arPerfStepBusy=false;}catch(e){}
  }
  function resetLocal(){
    runningLocal=false;localJobId='';
    try{window.__arPickupBusy=false;}catch(e){}
    stopBusyKeepAlive();
  }

  function finishJob(j,ok,errMsg,dd){
    resetLocal();
    try{window.__arPickupDoneTs=Number((j&&j.req)||Date.now());}catch(e){}
    try{
      localStorage.setItem('__arPickupResult',JSON.stringify({
        ok:!!ok,
        error:errMsg||(dd&&dd.error)||'',
        picked:(dd&&Number(dd.picked||dd.candidates||0))||0,
        total:(dd&&Number(dd.candidates||dd.picked||0))||0,
        run_id:(dd&&(dd.run_id||(dd.run&&dd.run.run_id)))||'',
        at:Date.now()
      }));
      localStorage.setItem('__arPickupLiveProg',JSON.stringify({phase:ok?'submitted_backend':'failed',at:Date.now(),error:errMsg||''}));
    }catch(e){}
    try{localStorage.removeItem(JOB_KEY);localStorage.removeItem('__arPickupPending');localStorage.removeItem('__arPickupReq');}catch(e){}
  }

  function executeJob(j){
    if(runningLocal)return;
    runningLocal=true;
    localJobId=j.id;
    window.__arPickupBusy=true;
    try{localStorage.setItem('__arPickupLiveProg',JSON.stringify({phase:'star_list',at:Date.now()}));}catch(e){}
    startBusyKeepAlive();
    Promise.resolve()
      .then(function(){return window.__AR_PICKUP_QUERY__(null);})
      .then(function(res){
        var cur=readJob();
        if(!cur||cur.id!==localJobId){if(!cur)resetLocal();return null;}
        var items=(res&&res.items)||[];
        if(res&&res.error){finishJob(j,false,String(res.error),null);return null;}
        try{localStorage.setItem('__arPickupLiveProg',JSON.stringify({phase:'submitting_recheck',found:items.length,pages:(res&&res.pages)||0,at:Date.now()}));}catch(e){}
        return fetch(BASE+'/proxy/claim-auto/recheck',{method:'POST',headers:hdrs(),body:JSON.stringify({scope:'pickup',candidates:items,star_openids:(res&&res.starOpenids)||[]})})
          .then(function(r){return r.json();})
          .then(function(dd){
            var cur2=readJob();
            if(!cur2||cur2.id!==localJobId){if(!cur2)resetLocal();return;}
            var ok=!!(dd&&dd.ok);
            finishJob(j,ok,ok?'':String((dd&&(dd.error||dd.message))||'recheck 发起失败'),dd);
          });
      })
      .catch(function(err){finishJob(j,false,'尾量补漏查询/提交异常：'+String((err&&err.message)||err),null);});
  }

  function tick(){
    try{
      var req=Number(localStorage.getItem('__arPickupReq')||0);
      if(req>0){
        var ex=readJob();
        if(!ex){
          writeJob({id:'pk_'+req,req:req,phase:'query',startedAt:Date.now(),hb:Date.now(),owner:'',attempts:0});
          try{localStorage.setItem('__arPickupPending',String(req));}catch(e){}
        }
        try{localStorage.removeItem('__arPickupReq');}catch(e){}
      }
      var j=readJob();
      if(!j){if(runningLocal)resetLocal();return;}
      if(j.phase!=='query')return;
      var now=Date.now();
      if(runningLocal)return;
      if(j.owner&&j.owner!==myOwner&&now-Number(j.hb||0)<20000)return;
      if(Number(j.attempts||0)>=3||now-Number(j.startedAt||now)>35*60*1000){
        finishJob(j,false,'尾量补漏前端查询多次被中断未能完成（已尝试运行 '+Number(j.attempts||0)+' 次），本次已安全停止且未向后端提交候选',null);
        return;
      }
      j.owner=myOwner;
      j.attempts=Number(j.attempts||0)+1;
      j.hb=now;
      writeJob(j);
      executeJob(j);
    }catch(e){}
  }
  window.__arPickupTick377=tick;
  setInterval(tick,3000);
})();/* __AR_PICKUP_WATCHER_377_END__ */'''


def build_auto():
    raw = open(AUTO_SRC, 'rb').read()
    assert hashlib.md5(raw).hexdigest() == AUTO_MD5
    s = raw.decode('utf-8')

    # A) live progress in __AR_PICKUP_QUERY__ loop (scoped strictly to its function slice; another function shares similar loop vars)
    q_st = s.find('window.__AR_PICKUP_QUERY__=async function')
    assert q_st > 0
    q_end = s.find(';(function(){', q_st)
    assert q_end > q_st
    q_src = s[q_st:q_end]
    q_src = rep_once(q_src, 'var seen={},pages=1,empty=0;', 'var seen={},pages=1,empty=0;try{localStorage.setItem(\'__arPickupLiveProg\',JSON.stringify({phase:\'query\',pages:1,found:0,at:Date.now()}))}catch(_p0){}', 'loop_init_prog')
    q_src = rep_once(q_src, '      pages++;\n      if(countNew()===0)empty++;else empty=0;', "      pages++;\n      if(countNew()===0)empty++;else empty=0;\n      try{localStorage.setItem('__arPickupLiveProg',JSON.stringify({phase:'query',pages:pages,found:Object.keys(seen||{}).length,at:Date.now()}))}catch(_pg){}", 'loop_step_prog')
    s = s[:q_st] + q_src + s[q_end:]

    # B) replace __arPickupWatcher IIFE
    i_flag = s.find('if(window.__arPickupWatcher)return;window.__arPickupWatcher=true;')
    assert i_flag > 0
    st = s.rfind(';(function(){', 0, i_flag)
    assert st >= 0
    # brace match from first '{' after st
    b0 = s.find('{', st)
    depth, end, in_str, esc = 0, None, None, False
    for k in range(b0, len(s)):
        ch = s[k]
        if in_str:
            if esc: esc = False
            elif ch == '\\': esc = True
            elif ch == in_str: in_str = None
            continue
        if ch in ('"', "'", '`'): in_str = ch; continue
        if ch == '{': depth += 1
        elif ch == '}':
            depth -= 1
            if depth == 0:
                # close ')' and '()'
                close_end = s.find('})();', k)
                assert close_end == k, f'unexpected close pattern at {k}: {s[k:k+12]!r}'
                end = close_end + 5
                break
    assert end and end > st
    old_watcher = s[st:end]
    assert '__arPickupReq' in old_watcher and '__AR_PICKUP_QUERY__' in old_watcher
    print('old watcher block len:', len(old_watcher), 'count:', s.count(old_watcher))
    assert s.count(old_watcher) == 1
    s_new = s[:st] + NEW_WATCHER + s[end:]
    open(AUTO_OUT, 'wb').write(s_new.encode('utf-8'))
    subprocess.run(['node', '--check', AUTO_OUT], check=True)
    print('automation-377.js OK, md5=', hashlib.md5(open(AUTO_OUT,'rb').read()).hexdigest())
    return s_new


OLD_PK_PEND = "var _pkPend=false;try{var _pkT=Number(localStorage.getItem('__arPickupPending')||0);_pkPend=_pkT>0&&(Date.now()-_pkT)<1200000}catch(_e){}"
NEW_PK_PEND = "var _pkPend=false;try{var _pkT=Number(localStorage.getItem('__arPickupPending')||0);var _jR377=localStorage.getItem('__arPickupJob377');if(_jR377){var _j377=JSON.parse(_jR377);var _jhb377=Number((_j377&&(_j377.hb||_j377.startedAt))||0);_pkPend=!!(_jhb377>0&&(Date.now()-_jhb377)<35000);}else{_pkPend=_pkT>0&&(Date.now()-_pkT)<1200000;}}catch(_e){}"


def build_plugin():
    raw = open(PLUGIN_SRC, 'rb').read()
    assert hashlib.md5(raw).hexdigest() == PLUGIN_MD5
    s = raw.decode('utf-8').replace('\r\n', '\n')

    old_start = "      try{localStorage.removeItem('__arPickupResult')}catch(_){}\n      localStorage.setItem('__arPickupReq',String(Date.now()));\n      try{localStorage.setItem('__arPickupPending',String(Date.now()))}catch(_){}"
    new_start = "      try{localStorage.removeItem('__arPickupResult')}catch(_){}\n      try{var _pkNow=Date.now();localStorage.removeItem('__arPickupJob377');localStorage.setItem('__arPickupJob377',JSON.stringify({id:'pk_'+_pkNow,req:_pkNow,phase:'query',startedAt:_pkNow,hb:_pkNow,owner:'',attempts:0}));localStorage.setItem('__arPickupReq',String(_pkNow));localStorage.setItem('__arPickupPending',String(_pkNow));localStorage.setItem('__arPickupLiveProg',JSON.stringify({phase:'queued',at:_pkNow}));}catch(_e){}"
    s = rep_once(s, old_start, new_start, 'plugin_pickup_btn_start')

    s = rep_once(s, OLD_PK_PEND, NEW_PK_PEND, 'plugin_pk_pend_hb')

    old_set = "set('auto',wa,ca);set('leak',wl,cl);set('custom',wc,cc);set('pickup',wp,cp);"
    new_set = old_set + """
        try{
          var _stP377=document.getElementById('ar-ts-pickup-state');
          if(_stP377){
            if(_pkPend){
              var _lpTxt='';
              try{var _lp=JSON.parse(localStorage.getItem('__arPickupLiveProg')||'null');if(_lp){var _pg=Number(_lp.pages||0),_fd=Number(_lp.found||0);if(_lp.phase==='query')_lpTxt='（第 '+_pg+' 页，已找到 '+_fd+' 个候选）';else if(_lp.phase==='filtering')_lpTxt='（整理候选 '+_fd+' 个）';else if(_lp.phase==='submitting_recheck')_lpTxt='（正在提交候选到后端）';else _lpTxt='（准备实时星标排除集…）';}}catch(_e2){}
              _stP377.textContent='查客户中';_stP377.style.color='#0ea5e9';
              _stP377.title='尾量补漏正在搜索页查询候选客户'+_lpTxt+'。防看门狗回收保护已开启，查询完成后自动进入后端登记。';
            }else if(wp){
              _stP377.textContent='工作中';_stP377.style.color='#4ade80';
              _stP377.title='尾量补漏后端正在逐客户筛查/判定/登记，右侧数字为今日补漏登记成功数。';
            }else{
              _stP377.title='尾量补漏当前空闲';
            }
          }
        }catch(_e3){}"""
    s = rep_once(s, old_set, new_set, 'plugin_pickup_card_label')
    open(PLUGIN_OUT, 'wb').write(s.encode('utf-8'))
    subprocess.run(['node', '--check', PLUGIN_OUT], check=True)
    print('plugin-377.js OK, md5=', hashlib.md5(open(PLUGIN_OUT,'rb').read()).hexdigest())

    # sync asar_new source mirrors & integrity manifest (source consistency only; asar binary untouched)
    open(r'D:/upgrade_343/asar_new/modules/automation.bundle.js', 'wb').write(open(AUTO_OUT, 'rb').read())
    open(r'D:/upgrade_343/asar_new/modules/plugin.bundle.js', 'wb').write(open(PLUGIN_OUT, 'rb').read())
    m = json.load(open(r'D:/upgrade_343/asar_new/build/plugin-integrity.json', encoding='utf-8'))
    m['automation.bundle.js'] = hashlib.sha256(open(AUTO_OUT, 'rb').read()).hexdigest()
    m['plugin.bundle.js'] = hashlib.sha256(open(PLUGIN_OUT, 'rb').read()).hexdigest()
    open(r'D:/upgrade_343/asar_new/build/plugin-integrity.json', 'w', encoding='utf-8').write(json.dumps(m, indent=2) + '\n')
    print('asar_new mirrors & plugin-integrity.json synced')


if __name__ == '__main__':
    build_auto()
    build_plugin()
