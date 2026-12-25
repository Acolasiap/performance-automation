# -*- coding: utf-8 -*-
"""任务状态栏改为 Tab 切换：业绩自动化 / 捡漏 / 自定义订单。"""
import os as _self_os, sys as _self_sys
_self_dir = _self_os.path.dirname(_self_os.path.abspath(__file__))
if _self_dir not in _self_sys.path:
    _self_sys.path.insert(0, _self_dir)
import os
from patch_io import env_path

P = env_path('P', r"D:\asar_current\modules\plugin.bundle.js")
d = open(P, encoding="utf-8").read()

start = d.find(";setInterval(function(){", d.find("ar-claim-custom"))
if start < 0:
    raise SystemExit("找不到任务状态代码块起点")
# 括号配对找结束
begin = d.find('{', start)
depth = 0
end = None
for k in range(begin, len(d)):
    if d[k] == '{': depth += 1
    elif d[k] == '}':
        depth -= 1
        if depth == 0:
            end = k + 1
            break
if end is None:
    raise SystemExit("找不到代码块结束")
old = d[start:end]
print("原代码块长度", len(old))

NEW = r''';setInterval(function(){
  if(document.getElementById('ar-task-status')) return;
  var stats=document.getElementById('ar-stats'), auto=document.getElementById('ar-automation');
  if(!stats||!auto) return;
  var sec=document.createElement('section'); sec.id='ar-task-status';
  sec.style.cssText='margin:8px 0;padding:10px 12px;background:rgba(255,255,255,0.05);border:1px solid rgba(148,163,184,0.14);border-radius:10px;color:#e2e8f0;font-size:12px';
  var TABS=[['auto','业绩自动化'],['leak','捡漏'],['custom','自定义订单']];
  var tabsHtml='<div style="display:flex;gap:4px;background:rgba(0,0,0,0.2);padding:3px;border-radius:8px;margin-bottom:10px">';
  for(var ti=0;ti<TABS.length;ti++){
    tabsHtml+='<div class="ar-ts-tab" data-t="'+TABS[ti][0]+'" style="flex:1;text-align:center;padding:6px 4px;font-size:12px;color:'+(ti===0?'#93c5fd':'#94a3b8')+';background:'+(ti===0?'rgba(59,130,246,0.18)':'transparent')+';border-radius:6px;cursor:pointer;user-select:none;white-space:nowrap;font-weight:'+(ti===0?'500':'400')+'">'+TABS[ti][1]+'</div>';
  }
  tabsHtml+='</div>';
  var cardsHtml='';
  for(var ci=0;ci<TABS.length;ci++){
    var key=TABS[ci][0], label=TABS[ci][1];
    cardsHtml+='<div class="ar-ts-card'+(ci===0?'':' ar-ts-hidden')+'" data-c="'+key+'" style="padding:8px 10px;background:rgba(0,0,0,0.15);border:1px solid rgba(148,163,184,0.16);border-radius:8px'+(ci===0?'':' display:none')+'">'+
      '<div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:5px"><span style="color:#94a3b8">'+label+'</span><button id="ar-ts-'+key+'-pause" title="暂停'+label+'" style="margin-left:auto;margin-right:6px;padding:1px 7px;font-size:11px;line-height:1.4;border:1px solid #ef4444;border-radius:5px;background:rgba(239,68,68,0.12);color:#ef4444;cursor:pointer">暂停</button><span id="ar-ts-'+key+'-dot" style="display:inline-block;width:8px;height:8px;border-radius:50%;background:#ef4444"></span></div>'+
      '<div style="font-size:11px;color:#94a3b8">状态：<span id="ar-ts-'+key+'-state" style="color:#ef4444;font-weight:500">空闲</span></div>'+
      '<div style="font-size:11px;color:#94a3b8;margin-top:3px">今日已提交：<span id="ar-ts-'+key+'-count" style="color:#4ade80;font-weight:500">0</span> 单</div>'+
    '</div>';
  }
  sec.innerHTML='<div style="font-size:13px;font-weight:500;color:#f8fafc;margin-bottom:8px">任务状态</div>'+tabsHtml+cardsHtml;
  auto.parentNode.insertBefore(sec, auto);
  // Tab 切换
  sec.querySelectorAll('.ar-ts-tab').forEach(function(t){
    t.onclick=function(){
      sec.querySelectorAll('.ar-ts-tab').forEach(function(x){x.style.color='#94a3b8';x.style.background='transparent';x.style.fontWeight='400';});
      sec.querySelectorAll('.ar-ts-card').forEach(function(x){x.style.display='none';});
      t.style.color='#93c5fd';t.style.background='rgba(59,130,246,0.18)';t.style.fontWeight='500';
      var c=sec.querySelector('.ar-ts-card[data-c="'+t.dataset.t+'"]');
      if(c)c.style.display='block';
    };
  });
  window.__AR_TS_REFRESH__=function(){
    var set=function(w,working,c){
      var st=document.getElementById('ar-ts-'+w+'-state'),dt=document.getElementById('ar-ts-'+w+'-dot'),cn=document.getElementById('ar-ts-'+w+'-count');
      if(st){st.textContent=working?'工作中':'空闲';st.style.color=working?'#4ade80':'#ef4444';}
      if(dt)dt.style.background=working?'#4ade80':'#ef4444';
      if(cn)cn.textContent=String(c||0);
    };
    var h={'Content-Type':'application/json','X-Zhima-Token':String(window.AR_localToken||'')};
    fetch('http://localhost:9900/proxy/claim-auto/status',{headers:h,cache:'no-store'})
      .then(function(r){return r.json()})
      .then(function(d){
        var run=d&&d.run;
        window.__AR_TS_RUNMODE__=(run&&run.status==='running')?run.mode:'';
        window.__AR_TS_SOURCE__=((run&&run.filters)||{}).source||'';
        var wa=!!(run&&run.mode==='register'&&run.status==='running');
        var wl=!!(run&&run.mode==='leak'&&run.status==='running'&&window.__AR_TS_SOURCE__!=='custom');
        var wc=!!(run&&run.mode==='leak'&&run.status==='running'&&window.__AR_TS_SOURCE__==='custom');
        var ca=0,cl=0,cc=0,n=new Date();
        var me=(document.querySelector('.kefu_name')||{}).innerText||''; me=String(me).trim();
        ((d&&d.recent_runs)||[]).forEach(function(x){
          if(!x.started_at)return;var t=new Date(x.started_at*1000);
          if(t.getFullYear()!==n.getFullYear()||t.getMonth()!==n.getMonth()||t.getDate()!==n.getDate())return;
          var sn=String((((x.filters)||{}).staff_name)||'').trim();
          if(!sn||sn!==me)return;
          var v=Number((x.stats&&x.stats.registered)||0);
          var src=String((((x.filters)||{}).source)||'');
          if(x.mode==='leak'){ if(src==='custom')cc+=v; else cl+=v; }
          else ca+=v;
        });
        set('auto',wa,ca);set('leak',wl,cl);set('custom',wc,cc);
      }).catch(function(){});
  };
  window.__AR_TS_RUNMODE__='';
  window.__AR_TS_SOURCE__='';
  var bindPause=function(which){
    var b=document.getElementById('ar-ts-'+which+'-pause');
    if(!b)return;
    b.onclick=function(e){
      e.stopPropagation();
      var mode=which==='auto'?'register':'leak';
      var nm=which==='auto'?'业绩自动化':(which==='custom'?'自定义订单':'捡漏');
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
    };
  };
  bindPause('auto');bindPause('leak');bindPause('custom');
  window.__AR_TS_REFRESH__();
  if(!window.__AR_TS_TIMER__)window.__AR_TS_TIMER__=setInterval(function(){if(window.__AR_TS_REFRESH__)window.__AR_TS_REFRESH__()},3000);
}'''

d = d[:start] + NEW + d[end:]
open(P, "w", encoding="utf-8").write(d)
print("任务状态栏改为 Tab 切换，文件大小", len(d))
