# -*- coding: utf-8 -*-
"""1.1.376 plugin.bundle.js：开始捡漏即时反馈面板 + 0 待办冷却原因解释 + 强制重扫 + 24h/30min 到期自动兜底扫。

基线：当前线上热更 plugin.bundle.js（md5 28471981f704fcff14473bf8df0403f8，即 1.1.372 生效版）。
只替换 g.AR_showClaimAutoLeak 赋值段（自定义订单按钮调用 g.AR_showClaimAutoLeak("custom") 保持兼容）；
不动 bindPause、noteRunStatus、主轮自动续跑逻辑。
"""
import os
import json
import hashlib
import subprocess

SRC_PLUGIN = r'C:/Users/Administrator/AppData/Roaming/zhima-desktop/zhima-hotpatch/modules/plugin.bundle.js'
OUT_PLUGIN = r'D:/upgrade_343/out/plugin-376.js'
ASAR_PLUGIN = r'D:/upgrade_343/asar_new/modules/plugin.bundle.js'
INTEGRITY = r'D:/upgrade_343/asar_new/build/plugin-integrity.json'
EXPECT_MD5 = '28471981f704fcff14473bf8df0403f8'

OLD_BLOCK = open(r'D:/upgrade_343/manual_audit/leak_btn_375_snippet.txt', encoding='utf-8').read()

NEW_BLOCK = r'''/* __AR_LEAK_376_START__ */(function(){
var BASE="http://localhost:9900";
function hdrs(){return {"Content-Type":"application/json","X-Zhima-Token":String(window.AR_localToken||"")};}
function esc(s){return String(s==null?"":s).replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;");}
function pad2(n){n=String(n);return n.length<2?"0"+n:n;}
function fmtHM(sec){if(!sec)return"--:--";var d=new Date(sec*1000);return pad2(d.getHours())+":"+pad2(d.getMinutes());}
function fmtMDHM(sec){if(!sec)return"—";var d=new Date(sec*1000);return (d.getMonth()+1)+"月"+d.getDate()+"日 "+pad2(d.getHours())+":"+pad2(d.getMinutes());}
function toast(msg,type){try{if(typeof g.AR_toast==="function")g.AR_toast(msg,type||"info");}catch(e){}}
function btnId(src){return src==="custom"?"ar-claim-custom":"ar-claim-auto-leak";}
function setBtn(src,text,dis){var b=document.getElementById(btnId(src));if(!b)return;if(!b.getAttribute("data-orig-text"))b.setAttribute("data-orig-text",b.textContent||(src==="custom"?"自定义订单":"开始捡漏"));b.textContent=text||b.getAttribute("data-orig-text");b.disabled=!!dis;b.style.opacity=dis?"0.65":"";}
function closeCard(){var el=document.getElementById("ar-leak-progress-modal");if(el&&el.parentNode)el.parentNode.removeChild(el);}
function showCard(title,html,buttons){
  var id="ar-leak-progress-modal",el=document.getElementById(id);
  if(!el){
    el=document.createElement("div");el.id=id;
    el.style.cssText="position:fixed;left:0;top:0;right:0;bottom:0;z-index:2147483646;background:rgba(15,23,42,0.38);display:flex;align-items:center;justify-content:center;";
    el.innerHTML='<div id="ar-leak-card-box" style="background:#fff;color:#1e293b;border-radius:12px;box-shadow:0 20px 50px rgba(0,0,0,.25);width:min(500px,calc(100vw - 32px));max-height:85vh;overflow:auto;padding:20px 22px;font-family:system-ui,-apple-system,sans-serif;font-size:14px;line-height:1.6;">'
      +'<div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:10px;"><div id="ar-leak-card-title" style="font-size:17px;font-weight:700;"></div>'
      +'<button type="button" id="ar-leak-card-x" style="border:none;background:none;font-size:22px;color:#64748b;cursor:pointer;padding:0 4px;" title="关闭提示（不影响后台运行）">×</button></div>'
      +'<div id="ar-leak-card-body"></div><div id="ar-leak-card-actions" style="margin-top:16px;display:flex;flex-wrap:wrap;gap:8px;justify-content:flex-end;"></div></div>';
    document.body.appendChild(el);
    document.getElementById("ar-leak-card-x").onclick=closeCard;
    el.onclick=function(ev){if(ev.target===el)closeCard();};
  }
  document.getElementById("ar-leak-card-title").textContent=title;
  document.getElementById("ar-leak-card-body").innerHTML=html||"";
  var act=document.getElementById("ar-leak-card-actions");act.innerHTML="";
  (buttons||[]).forEach(function(b){
    var btn=document.createElement("button");btn.type="button";btn.textContent=b.label;
    btn.setAttribute("data-act",b.key||b.label);
    btn.style.cssText="border:1px solid "+(b.primary?"#db2777":"#cbd5e1")+";background:"+(b.primary?"#db2777":"#fff")+";color:"+(b.primary?"#fff":"#334155")+";border-radius:8px;padding:6px 14px;font-size:13px;cursor:pointer;";
    btn.onclick=function(){b.onClick(btn);};act.appendChild(btn);
  });
  return el;
}
function apiPost(path,body){return fetch(BASE+path,{method:"POST",headers:hdrs(),body:JSON.stringify(body||{})}).then(function(r){return r.json().catch(function(){return {ok:false,error:"HTTP "+r.status};}).then(function(d){d=d||{};if(d.__http_status===undefined)d.__http_status=r.status;return d;});});}
function apiGet(path){return fetch(BASE+path,{method:"GET",headers:hdrs()}).then(function(r){return r.json();});}
function ledgerSummary(src){if(src==="custom")return Promise.resolve(null);return apiGet("/proxy/claim-auto/index?view=commission&page=1&page_size=1").then(function(d){return d&&d.ok?d:null;}).catch(function(){return null;});}
function ledgerLinesHtml(summ){
  if(!summ||!summ.counts)return "";
  var c=summ.counts,cd=summ.cooldown||{},parts=[];
  function row(lbl,val,color){return '<div style="display:flex;justify-content:space-between;padding:3px 0;border-bottom:1px dashed #f1f5f9;"><span style="color:#475569;">'+lbl+'</span><b style="color:'+(color||"#0f172a")+';">'+val+'</b></div>';}
  parts.push('<div style="margin-top:10px;padding:10px 12px;background:#f8fafc;border-radius:8px;">');
  parts.push('<div style="font-weight:600;margin-bottom:4px;">本月佣金台账现状（共 '+esc(summ.total||0)+' 单）</div>');
  if(c.registered)parts.push(row("已登记业绩",c.registered,"#16a34a"));
  if(c.double)parts.push(row("双记已登记",c.double,"#16a34a"));
  if(c.invalid)parts.push(row("已判无效",c.invalid));
  if(c.excluded)parts.push(row("已排除 / 清单已有",c.excluded));
  if(c.disputed)parts.push(row("争议挂起",c.disputed));
  if(c.skipped)parts.push(row("已跳过",c.skipped));
  if(c.pending)parts.push(row("尚未处理 pending",c.pending,"#db2777"));
  parts.push(row("失败冷却中（failed）",c.failed||0,(c.failed?"#d97706":"#64748b")));
  parts.push('</div>');
  if((c.failed||0)>0||cd.not_found_total||cd.transient_total){
    parts.push('<div style="margin-top:10px;padding:10px 12px;background:#fffbeb;border-radius:8px;font-size:13px;">');
    parts.push('<div style="font-weight:600;margin-bottom:4px;color:#92400e;">失败单分级冷却规则（当前生效）</div>');
    parts.push('<div>· <b>搜不到人 / 结果过多不敢认</b>（共 '+esc(cd.not_found_total||0)+' 条）：每 <b>24 小时</b>兜底重搜 1 次；当前冷却中 <b>'+esc(cd.not_found_cooling||0)+'</b> 条'+(cd.not_found_next_at?('，最早 <b>'+fmtMDHM(cd.not_found_next_at)+'</b> 起陆续到期'):'')+'。</div>');
    parts.push('<div style="margin-top:4px;">· <b>临时技术故障</b>（会话没加载好/超时/历史没读全等，共 '+esc(cd.transient_total||0)+' 条）：每 <b>30 分钟</b>自动重试；当前冷却中 <b>'+esc(cd.transient_cooling||0)+'</b> 条'+(cd.transient_next_at?('，最早 <b>'+fmtHM(cd.transient_next_at)+'</b> 起到期'):'')+'。</div>');
    parts.push('<div style="margin-top:6px;color:#78716c;">提示：当主轮处于「工作中（working）」且引擎空闲、有冷却到期单时，系统会每 30 分钟最多自动兜底扫一次，跑完自动回到主轮，不需要反复手动点。</div>');
    parts.push('</div>');
  }
  return parts.join("");
}
function statLineHtml(st){
  st=st||{};
  return '<div style="display:grid;grid-template-columns:1fr 1fr;gap:6px 18px;margin:6px 0;">'
    +'<div>命中/处理： <b>'+esc(st.hit||0)+'</b></div>'
    +'<div>新登记业绩： <b style="color:#16a34a;">'+esc((st.registered||0)+(st.registered_double||0))+'</b></div>'
    +'<div>判无效： <b>'+esc(st.invalid||0)+'</b></div>'
    +'<div>跳过： <b>'+esc(st.skipped||0)+'</b></div>'
    +'<div>取人/技术未成功： <b style="color:#d97706;">'+esc(st.failed||0)+'</b></div>'
    +'<div>出图： <b>'+esc(st.evidence||0)+'</b></div>'
    +'</div>';
}
function resumeMainIfNeededHtml(){
  try{if(localStorage.getItem("__arAutoState")!=="working")return '<div style="margin-top:8px;color:#b45309;font-size:13px;">当前主轮「业绩自动化」处于暂停状态，所以捡漏跑完后主轮不会自动续跑。</div>';}catch(e){}
  return '';
}
function resumeMainWorking(){
  try{localStorage.setItem("__arAutoState","working");window.__arManualPauseAt=null;window.__arAutoContinueOff=false;if(window.__arAutoContinueTimer){clearTimeout(window.__arAutoContinueTimer);window.__arAutoContinueTimer=null;}}catch(e){}
  apiPost("/proxy/claim-auto/window",{action:"open"});
  return apiPost("/proxy/claim-auto/start",{limit:0,mode:"register"});
}

function finishLeakUI(src, runId, lastRun){
  setBtn(src,"",false);
  window.__arLeakManualRunning=false;
  ledgerSummary(src).then(function(summ){
    var st=(lastRun&&lastRun.stats)||{};
    var processed=(st.hit||0)+(st.invalid||0)+(st.skipped||0)+(st.failed||0)+(st.registered||0);
    var zero=processed===0;
    var title=src==="custom"?"自定义订单本轮结果":"捡漏本轮结果";
    var html='';
    if(zero){
      html+='<div style="padding:10px 12px;background:#eff6ff;border-radius:8px;color:#1e40af;margin-bottom:8px;"><b>本轮没有可捡的待办单（已正常跑完，非卡死）。</b><br/>原因：台账中没有「新待办 / 冷却已到期」的可处理订单（多数已被之前轮次登记、判无效或仍在冷却期）。</div>';
    }else{
      html+='<div style="margin-bottom:6px;font-weight:600;">本轮处理统计：</div>'+statLineHtml(st);
    }
    html+=ledgerLinesHtml(summ)+resumeMainIfNeededHtml();
    var btns=[
      {key:"force",label:"强制重扫全部失败单",primary:!zero?false:true,onClick:function(){closeCard();startLeak(src,true);}},
      {key:"ok",label:"知道了",onClick:closeCard}
    ];
    var isPaused=false;try{isPaused=localStorage.getItem("__arAutoState")!=="working";}catch(e){}
    if(isPaused){
      btns.splice(1,0,{key:"resume",label:"恢复主轮自动跑",onClick:function(b){resumeMainWorking().then(function(){b.textContent="已恢复主轮自动跑 ✓";});}});
    }
    if(document.getElementById("ar-leak-progress-modal")){
      showCard(zero?(src==="custom"?"自定义订单：本轮 0 待办":"开始捡漏：本轮 0 待办（已跑完）"):title,html,btns);
    }else{
      toast(zero?"捡漏已跑完：本轮 0 待办（详见冷却规则）":("捡漏跑完：新登记 "+((st.registered||0)+(st.registered_double||0))+" 单"),zero?"info":"success");
    }
  });
}

function watchLeakRun(src, runId, origStats){
  var tries=0;
  function step(){
    tries++;
    apiGet("/proxy/claim-auto/status").then(function(d){
      var run=d&&d.run;
      var mine=null;
      if(run&&run.run_id===runId){mine=run;}
      else if(d&&d.recent_runs){for(var i=0;i<d.recent_runs.length;i++){if(d.recent_runs[i]&&d.recent_runs[i].run_id===runId){mine=d.recent_runs[i];break;}}}
      var st=mine&&mine.status;
      var active=(st==="running"||st==="starting"||(!st&&tries<4));
      if(!mine&&tries<8){active=true;}
      if(active){
        setBtn(src,"捡漏运行中…",true);
        if(document.getElementById("ar-leak-progress-modal")){
          var mst=(mine&&mine.stats)||st0(src);
          showCard(src==="custom"?"自定义订单运行中":"捡漏正在运行…",
            '<div style="margin-bottom:8px;">正在逐单筛查佣金台账并判定归属，请稍候（跑完会自动汇报结果）。</div>'+statLineHtml(mst),
            [{key:"bg",label:"转到后台运行（关窗）",onClick:closeCard}]);
        }
        setTimeout(step,2500);
        return;
      }
      var lastRun=mine||{stats:st0(src)};
      if(!mine&&run&&run.run_id!==runId){
        // 已被后续 run 接替，取不到明细时仍给出当前状态面板查询结果
        finishLeakUI(src,runId,lastRun);
        return;
      }
      finishLeakUI(src,runId,lastRun);
    }).catch(function(){
      if(tries<6)setTimeout(step,3000);else{setBtn(src,"",false);window.__arLeakManualRunning=false;}
    });
  }
  function st0(s){return origStats||{};}
  setTimeout(step,2000);
}

function attemptStart(src,forceFailed,skipWarmup){
  var body={limit:0,source:src||"commission",force_failed:!!forceFailed};
  apiPost("/proxy/claim-auto/leak",body).then(function(d){
    if(d&&d.ok){
      var rid=d.run_id||(d.run&&d.run.run_id)||"";
      toast(forceFailed?"强制重扫已发起（无视冷却）":"捡漏已发起，进度见弹窗","success");
      watchLeakRun(src,rid,d.run&&d.run.stats);
      return;
    }
    var code=d&&(d.__http_status||0),err=(d&&(d.error||d.message))||"未知错误";
    setBtn(src,"",false);
    window.__arLeakManualRunning=false;
    if(code===409||String(err).indexOf("运行")>=0||String(err).indexOf("进行")>=0){
      showCard("当前有任务正在运行",
        '<div style="margin-bottom:8px;">启动捡漏被拦截（HTTP 409）：<b>'+esc(err)+'</b></div><div style="color:#475569;">业绩引擎同一时刻只跑一轮任务。如果你希望马上捡漏，可以先暂停当前这轮，系统确认停稳后立即开始捡漏。</div>',
        [
          {key:"stop_and_go",label:"暂停当前运行并立即捡漏",primary:true,onClick:function(btn){
            btn.disabled=true;btn.textContent="正在停止当前任务…";
            showCard("正在切换任务…",'<div>正在停止当前运行并等待状态落稳…</div>',[]);
            apiPost("/proxy/claim-auto/stop",{reason:"用户手动开始捡漏"}).catch(function(){});
            var w=0;
            function waitIdle(){
              apiGet("/proxy/claim-auto/status").then(function(s){
                w++;
                if(s&&s.run&&s.run.status==="running"&&w<25){setTimeout(waitIdle,1000);return;}
                startLeak(src,forceFailed,true);
              }).catch(function(){if(w<25){w++;setTimeout(waitIdle,1000);}else startLeak(src,forceFailed,true);});
            }
            setTimeout(waitIdle,1000);
          }},
          {key:"cancel",label:"取消",onClick:closeCard}
        ]);
      return;
    }
    if(code===429){
      var ms=(d&&d.retry_after_ms)||15000;
      showCard("操作太频繁，请稍候",'<div>防连点限制：'+esc(err)+'。</div><div style="margin-top:6px;color:#64748b;">约 '+Math.ceil(ms/1000)+' 秒后可再次发起（下方按钮会自动等冷却后重试一次）。</div>',
        [{key:"retry_later",label:"立即按冷却等待后重试",primary:true,onClick:function(){
          setBtn(src,"等待重试…",true);
          setTimeout(function(){startLeak(src,forceFailed,true);},Math.min(Math.max(ms,5000),30000));
        }},{key:"close",label:"关闭",onClick:closeCard}]);
      return;
    }
    showCard("捡漏启动失败",'<div style="color:#b91c1c;"><b>后端返回失败：</b>'+esc(err)+'</div><div style="margin-top:8px;color:#64748b;font-size:13px;">HTTP 状态：'+esc(code)+'（未发起任何业绩登记）</div>',
      [{key:"retry",label:"重试",primary:true,onClick:function(){startLeak(src,forceFailed,true);}},{key:"close",label:"关闭",onClick:closeCard}]);
  }).catch(function(e){
    setBtn(src,"",false);window.__arLeakManualRunning=false;
    showCard("捡漏请求网络异常",'<div style="color:#b91c1c;">无法连接本机引擎 9900：'+esc(e&&e.message)+'</div>',[{key:"close",label:"关闭",onClick:closeCard}]);
  });
}

function startLeak(src,forceFailed,skipWarmup){
  src=src||"commission";
  window.__arLeakManualRunning=true;
  setBtn(src,"捡漏准备中…",true);
  showCard(forceFailed?"强制重扫全部失败单":"开始捡漏",
    '<div style="padding:8px 0;">'+(forceFailed?'<div style="color:#b45309;margin-bottom:6px;">已选择<b>无视冷却强制重扫</b>（将重新搜索台账中全部失败单，耗时会比平常长）。</div>':'')+'正在准备捡漏执行环境…</div>',
    [{key:"bg",label:"后台运行（关闭此提示）",onClick:closeCard}]);
  if(skipWarmup){attemptStart(src,forceFailed,true);return;}
  apiPost("/proxy/claim-auto/window",{action:"open"}).catch(function(){}).then(function(){
    setTimeout(function(){attemptStart(src,forceFailed,false);},3000);
  });
}

// 保留按钮入口签名：g.AR_showClaimAutoLeak(source, forceFailed) —— 兼容自定义订单 g.AR_showClaimAutoLeak("custom")
g.AR_showClaimAutoLeak=function(source,forceFailed){
  startLeak(source||"commission",!!forceFailed,false);
};
// 测试/排查可直接调用的恢复主轮 helper（只读设置，不自动触发）
g.AR_resumeMainWorking376=resumeMainWorking;

// 后台自动兜底调度：仅当主轮总开关为 working、引擎空闲、且存在已到期的 A 类(24h)/B 类(30min) 失败单或新 pending 单时才发起；
// 两次自动兜底发起间隔至少 30 分钟（忙时 2 分钟后重试），绝不产生 0 待办空跑，跑完由原生续跑器 20s 后自动接回主轮 register。
(function initAutoSweep376(){
  if(window.__arLeakAutoSweep376Installed)return;
  window.__arLeakAutoSweep376Installed=true;
  function checkDue(){
    try{
      if((localStorage.getItem("__arAutoState")||"")!=="working")return;
      if(window.__arLeakManualRunning)return;
      var now=Date.now();
      var lastCheck=Number(localStorage.getItem("__arAutoLeakLastCheckAt")||0);
      if(now-lastCheck<45000)return; // 多窗口去重：45s 内只允许一个窗口做检查
      localStorage.setItem("__arAutoLeakLastCheckAt",String(now));
      var lastRun=Number(localStorage.getItem("__arAutoLeakLastRunAt")||0);
      if(now-lastRun<30*60*1000)return;
      ledgerSummary("commission").then(function(summ){
        if(!summ||!summ.counts)return;
        var cd=summ.cooldown||{};
        var due=cd.due_auto_count||0,pend=summ.counts.pending||0;
        if(due<=0&&pend<=0)return; // 无到期可扫单 -> 不发请求，杜绝 0 待办空跑
        apiGet("/proxy/claim-auto/status").then(function(st){
          if(!st||!st.run||st.run.status==="running")return;
          // 乐观占位，防多窗口并发同时发起
          localStorage.setItem("__arAutoLeakLastRunAt",String(Date.now()));
          apiPost("/proxy/claim-auto/leak",{limit:0,source:"commission"}).then(function(r){
            if(r&&r.ok){
              toast("自动兜底捡漏：有 "+Math.max(due,pend)+" 单冷却到期/新待办，已自动开始重扫（完成后自动回主轮）","info");
            }else{
              // 被抢锁或限流：把占位时间回拨到 28 分钟前，相当于 2 分钟后允许重试
              localStorage.setItem("__arAutoLeakLastRunAt",String(Date.now()-28*60*1000));
            }
          }).catch(function(){localStorage.setItem("__arAutoLeakLastRunAt",String(Date.now()-28*60*1000));});
        }).catch(function(){});
      });
    }catch(e){}
  }
  window.__arAutoLeakCheck376=checkDue;
  setInterval(checkDue,60000);
  setTimeout(checkDue,90000);
})();
})();
/* __AR_LEAK_376_END__ */'''


def main():
    raw = open(SRC_PLUGIN, 'rb').read()
    assert hashlib.md5(raw).hexdigest() == EXPECT_MD5, f'plugin base md5 mismatch: {hashlib.md5(raw).hexdigest()}'
    s = raw.decode('utf-8').replace('\r\n', '\n')
    assert s.count(OLD_BLOCK) == 1, f'OLD_BLOCK count={s.count(OLD_BLOCK)}'
    s_new = s.replace(OLD_BLOCK, NEW_BLOCK, 1)
    open(OUT_PLUGIN, 'wb').write(s_new.encode('utf-8'))
    subprocess.run(['node', '--check', OUT_PLUGIN], check=True)
    print('OUT_PLUGIN written & node --check OK:', OUT_PLUGIN, 'md5=', hashlib.md5(open(OUT_PLUGIN,'rb').read()).hexdigest())

    # keep asar_new source mirror & integrity manifest in sync (same as 1.1.372 did)
    open(ASAR_PLUGIN, 'wb').write(open(OUT_PLUGIN, 'rb').read())
    m = json.load(open(INTEGRITY, encoding='utf-8'))
    m['plugin.bundle.js'] = hashlib.sha256(open(OUT_PLUGIN, 'rb').read()).hexdigest()
    open(INTEGRITY, 'w', encoding='utf-8').write(json.dumps(m, indent=2) + '\n')
    print('asar_new plugin & plugin-integrity.json synced')


if __name__ == '__main__':
    main()
