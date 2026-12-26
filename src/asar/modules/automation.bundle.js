"use strict";(()=>{function e(e){if(8!==e.length)return!1;var t=parseInt(e.substr(0,4)),r=parseInt(e.substr(4,2)),n=parseInt(e.substr(6,2));return!(!(Number.isFinite(t)&&Number.isFinite(r)&&Number.isFinite(n))||t<2e3||t>2100||r<1||r>12||n<1||n>31)}function t(t){var r=function(e){const t=e=>e.replace(/[^\r\n]/g," ");return e.normalize("NFKC").replace(/(?:(?:电话|热线|手机|传真)(?:号码|号)?|\b(?:telephone|phone|tel|hotline|fax)\b\.?)[ \t:：=|]*(?:\r?\n[ \t]*)?[+\d(][\d+() \t\r\n‐‑‒–—-]{5,47}(?!\d)/gi,t).replace(/(?<![a-z0-9])(?:(?:\+86|0086)[ \t‐‑‒–—-]*)?(?:0\d{2,3}[ \t‐‑‒–—-]+(?:\r?\n[ \t]*)?\d{7,8}|\(0\d{2,3}\)[ \t‐‑‒–—-]*(?:\r?\n[ \t]*)?\d{7,8})(?![a-z0-9])/gi,t).replace(/(?<![a-z0-9])(?:400|800)[ \t‐‑‒–—-]+\d{3}[ \t‐‑‒–—-]+\d{4}(?![a-z0-9])/gi,t)}(t||"").trim();if(!r)return[];for(var n=[],o={},i=function(e){o[e]||(o[e]=!0,n.push(e))},a=r.split(/[^\dCcMm]+/).filter(function(e){return e.length>0}),c=0;c<a.length;c++){var s=a[c];if(s)if(/^\d{6,14}$/.test(s)){if("810054169"===s||8===s.length&&e(s))continue;if(11===s.length&&!/^[2-9]\d{10}$/.test(s))continue;i(s)}else/^[CcMm]\d{5,12}$/.test(s)&&i(s)}return n}var r=["receive","unreceive","history","overdue","robot"],n=["doneReceiveList","doneUnReceiveList","doneHistoryList","doneRobotlist"];function o(e){return e&&"object"==typeof e&&!Array.isArray(e)?e:null}function i(e){if(!Array.isArray(e))return[];const t=[];for(const r of e){const e=o(r);e&&t.push(e)}return t}function a(e,t){return r=>Boolean(r)&&String(r?.openid||"")===e&&(!t||!r?.wechatapp_id||String(r.wechatapp_id)===t)}function c(e,t,c){const s=o(e);if(!s||!t)return null;const u=a(t,c);for(const e of r){const t=o(s.state[e]),r=i(t?.list).find(u);if(r)return r}const d=o(o(s.state.receive)?.listMap);if(d)for(const e of Object.keys(d)){const t=o(d[e]);if(u(t))return t}const l=o(s.getters);if(l)for(const e of n){const t=i(l[e]).find(u);if(t)return t}return null}async function s(e,t,r){const n="undefined"==typeof location||"im.xiaokefu.com.cn"===location.hostname?`/customer/starFix?log_time=${Date.now()}`:`https://im.xiaokefu.com.cn/customer/starFix?log_time=${Date.now()}`;try{const o=await fetch(n,{method:"POST",headers:{"Content-Type":"application/x-www-form-urlencoded"},body:new URLSearchParams({openid:e,wechatapp_id:t,color:r||"#FF9900"}).toString()}),i=await o.json();if(!i||0!==i.res)return null;const a=Number(i.data?.is_star);return Number.isFinite(a)?a:null}catch{return null}}var u="星标";function d(e){return new Promise(t=>setTimeout(t,e))}async function l(e,t,r=200){const n=Date.now()+t;for(;;){if(e())return!0;if(Date.now()>=n)return!1;await d(r)}}function f(e){if(!e)return null;const t=e.__vue__;return t&&"object"==typeof t?t:null}function p(){const e=f(document.querySelector("#app"));if(!e)return null;const t=e.$store;if(t&&"object"==typeof t&&"function"==typeof t.dispatch)return t;const r=e.$root,n=r?.$store;return n&&"object"==typeof n?n:null}function m(){const e=document.cookie.match(/xkf_userid=(\d+)/);return e&&e[1]?e[1]:""}function h(e){const t="string"==typeof e.name?e.name:"",r="string"==typeof e.nickName?e.nickName:"";return(t||r).trim()}function _(e){const r="string"==typeof e.name?e.name:"",n="string"==typeof e.nickName?e.nickName:"",o=t(r);return o.length>0?o:t(n)}function w(e){const t=e.state.receive?.list;return Array.isArray(t)?t:[]}function g(e){const t=e.state.chat?.messages;return Array.isArray(t)?t:[]}async function y(e,t,r=8e3){const n=p();if(!n)return{ok:!1,error:"页面 store 不可用",waited_ms:0,friend_openid:""};const o=function(){const e=f(document.querySelector("#app"));if(!e)return null;const t=[e];let r=0;for(;t.length>0&&r<4e3;){const e=t.shift();if(!e)continue;if(r+=1,"function"==typeof e.openChat&&e.$store)return e;const n=e.$children;if(Array.isArray(n))for(const e of n)t.push(e)}return null}();if(!o||"function"!=typeof o.openChat)return{ok:!1,error:"未找到聊天组件（openChat）",waited_ms:0,friend_openid:""};const i=Date.now();try{const r=function(e,t,r){return c(e,t,r)||null}(n,e,t);if(r)await o.openChat(r);else{let a=null;for(let _t=0;_t<3;_t++){if(_t>0)await new Promise(function(r){setTimeout(r,500*_t)});const info=await n.dispatch("getFriendInfo",{openid:e,wechatapp_id:t||void 0});if(info&&"object"==typeof info&&info.openid){a=info;break}}if(!a||!a.openid)return{ok:!1,error:"客户已失效或无法加载",waited_ms:Date.now()-i,friend_openid:""};await o.openChat(a)}}catch(e){return{ok:!1,error:`openChat 失败: ${e instanceof Error?e.message:String(e)}`,waited_ms:Date.now()-i,friend_openid:""}}const a=await l(()=>{const t=n.state.chat?.friend;return Boolean(t)&&String(t?.openid||"")===e&&g(n).length>0},r,150),s=n.state.chat?.friend,u=String(s?.openid||""),d=Date.now()-i;if(!a)return{ok:!1,error:u===e?"会话消息为空或未加载完成":"切换后未命中目标客户",waited_ms:d,friend_openid:u};const m=await l(()=>Array.from(document.querySelectorAll("[msg-id]")).map(e=>e.getAttribute("msg-id")||"").length===g(n).length,4e3,200);return{ok:!0,error:"",waited_ms:Date.now()-i,friend_openid:u,dom_synced:m}}function b(){const e=Array.from(document.querySelectorAll(".scroll-view-content"));return e.find(e=>e.scrollHeight>e.clientHeight+20)||e[0]||null}async function v(e,t=2e4){const r=p();if(!r)return{ok:!1,staff_id:"",messages:[],history_complete:!1,min_msg_ts:null};const n=Date.now()+t;let o=null===e||!Number.isFinite(e);if(!o){for(let i=0;i<24;i+=1){const t=g(r),a=k(t);if(null!==a&&a<=e){o=!0;break}if(Date.now()>=n)break;const s=b();if(!s)break;const u=t.length;if(s.scrollTop=0,!await l(()=>g(r).length>u,2500,250)){await d(800);if(g(r).length>u)continue;let c=!1;try{const t=(document.body&&document.body.innerText)||"";c=t.indexOf("没有更多消息")>=0||t.indexOf("没有更多了")>=0}catch(_){}if(c){o=!0;break}const f=g(r).length;if(s.scrollTop=0,!await l(()=>g(r).length>f,1500,200)&&g(r).length<=f){o=!0;break}}}}const i=g(r);return{ok:!0,staff_id:m(),messages:i.map(S),history_complete:o,min_msg_ts:k(i)}}function k(e){let t=null;for(const r of e){const e=Number(r.create_time_msec)||(Number(r.create_time)?1e3*Number(r.create_time):0);e&&(null===t||e<t)&&(t=e)}return t}async function x(e,t,n){const u=await async function(e,t,n="#FF9900",u=function(){const e=document.querySelector("#app"),t=e?.__vue__;if(!t||"object"!=typeof t)return null;const r=o(t.$store)?t.$store:t.$root?.$store;return o(r)?r:null}()){if(!e||!t)return{outcome:"unknown",is_star:-1,error:"缺少 openid 或 appid"};if(0===function(e,t,r){if(!e||!t)return null;const n=o(e),i=o(o(n?.state.chat)?.friend),a=Boolean(i)&&String(i?.openid||"")===t,s=!r||!i?.wechatapp_id||String(i.wechatapp_id)===r;if(a&&s){const e=Number(i?.is_star);if(0===e||1===e)return e}const u=Number(c(e,t,r)?.is_star);return 0===u||1===u?u:null}(u,e,t))return{outcome:"absent",is_star:0,error:""};let d=await s(e,t,n);return null===d?{outcome:"unknown",is_star:-1,error:"取消星标接口请求失败"}:1===d&&(d=await s(e,t,n),null===d)?{outcome:"unknown",is_star:-1,error:"取消星标回打一枪请求失败"}:0!==d?{outcome:"unknown",is_star:d,error:`取消星标后服务端 is_star=${d}`}:(function(e,t,n){const s=o(e);if(!s||!t)return;const u=a(t,n);try{s.commit?.("SET_STARFIX",0);for(const e of r)for(const t of i(o(s.state[e])?.list))u(t)&&(t.is_star=0);const e=c(s,t,n);e&&(e.is_star=0);const a=o(o(s.state.chat)?.friend);a&&String(a.openid||"")===t&&(a.is_star=0)}catch{}}(u,e,t),{outcome:"removed",is_star:0,error:""})}(e,t,n,p());return{ok:"unknown"!==u.outcome,is_star:u.is_star,error:u.error}}function S(e){const t="string"==typeof e.content?e.content:"string"==typeof e.Content?e.Content:"";return{MsgId:String(e.MsgId||""),FromUserName:String(e.FromUserName||""),mine:!0===e.mine,MsgType:String(e.MsgType||""),create_time:Number(e.create_time)||0,create_time_msec:Number(e.create_time_msec)||(Number(e.create_time)?1e3*Number(e.create_time):0),content:t}}function N(){return Array.from(document.querySelectorAll(".list-filter-tabs .list-filter-tab")).find(e=>(e.textContent||"").trim().startsWith(u))||null}function A(e){return`${String(e.openid||"")}::${String(e.wechatapp_id||"")}`}function $(e){const t=e.last_chat_time;if(null==t||""===t)return 0;if("string"==typeof t){const e=Date.parse(t);if(!Number.isNaN(e))return e}const r="number"==typeof t?t:Number.parseInt(String(t),10);return!Number.isFinite(r)||r<=0?0:r<1e11?1e3*r:r}function C(e){return{openid:String(e.openid||""),app_id:String(e.wechatapp_id||""),nickname:h(e),device_nos:_(e),star_color:String(e.star_color||""),last_chat_time_ms:$(e),last_chat_from:void 0===e.last_chat_from||null===e.last_chat_from?"":String(e.last_chat_from)}}async function T(e){const t=document.querySelector(".receive-list-box .__panel");if(!t)return!1;const r=w(e).length;t.scrollTop=t.scrollHeight;if(!await l(()=>w(e).length>r,1500,200)){try{t.dispatchEvent(new WheelEvent("wheel",{deltaY:900,bubbles:!0,cancelable:!0}));t.dispatchEvent(new WheelEvent("wheel",{deltaY:900,bubbles:!0,cancelable:!0}))}catch(_){}t.scrollTop=t.scrollHeight}return l(()=>w(e).length>r,5e3,250)}async function q(e,t){
 // 1.1.368：收集前强制复位到聊天接待视图，避免搜索/切页残留找不到星标入口而判死整轮
 try{
  var _chatH="#/chat/receive?wechatapp_id=506998&type=2";
  if(location.hash.indexOf("/chat/receive")<0){location.hash=_chatH}
  for(var _w0=0;_w0<40;_w0++){if(location.hash.indexOf("/chat/receive")>=0&&p())break;await d(200)}
  if(!document.querySelector(".list-filter-tabs .list-filter-tab")){
   for(var _w1=0;_w1<15;_w1++){if(document.querySelector(".list-filter-tabs .list-filter-tab"))break;await d(200)}
   if(!document.querySelector(".list-filter-tabs .list-filter-tab")){
    try{location.hash="#/chat/receive?wechatapp_id=506998&type=1";await d(500);location.hash=_chatH}catch(_){}
   }
  }
  for(var _w2=0;_w2<75;_w2++){if(N()||(p()&&p().state&&p().state.receive&&p().state.receive.lable===u))break;await d(200)}
 }catch(_){}
 const r=p();if(!r)throw new Error("页面 store 不可用");
 if(await async function(e){if(e.state.receive?.lable===u)return;const t=await async function(){const e=Date.now()+12e3;for(;;){const t=N();if(t)return t;if(Date.now()>=e)return null;await d(200)}}();if(!t)throw new Error("未找到星标筛选入口（列表未渲染完或页面不在聊天视图）");if(await l(()=>!0!==e.state.receive?.receiveIsLoading,5e3),await d(400),t.click(),await l(()=>e.state.receive?.lable===u,2e3))return;const r=t.getBoundingClientRect(),n={bubbles:!0,cancelable:!0,clientX:r.x+r.width/2,clientY:r.y+r.width/2};for(const e of["pointerdown","mousedown","pointerup","mouseup","click"]){const r=e.startsWith("pointer")&&"function"==typeof PointerEvent?PointerEvent:MouseEvent;t.dispatchEvent(new r(e,n)),await d(40)}if(!await l(()=>e.state.receive?.lable===u,6e3))throw new Error("切换星标筛选失败（store.receive.lable 未变）")}(r),!await l(()=>!0!==r.state.receive?.receiveIsLoading&&w(r).length>0,8e3,250)){if(r.state.receive?.lable!==u)throw new Error("切换星标筛选失败（store.receive.lable 未变）");if(!0===r.state.receive?.receiveIsLoading)throw new Error("星标列表加载超时（页面仍在加载）");return{items:[],scanned:0,exhausted:!0}}
 // 切到星标 tab 后再次应用本月筛选并刷新（tab 切换可能重置筛选）
 try{
  const _nw=new Date(),_m0=new Date(_nw.getFullYear(),_nw.getMonth(),1);
  const _fmt=x=>x.getFullYear()+'-'+String(x.getMonth()+1).padStart(2,'0')+'-'+String(x.getDate()).padStart(2,'0');
  r.commit('SET_RECEIVE_STAR_DATE',{type:'custom',range:[_fmt(_m0),_fmt(_nw)]});
  await r.dispatch('GetReceiveList',{page:1});
  await l(()=>!0!==r.state.receive?.receiveIsLoading,8e3,250);
 }catch(_){}
 const n=new Set(t),o=new Set,i=[];let a=0,c=0,pg=0;const _nw=new Date();
 for(;c<3&&pg<20;){pg++;const all=w(r);a=Math.max(a,all.length);for(const r of all){const t=A(r);if(!t||"::"===t||o.has(t))continue;o.add(t);const aa=String(r.openid||"");if(aa&&!n.has(aa)){var cc=C(r),tm=Number(cc.last_chat_time_ms)||0;if(tm>0){var dt=new Date(tm);if(dt.getFullYear()!==_nw.getFullYear()||dt.getMonth()!==_nw.getMonth())continue}i.push(cc)}}c=await T(r)?0:c+1}
 try{window.__arStarCache=null;localStorage.removeItem('__arStarCache')}catch(_){}
 try{var _sid=[];for(var _si=0;_si<i.length;_si++){_sid.push(String((i[_si]||{}).openid||''))}window.__arStarIds={at:Date.now(),ids:_sid};try{localStorage.setItem('__arStarIds',JSON.stringify(window.__arStarIds))}catch(_se){}}catch(_se){}
 if(typeof window.__AR_SEARCH_BACKFILL__==='function'){
  try{
   var extra=await window.__AR_SEARCH_BACKFILL__(16,Array.from(n));
   if(extra&&Array.isArray(extra.items)){
    for(var k=0;k<extra.items.length;k++){var it=extra.items[k];var key=A(it);if(!o.has(key)){o.add(key);i.push(it);if(i.length>=e)break}}
   }
  }catch(err){}
 }
 return{items:i,scanned:a,exhausted:c>=3||pg>=20}}
var R=["completed","stopped","failed"];async function E(e,t,r){const n={"Content-Type":"application/json"};e.token&&(n["X-Zhima-Token"]=e.token);const o=await fetch(`${e.base}${t}`,{method:"POST",headers:n,body:JSON.stringify(r??{})}),i=await o.json().catch(()=>null);return{status:o.status,payload:i}}var D=class{constructor(e,t,r=e=>console.log(`[AR_auto] ${e}`)){this.api=e,this.execute=t,this.log=r,this.timer=null,this.stopped=!0,this.pendingAction=null,this.lastRunStatus="",this.lastError="",this.consecutiveErrors=0,this.lastProgressAt=Date.now(),this.lastSelfReloadAt=0}get running(){return!this.stopped}start(){this.stopped&&(this.stopped=!1,this.runOnce())}stop(){this.stopped=!0,null!==this.timer&&(window.clearTimeout(this.timer),this.timer=null)}schedule(e){this.stopped||(this.timer=window.setTimeout(()=>{this.timer=null,this.runOnce()},e))}async runOnce(){let e=5e3;try{e=await this.poll()}catch(t){e=this.reportError(t instanceof Error?t.message:String(t))}this.maybeSelfReload();this.schedule(e)}async poll(){window.__arPerfHeartbeat=Date.now();window.__arPerfStepBusy=!0;let e=this.takePending();try{if(!e){const{status:t,payload:r}=await E(this.api,"/proxy/claim-auto/next",{});if(200!==t||!r||!0!==r.ok)return this.reportError(this.describeFailure(r,t));if(this.lastError="",this.noteRunStatus(r),e=r.action,!e)return this.consecutiveErrors=0,this.idleDelay(r)}const t=await this.execute(e),{status:r,payload:n}=await E(this.api,"/proxy/claim-auto/step",{seq:e.seq,ok:t.ok,result:t.result,error:t.error});return 200===r&&n&&!0===n.ok?(this.consecutiveErrors=0,this.lastProgressAt=Date.now(),this.lastError="",this.noteRunStatus(n),this.pendingAction=n.action,this.pendingAction?0:this.idleDelay(n)):this.reportError(this.describeFailure(n,r))}finally{window.__arPerfStepBusy=!1}}takePending(){const e=this.pendingAction;return this.pendingAction=null,e}idleDelay(e){var self=this,st=e&&e.run&&e.run.status,md=e&&e.run&&e.run.mode||"";var pollDelay="number"==typeof e.retry_after_ms&&e.retry_after_ms>0?e.retry_after_ms:function(t){const n=null==t?"":String(t);return""!==n&&!R.includes(t)}(st)?500:5e3;try{var ls=localStorage.getItem("__arAutoState")||"";if(st==="stopped"&&ls!=="working"){try{localStorage.setItem("__arAutoState","paused")}catch(_){}ls="paused"}if(ls==="paused"){if(window.__arAutoContinueTimer){clearTimeout(window.__arAutoContinueTimer);window.__arAutoContinueTimer=null}return pollDelay}if(st==="completed"||st==="failed"||st==="stopped"){var delay=20000;if(st==="failed"){var fs=(window.__arAutoFailStreak||0)+1;window.__arAutoFailStreak=fs;delay=fs<=1?60000:(fs===2?120000:300000)}else if(md==="register"){var col=(e.run.stats&&e.run.stats.collected)||0;if(col<=0){var es=(window.__arEmptyStreak||0)+1;window.__arEmptyStreak=es;delay=es<=1?45000:(es===2?90000:180000)}else{window.__arEmptyStreak=0;window.__arAutoFailStreak=0;delay=20000}}else{window.__arEmptyStreak=0;window.__arAutoFailStreak=0;delay=20000}if(window.__arAutoContinueTimer)clearTimeout(window.__arAutoContinueTimer);window.__arAutoContinueTimer=setTimeout(function(){window.__arAutoContinueTimer=null;try{if(self.stopped)return;if((localStorage.getItem("__arAutoState")||"")==="paused")return;if(window.__arLastAutoStart&&Date.now()-window.__arLastAutoStart<20000)return;fetch("http://localhost:9900/proxy/claim-auto/status",{headers:{"X-Zhima-Token":String(window.AR_localToken||"")}}).then(function(r){return r.json()}).then(function(d){try{if((localStorage.getItem("__arAutoState")||"")==="paused")return;if(d&&d.run&&d.run.status==="running")return;window.__arLastAutoStart=Date.now();fetch("http://localhost:9900/proxy/claim-auto/start",{method:"POST",headers:{"Content-Type":"application/json","X-Zhima-Token":String(window.AR_localToken||"")},body:JSON.stringify({limit:0,mode:"register"})}).catch(function(){})}catch(_){}}).catch(function(){})}catch(_){}},delay);return Math.min(pollDelay,20000)}}catch(_){}return pollDelay}noteRunStatus(e){const t=e.run?`${e.run.run_id}:${e.run.status}`:"idle";if(e.run){try{var ls=localStorage.getItem("__arAutoState")||"";if(ls==="paused"){window.__arAutoContinueOff=true;if(window.__arAutoContinueTimer){clearTimeout(window.__arAutoContinueTimer);window.__arAutoContinueTimer=null}}else{var stn=e.run.status,md=e.run.mode||"";if(stn==="running"||stn==="completed"){window.__arAutoContinueOff=false;if(md==="register")window.__arAutoFailStreak=0}if(!ls){localStorage.setItem("__arAutoState","working")}}}catch(_){}}t!==this.lastRunStatus&&(this.lastRunStatus=t,this.log(`运行状态 ${t}`))}describeFailure(e,t){return e&&"string"==typeof e.error&&e.error?e.error:`本机服务无响应（HTTP ${t}）`}reportError(e){return this.consecutiveErrors+=1,e!==this.lastError&&(this.lastError=e,this.log(`取件失败: ${e}`)),15e3}maybeSelfReload(){const t=Date.now();if(this.consecutiveErrors<8||t-this.lastSelfReloadAt<9e4)return;this.lastSelfReloadAt=t;this.log(`连续 ${this.consecutiveErrors} 次取件失败，主动重载自动化弹窗释放渲染堆`);this.consecutiveErrors=0;try{localStorage.removeItem("__arStarCache")}catch(_){}try{location.reload()}catch(_){}}},F="xzmkf.andwifi.com",B=e=>JSON.stringify(e);function M(){return"(() => {\n  const text = (document.body && document.body.innerText) || '';\n  const matched = text.match(/设备号[：:][\\s]*([0-9A-Za-z_-]{4,40})/);\n  const deviceNo = matched ? matched[1] : '';\n  return {\n    url: location.href,\n    device_no: deviceNo,\n    logged_in: !!deviceNo,\n    login_page: !deviceNo && !!document.querySelector('#iccidMark'),\n    order_cards: document.querySelectorAll('.rechargeBox ul > li').length,\n    has_order_tab: !!document.querySelector('.menuBar .content[data-index=\"2\"]'),\n  };\n})()"}function O(e){return`(() => {\n  const label = ${B(e)};\n  const nodes = Array.from(document.querySelectorAll('button, a, input, div, span, li'));\n  const hit = nodes.find((el) => {\n    const own = (el.tagName === 'INPUT' ? String(el.value || '') : (el.textContent || '')).trim();\n    if (own !== label) return false;\n    return !Array.from(el.children).some((child) => {\n      const inner = (child.tagName === 'INPUT' ? String(child.value || '') : (child.textContent || '')).trim();\n      return inner === label;\n    });\n  });\n  if (!hit) return null;\n  hit.scrollIntoView({ block: 'center', inline: 'nearest' });\n  const rect = hit.getBoundingClientRect();\n  if (rect.width <= 0 || rect.height <= 0) return null;\n  return { x: rect.x + rect.width / 2, y: rect.y + rect.height / 2 };\n})()`}function I(e){return`(() => {\n  const orderNo = ${B(e)};\n  const cards = Array.from(document.querySelectorAll('.rechargeBox ul > li'));\n  const card = cards.find((item) => ((item.textContent || '').indexOf(orderNo) >= 0));\n  if (!card) return { found: false, count: cards.length, expanded: false };\n  const list = card.querySelector('.recordList');\n  const expanded = !!list && list.offsetHeight > 0 && getComputedStyle(list).display !== 'none';\n  const toggle = card.querySelector('.recordListText') || card.firstElementChild || card;\n  toggle.scrollIntoView({ block: 'center', inline: 'nearest' });\n  const rect = toggle.getBoundingClientRect();\n  if (rect.width <= 0 || rect.height <= 0) return { found: false, count: cards.length, expanded };\n  return { found: true, count: cards.length, expanded,\n           in_record: !!list && ((list.textContent || '').indexOf(orderNo) >= 0),\n           x: rect.x + rect.width / 2, y: rect.y + Math.min(rect.height / 2, 14) };\n})()`}function P(e){return`(() => {\n  const orderNo = ${B(e)};\n  const card = Array.from(document.querySelectorAll('.rechargeBox ul > li'))\n    .find((item) => ((item.textContent || '').indexOf(orderNo) >= 0));\n  if (!card) return { found: false, expanded: false };\n  const list = card.querySelector('.recordList');\n  const expanded = !!list && list.offsetHeight > 0 && getComputedStyle(list).display !== 'none';\n  return { found: true, expanded, in_record: !!list && ((list.textContent || '').indexOf(orderNo) >= 0) };\n})()`}function j(e){return`(() => {\n  const orderNo = ${B(e)};\n  const card = Array.from(document.querySelectorAll('.rechargeBox ul > li'))\n    .find((item) => ((item.textContent || '').indexOf(orderNo) >= 0));\n  if (!card) return { found: false, expanded: false, in_view: false };\n  const list = card.querySelector('.recordList');\n  if (!list) return { found: false, expanded: false, in_view: false };\n  const view = window.innerHeight;\n  const height = list.offsetHeight;\n  const expanded = height > 0 && getComputedStyle(list).display !== 'none';\n  if (!expanded) return { found: true, expanded: false, in_view: false };\n  const fits = height <= view;\n  list.scrollIntoView({ block: fits ? 'center' : 'start', inline: 'nearest' });\n  const rect = list.getBoundingClientRect();\n  const in_record = ((list.textContent || '').indexOf(orderNo) >= 0);\n  const top_in_view = rect.top >= 0 && rect.top < view;\n  const bottom_in_view = rect.bottom <= view + 0.5;\n  return { found: true, expanded: true, in_record, fits,\n           in_view: top_in_view && (!fits || bottom_in_view),\n           top: Math.round(rect.top), bottom: Math.round(rect.bottom), height, view };\n})()`}var L="perf";async function H(e,t){const r={method:t.method};void 0!==t.body&&(r.headers={"Content-Type":"application/json"},r.body=JSON.stringify(t.body));const n=await fetch(`http://localhost:9900${e}`,r),o=await n.json().catch(()=>null);if(!o||!0!==o.ok)throw new Error("string"==typeof o?.error&&o.error?o.error:`壳能力调用失败（HTTP ${n.status}）`);return o}function U(e,t,r){return H("/proxy/exec",{method:"POST",body:{target:L,frame:t,code:e,timeoutMs:r}}).then(e=>void 0===e.result?null:e.result)}function z(e,t){return H("/proxy/input",{method:"POST",body:{target:L,action:"click",x:e,y:t}})}function V(e){return H("/proxy/input",{method:"POST",body:{target:L,action:"text",text:e}})}function J(e){return H("/proxy/input",{method:"POST",body:{target:L,action:"key",key:e}})}async function X(){const e=await H(`/proxy/screenshot?target=${L}`,{method:"GET"});if("string"!=typeof e.data||!e.data)throw new Error("截图返回为空");const t=e.panel,r=t&&"object"==typeof t?{ink:Number(t.ink)||0,blank:!0===t.blank,...!0===t.retried?{retried:!0}:{}}:null;return{dataUrl:e.data,panel:r}}function Z(e){return e&&"object"==typeof e&&!Array.isArray(e)?e:null}function W(e,t){const r=e?e[t]:void 0;return"string"==typeof r?r:""}async function G(){const e=Z(await U(`(() => {\n  const frame = document.querySelector('iframe[src*=${B(F)}]');\n  if (!frame) return null;\n  const rect = frame.getBoundingClientRect();\n  return { x: rect.x, y: rect.y, borderLeft: frame.clientLeft, borderTop: frame.clientTop,\n           width: rect.width, height: rect.height };\n})()`).catch(()=>null));if(!e)return null;const t=Number(e.x),r=Number(e.y),n=Number(e.width),o=Number(e.height);return![t,r,n,o].every(e=>Number.isFinite(e))||n<=0||o<=0?null:{x:t,y:r,width:n,height:o,borderLeft:Number(e.borderLeft)||0,borderTop:Number(e.borderTop)||0}}async function K(e=8e3){const t=Date.now()+e;for(;;){const e=await G();if(e)return e;if(Date.now()>=t)return null;await d(200)}}async function Y(e=8e3){const t=Date.now()+e;for(;;){const e=Z(await U(M(),F).catch(()=>null));if(e)return{url:W(e,"url"),device_no:W(e,"device_no"),logged_in:!0===e.logged_in,login_page:!0===e.login_page,order_cards:Number(e.order_cards)||0,has_order_tab:!0===e.has_order_tab};if(Date.now()>=t)return null;await d(250)}}async function Q(e,t){const r=Date.now()+t;for(;;){const t=await Y(Math.min(2e3,Math.max(300,r-Date.now())));if(t&&e(t))return!0;if(Date.now()>=r)return!1;await d(250)}}async function ee(e,t){const r=function(e){const t=Z(e);if(!t)return null;const r=t.x,n=t.y;return"number"==typeof r&&"number"==typeof n&&Number.isFinite(r)&&Number.isFinite(n)?{x:r,y:n}:null}(await U(t,F).catch(()=>null));if(!r)return!1;try{const _js="(()=>{const el=document.elementFromPoint("+r.x+","+r.y+");if(!el)return false;try{el.focus&&el.focus()}catch(e){}try{el.click()}catch(e){}return true})()";const _ok=await U(_js,F).catch(()=>null);if(_ok===true){await d(120);return!0}}catch(err){}const n=function(e,t){return{x:e.x+e.borderLeft+t.x,y:e.y+e.borderTop+t.y}}(e,r);return await z(n.x,n.y),await d(120),!0}function te(e){const t=Z(e);return{found:!0===t?.found,expanded:!0===t?.expanded,in_view:!0===t?.in_view,fits:!0===t?.fits,in_record:!0===t?.in_record,top:Number(t?.top)||0,bottom:Number(t?.bottom)||0,height:Number(t?.height)||0,view:Number(t?.view)||0}}async function re(e,t){const r=await K();if(!r)return{ok:!1,stage:"frame",error:"面板未加载（iframe 未出现）",panel_device:"",card_expanded:!1,card_in_view:!1};let n=await Y();if(!n)return{ok:!1,stage:"frame",error:"面板内容读不到（导航中或页面异常）",panel_device:"",card_expanded:!1,card_in_view:!1};if(t&&n.device_no!==t){const e=await async function(e){if(!e)return{ok:!1,error:"缺少目标设备号",device_no:""};let t=await K();if(!t)return{ok:!1,error:"面板未加载（iframe 未出现）",device_no:""};const r=await Y();if(!r)return{ok:!1,error:"面板内容读不到（导航中或页面异常）",device_no:""};if(r.device_no===e)return{ok:!0,error:"",device_no:r.device_no};if(!r.login_page){if(!await ee(t,O("退出")))return{ok:!1,error:"未找到面板「退出」按钮",device_no:r.device_no};if(!await Q(e=>e.login_page,12e3))return{ok:!1,error:"点「退出」后未回到登录页",device_no:r.device_no}}if(t=await K()||t,!await ee(t,"(() => {\n  const input = document.querySelector('#iccidMark');\n  if (!input) return null;\n  input.scrollIntoView({ block: 'center', inline: 'nearest' });\n  const rect = input.getBoundingClientRect();\n  if (rect.width <= 0 || rect.height <= 0) return null;\n  return { x: rect.x + rect.width / 2, y: rect.y + rect.height / 2 };\n})()"))return{ok:!1,error:"登录页找不到设备号输入框",device_no:r.device_no};if(await V(e),await d(120),!await ee(t,O("登录")))return{ok:!1,error:"未找到登录页「登录」按钮",device_no:r.device_no};if(!await Q(t=>t.device_no===e,12e3)){const e=await Y(500);return{ok:!1,error:`登录后面板设备号仍是 ${e?.device_no||"（空）"}`,device_no:e?.device_no||""}}return{ok:!0,error:"",device_no:e}}(t);if(!e.ok)return{ok:!1,stage:"login",error:e.error,panel_device:e.device_no,card_expanded:!1,card_in_view:!1};n=await Y()||n}if(0===n.order_cards){if(!await ee(r,"(() => {\n  const tab = document.querySelector('.menuBar .content[data-index=\"2\"]');\n  if (!tab) return null;\n  tab.scrollIntoView({ block: 'center', inline: 'nearest' });\n  const rect = tab.getBoundingClientRect();\n  if (rect.width <= 0 || rect.height <= 0) return null;\n  return { x: rect.x + rect.width / 2, y: rect.y + rect.height / 2 };\n})()"))return{ok:!1,stage:"tab",error:"未找到「充值订单」tab",panel_device:n.device_no,card_expanded:!1,card_in_view:!1};if(!await Q(e=>e.order_cards>0,6e3))return{ok:!1,stage:"tab",error:"切到「充值订单」后仍没有订单卡（该卡无订单或面板加载超时）",panel_device:n.device_no,card_expanded:!1,card_in_view:!1}}const o=Z(await U(I(e),F).catch(()=>null));if(!o||!0!==o.found)return{ok:!1,stage:"card",error:`面板里找不到订单 ${e}（该设备名下 ${Number(o?.count)||0} 张卡）`,panel_device:n.device_no,card_expanded:!1,card_in_view:!1};let i=!0===o.expanded;if(!i&&!await ee(r,I(e)))return{ok:!1,stage:"card",error:`订单卡 ${e} 定位不到可点区域`,panel_device:n.device_no,card_expanded:!1,card_in_view:!1};if(i||(i=await async function(e){const t=Date.now()+5e3;for(;;){const r=Z(await U(P(e),F).catch(()=>null));if(r&&!0===r.found&&!0===r.expanded)return!0;if(Date.now()>=t)return!1;await d(200)}}(e)),!i)return{ok:!1,stage:"card",error:`订单卡 ${e} 未能展开（真实输入无效或面板结构变化）`,panel_device:n.device_no,card_expanded:!1,card_in_view:!1};const a=await async function(e){const t=Date.now()+2e3;let r=te(null);for(;;){if(r=te(await U(j(e),F).catch(()=>null)),r.found&&r.expanded&&r.in_view&&r.in_record)return r;if(Date.now()>=t)return r;await d(200)}}(e);return a.in_record?a.in_view?{ok:!0,stage:"card",error:"",panel_device:n.device_no,card_expanded:!0,card_in_view:!0}:{ok:!1,stage:"card",error:`订单卡 ${e} 的明细没能整个摆进可视区（明细 ${a.height}px / 可视 ${a.view}px，位置 ${a.top}~${a.bottom}）`,panel_device:n.device_no,card_expanded:!0,card_in_view:!1}:{ok:!1,stage:"card",error:`订单卡 ${e} 的明细里看不到这个单号（可能匹配到了别的卡）`,panel_device:n.device_no,card_expanded:!0,card_in_view:!1}}function ne(e){return Array.from(document.querySelectorAll("[msg-id]")).find(t=>(t.getAttribute("msg-id")||"")===e)||null}async function oe(e,t,r){const n=await async function(e){let t=0,stale=0,prevSig="";const all=()=>Array.from(document.querySelectorAll("[msg-id]"));const sig=()=>{const a=all();return a.length?(a[0].getAttribute("msg-id")||"")+"|"+(a[a.length-1].getAttribute("msg-id")||"")+"|"+a.length:""};let r=ne(e);for(;!r&&t<10;){const n=b();if(!n)break;const sg=sig();if(sg&&sg===prevSig){stale+=1;if(stale>=2)break}else stale=0;prevSig=sg;n.scrollTop=0;t+=1;await l(()=>{if(ne(e))return!0;const g=sig();return g&&g!==sg},2200,120);r=ne(e);}if(!r)return{found:!1,visible:!1,rounds:t};const n=b();if(!n)return{found:!0,visible:!1,rounds:t};for(let e=0;e<3;e+=1){const e=r.getBoundingClientRect(),t=n.getBoundingClientRect(),o=e.top-t.top-.4*n.clientHeight;if(Math.abs(o)<2)break;n.scrollTop+=o,await d(60)}return{found:!0,visible:await l(()=>{const e=r.getBoundingClientRect(),t=n.getBoundingClientRect();return e.bottom>t.top&&e.top<t.bottom},2e3,100),rounds:t}}(r);if(!n.found)return{ok:!1,stage:"anchor",error:`聊天区里找不到锚点消息 ${r}（会话可能已变）`,panel_device:"",anchor_found:!1,anchor_visible:!1,card_expanded:!1};if(!n.visible)return{ok:!1,stage:"anchor",error:`锚点消息 ${r} 没能滚进聊天区视口`,panel_device:"",anchor_found:!0,anchor_visible:!1,card_expanded:!1};try{var _ae=Array.from(document.querySelectorAll("[msg-id]")).find(function(x){return (x.getAttribute("msg-id")||"")===String(r)});window.__arAnchorText=_ae?String(_ae.innerText||"").replace(/\s+/g," ").trim().slice(0,120):"";window.__arAnchorId=String(r||"");}catch(_e){}const _isCustom=String(e||'').startsWith('zb');const o=_isCustom?{ok:!0,card_expanded:!1,panel_device:'',stage:'',error:''}:await re(e,t);return{ok:o.ok,stage:o.stage,error:o.error,panel_device:o.panel_device,anchor_found:!0,anchor_visible:!0,card_expanded:o.card_expanded}}var ie=`iframe[src*="${F}"]`;async function __AR_BLANK_GATE__(dataUrl,e){var g=window;var st=g.__arBlankGateLog||(g.__arBlankGateLog={checked:0,pass:0,fail:0,records:[]});var ratio=0,pass=true,stage='ok';try{var img=await new Promise(function(res,rej){var im=new Image();im.onload=function(){res(im)};im.onerror=function(){rej(new Error('decode'))};im.src=dataUrl});var w=img.naturalWidth,h=img.naturalHeight;var cv=document.createElement('canvas');var sw=160,sh=80;cv.width=sw;cv.height=sh;var ctx=cv.getContext('2d',{willReadFrequently:true});var x0=Math.floor(w*0.14),y0=Math.floor(h*0.08),cw=Math.floor(w*0.41),ch=Math.floor(h*0.84);ctx.drawImage(img,x0,y0,cw,ch,0,0,sw,sh);var d=ctx.getImageData(0,0,sw,sh).data;var nw=0,tot=sw*sh;for(var i=0;i<d.length;i+=4){if(d[i]>244&&d[i+1]>244&&d[i+2]>244)nw++}ratio=nw/tot;pass=ratio<=0.92;stage=pass?'ok':'chat_blank';}catch(ex){pass=true;stage='decode_error'}st.checked++;pass?st.pass++:st.fail++;st.records.push({at:new Date().toISOString(),order_no:String(e||''),stage:stage,near_white:Number(ratio.toFixed(3))});if(st.records.length>300)st.records.shift();var enforce=!0!==g.__arBlankGateObserve;if(enforce&&!pass)return{ok:!1,stage:stage,ratio:ratio,error:'聊天区近乎全白（'+(ratio*100).toFixed(0)+'%），疑似空页面 → 不提交'};return{ok:pass,stage:stage,ratio:ratio,enforced:enforce}}
async function __AR_ANCHOR_GATE__(){var g=window;var st=g.__arAnchorGateLog||(g.__arAnchorGateLog={checked:0,pass:0,fail:0,records:[]});var txt=String(g.__arAnchorText||""),aid=String(g.__arAnchorId||""),pass=true,stage="ok",detail={};try{var box=document.querySelector(".scroll-view-content");var el=aid?Array.from(document.querySelectorAll("[msg-id]")).find(function(x){return (x.getAttribute("msg-id")||"")===aid}):null;var br=el?el.getBoundingClientRect():null,bb=box?box.getBoundingClientRect():null;var inView=!!(br&&bb&&br.bottom>bb.top&&br.top<bb.bottom);var nowText=el?String(el.innerText||"").replace(/\s+/g," ").trim().slice(0,120):"";var hasText=txt.length>=4;var textMatch=hasText&&nowText.slice(0,20)===txt.slice(0,20);detail={aid:aid,hasText:hasText,inView:inView,textMatch:textMatch,stored:txt.slice(0,40),current:nowText.slice(0,40)};if(!hasText){pass=true;stage="no_anchor_skip"}else{pass=inView&&textMatch;stage=!inView?"anchor_scrolled_away":!textMatch?"anchor_text_changed":"ok"}}catch(ex){pass=true;stage="decode_error"}st.checked++;pass?st.pass++:st.fail++;st.records.push({at:new Date().toISOString(),stage:stage,detail:detail});if(st.records.length>300)st.records.shift();var enforce=!!g.__arAnchorGateEnforce;if(enforce&&!pass)return{ok:!1,stage:stage,error:"截图前锚点复核失败："+stage+" → 不截图",detail:detail};return{ok:pass,stage:stage,enforced:enforce,detail:detail}}
async function __AR_SHOT_GATE__(e,t){var g=window;var st=g.__arShotGateLog||(g.__arShotGateLog={checked:0,pass:0,fail:0,records:[]});var code="(() => {\n  const orderNo = "+JSON.stringify(String(e||""))+";\n  const cards = Array.from(document.querySelectorAll('.rechargeBox ul > li'));\n  const card = cards.find(i => (i.textContent||'').indexOf(orderNo)>=0);\n  const tab = Array.from(document.querySelectorAll('*')).find(x => (x.textContent||'').trim() === '充值订单' && x.getBoundingClientRect().width>0);\n  if(!card) return {ok:false,stage:'card_missing',cards:cards.length,tab_visible:!!tab};\n  const list = card.querySelector('.recordList');\n  const expanded = !!list && list.offsetHeight>0 && getComputedStyle(list).display!=='none';\n  const inRecord = !!list && (list.textContent||'').indexOf(orderNo)>=0;\n  const view = window.innerHeight;\n  const rect = list?list.getBoundingClientRect():null;\n  const inView = !!rect && rect.top>=0 && rect.top<view && rect.bottom<=view+0.5;\n  const ok = !!tab && expanded && inRecord && inView;\n  const stage = !tab?'tab_missing':!expanded?'not_expanded':!inRecord?'no_order_no':!inView?'out_of_view':'ok';\n  return {ok:ok,stage:stage,cards:cards.length,tab_visible:!!tab,expanded:expanded,in_record:inRecord,in_view:inView,top:rect?Math.round(rect.top):0,bottom:rect?Math.round(rect.bottom):0};\n})()";var v=null;try{v=Z(await U(code,F).catch(function(){return null}))}catch(_){}var pass=!!(v&&v.ok);st.checked++;pass?st.pass++:st.fail++;st.records.push({at:new Date().toISOString(),order_no:String(e||""),device:String(t||""),stage:v?v.stage:'exec_error',detail:v||null});if(st.records.length>300)st.records.shift();var enforce=!0!==g.__arShotGateObserve;if(enforce&&!pass)return{ok:!1,stage:v?v.stage:'exec_error',error:'截图前复核失败：'+(v?v.stage:'exec_error')+' → 不截图',detail:v};return{ok:pass,stage:v?v.stage:'exec_error',enforced:enforce,detail:v}}
async function ae(e,t,r,n=""){try{await __AR_SHOT_GATE__(e,n)}catch(_g){}try{await __AR_ANCHOR_GATE__()}catch(_ag){}let o=null;try{o=await X()}catch(e){return{ok:!1,bytes:0,name:"",path:"",error:`截图失败: ${e instanceof Error?e.message:String(e)}`}}if(o.panel&&o.panel.blank&&(o=await async function(e,t){return t&&function(){const e=document.querySelector(ie),t=e&&e.getAttribute("src")||"";return!(!e||!t||(e.setAttribute("src",t),0))}()&&await K()&&await Y()&&(await re(e,t)).ok?await X().catch(()=>null):null}(e,n)||o),o.panel&&o.panel.blank)return{ok:!1,bytes:0,name:"",path:"",error:"面板区没画出来（白屏；重载面板重摆位后仍空白）→ 转人工补图"};const i=o.dataUrl;try{var _bg=await __AR_BLANK_GATE__(i,e);if(!_bg.ok)return{ok:!1,bytes:0,name:'',path:'',error:_bg.error}}catch(_be){}try{const n={"Content-Type":"application/json"};r.token&&(n["X-Zhima-Token"]=r.token);const o=await fetch(`${r.base}/proxy/claim-auto/evidence`,{method:"POST",headers:n,body:JSON.stringify({order_no:e,run_id:t,data_url:i})}),a=await o.json().catch(()=>null);return a&&!0===a.ok?{ok:!0,bytes:Number(a.bytes)||0,name:String(a.name||""),path:String(a.path||""),error:""}:{ok:!1,bytes:0,name:"",path:"",error:"string"==typeof a?.error&&a.error?a.error:`证据图入库失败（HTTP ${o.status}）`}}catch(e){return{ok:!1,bytes:0,name:"",path:"",error:`证据图上交失败: ${e instanceof Error?e.message:String(e)}`}}}var ce=8e3,se={viewReady:!1,rowsSignature:null};function ue(e){const t=e.getBoundingClientRect();return{x:Math.round(t.left+t.width/2),y:Math.round(t.top+t.height/2)}}function de(e){return(e?.textContent||"").trim()}function le(e){return Array.from(document.querySelectorAll("div.name")).find(t=>de(t)===e)||null}function fe(){return document.querySelector(".search-input .dropdown-btn")}function pe(e){const t=Array.from(document.querySelectorAll(".el-dropdown-menu")).filter(e=>{const t=e.getBoundingClientRect();return t.width>0&&t.height>0});for(const r of t){const t=Array.from(r.querySelectorAll(".el-dropdown-menu__item")).find(t=>de(t)===e);if(t)return t}return null}function me(){return document.querySelector("input.search-input")}function he(){return Array.from(document.querySelectorAll("div.customer-name"))}function _e(e){return e.join("")}function __arStore(){const a=document.querySelector("#app"),v=a&&a.__vue__;return v&&v.$store||null}function __arRowMeta(idx,name){const st=__arStore(),want=String(name||"").replace(/\s+/g,"");if(!st)return{};const lists=[st.state.history&&st.state.history.list,st.state.receive&&st.state.receive.list].filter(l=>Array.isArray(l)),domCount=he().length;for(const l of lists){const it=l.length===domCount?l[idx]:null;if(it&&(!want||String(it.name||"").replace(/\s+/g,"")===want))return{openid:String(it.openid||""),wechatapp_id:String(it.wechatapp_id||"")}}for(const l of lists){const it=want?l.find(x=>String(x.name||"").replace(/\s+/g,"")===want):null;if(it)return{openid:String(it.openid||""),wechatapp_id:String(it.wechatapp_id||"")}}return{}}function __findChatContent(){
  var app=document.querySelector('#app'),root=app&&app.__vue__;
  if(!root)return null;
  var q=[root],n=0;
  while(q.length&&n<5000){
    var c=q.shift();n++;
    if(!c)continue;
    if(typeof c.handleSearch==='function'&&typeof c.getHistoryList==='function'&&typeof c.openChat==='function'&&'isLoad' in (c.$data||{})&&(!c.$el||c.$el.getBoundingClientRect().width>0))return c;
    if(Array.isArray(c.$children))q.push.apply(q,c.$children);
  }
  return null;
}
async function __ensureChatContent(){
  var sleepMs=function(ms){return new Promise(function(r){setTimeout(r,ms)})};
  var cc=__findChatContent();
  if(cc)return cc;
  try{
    var yd=null,names=document.querySelectorAll('div.name');
    for(var i=0;i<names.length;i++){if(String(names[i].textContent||'').trim()==='已接待'){yd=names[i];break}}
    if(yd){yd.click()}else{location.hash='#/chat/history?wechatapp_id=506998'}
  }catch(_){}
  for(var k=0;k<30&&!cc;k++){
    await sleepMs(200);
    cc=__findChatContent();
  }
  return cc;
}
async function we(e){
  var kw=String(e||'').trim();
  if(!kw)return{ok:!1,error:"缺少搜索关键词",rows:[],mode:""};
  var sleepMs=function(ms){return new Promise(function(r){setTimeout(r,ms)})};
  var waitFor=function(fn,to,step){
    return new Promise(function(res){
      var end=Date.now()+to;
      function chk(){
        var ok=!1;
        try{ok=!!fn()}catch(_){ok=!1}
        if(ok)return res(!0);
        if(Date.now()>=end)return res(!1);
        setTimeout(chk,step||50);
      }
      chk();
    });
  };
  var cc=await __ensureChatContent();
  if(!cc)return __weLegacy(e);
  var st=__arStore();
  if(!st)return __weLegacy(e);
  var histCount=0,capturedList=null,unsub=null,histLens=[];
  var oldInfoDesc=null,oldInfoVal=cc.info,locked=false;
  try{
    if(typeof st.subscribe==='function'){
      unsub=st.subscribe(function(m){
        if(!m||String(m.type)!=='SET_HISTORYLIST')return;
        histCount+=1;
        histLens.push(Array.isArray(m.payload)?m.payload.length:-1);
        if(histCount===2&&capturedList===null){
          var pl=m.payload;
          capturedList=Array.isArray(pl)?pl.slice():((pl&&Array.isArray(pl.list))?pl.list.slice():[]);
        }
      });
    }
    // 锁定 cc.info 防止 handleSearch/closeChat 触发的联动 watcher 把它改空后发出无过滤历史查询覆盖结果
    oldInfoDesc=Object.getOwnPropertyDescriptor(cc,'info');
    Object.defineProperty(cc,'info',{configurable:true,enumerable:true,get:function(){return kw},set:function(){}});
    locked=true;
    cc.isLoad=!1;
    cc.searchType=1;
    cc.handleSearch();
    var ok=await waitFor(function(){return cc.isLoad===!1&&(capturedList!==null||typeof st.subscribe!=='function')},6e3,50);
    if(unsub){try{unsub()}catch(_){}unsub=null}
    if(!ok){
      try{cc.isLoad=!1}catch(_){}
      return{ok:!1,error:"搜索超时（6s 请求未完成）",rows:[],mode:"搜访客"};
    }
    await sleepMs(80);
    var list=capturedList!==null?capturedList:((st.state.history&&st.state.history.list)||[]);
    window.__arSearchSnapshot=list.slice();
    window.__arSearchUsed={};
    var rows=list.map(function(it,i){return{index:i,name:String(it.name||it.nickname||''),openid:String(it.openid||''),wechatapp_id:String(it.wechatapp_id||'')}});
    try{window.__arWeTrace=(window.__arWeTrace||[]).concat([{kw:kw,histLens:histLens.slice(),capLen:capturedList?capturedList.length:null,useLen:list.length}]).slice(-20)}catch(_){}
    return{ok:!0,error:"",rows:rows,mode:"搜访客"};
  }catch(err){
    return __weLegacy(e);
  }finally{
    if(unsub){try{unsub()}catch(_){}unsub=null}
    if(locked){
      try{
        if(oldInfoDesc)Object.defineProperty(cc,'info',oldInfoDesc);else delete cc.info;
        cc.info=oldInfoVal||kw;
      }catch(_){}
    }
  }
}
async function ge(e,t=""){
  var sleepMs=function(ms){return new Promise(function(r){setTimeout(r,ms)})};
  var waitFor=function(fn,to,step){
    return new Promise(function(res){
      var end=Date.now()+to;
      function chk(){
        var ok=!1;
        try{ok=!!fn()}catch(_){ok=!1}
        if(ok)return res(!0);
        if(Date.now()>=end)return res(!1);
        setTimeout(chk,step||50);
      }
      chk();
    });
  };
  var snap=window.__arSearchSnapshot||[];
  var cc=__findChatContent();
  if(!Array.isArray(snap)||!snap.length||!cc)return __geLegacy(e,t);
  var st=__arStore();
  if(!st)return __geLegacy(e,t);
  var r=Math.trunc(Number(e));
  var used=window.__arSearchUsed||(window.__arSearchUsed={});
  var name=String(t||'');
  var pickIdx=-1,i;
  for(i=0;i<snap.length;i++){
    if(used[i])continue;
    var nm=String(snap[i].name||snap[i].nickname||'');
    if(name&&nm===name){pickIdx=i;break}
  }
  if(pickIdx<0&&r>=0&&r<snap.length&&!used[r])pickIdx=r;
  if(pickIdx<0){for(i=0;i<snap.length;i++){if(!used[i]){pickIdx=i;break}}}
  if(pickIdx<0)pickIdx=(r>=0&&r<snap.length)?r:0;
  var item=snap[pickIdx];
  if(!item)return __geLegacy(e,t);
  used[pickIdx]=1;
  var exp=String(item.openid||'');
  var prev=String(st.state.chat&&st.state.chat.friend&&st.state.chat.friend.openid||'');
  try{
    cc.openChat(item);
  }catch(err){
    return __geLegacy(e,t);
  }
  var pack=function(ok){
    var c=st.state.chat||{},s=c.friend||{},u=String(s.openid||''),nm=String(s.name||''),fa=String(s.wechatapp_id||''),p=Array.isArray(c.messages)?c.messages.length:0;
    return{ok:ok,error:ok?"":("点了行但会话没就绪（目标 "+(exp||t||"空")+"，当前 "+(u||"空")+"）"),friend_openid:u,friend_name:nm,friend_app_id:fa,messages:p};
  };
  var tStart=Date.now(),stableSig='',stableSince=0;
  var a=await waitFor(function(){
    var c=st.state.chat,f=c&&c.friend,ms=c&&c.messages;
    if(!f||!f.openid||!Array.isArray(ms)||!ms.length)return!1;
    if(exp){if(String(f.openid)!==exp)return!1}else if(String(f.openid)===prev)return!1;
    if(document.querySelectorAll('[msg-id]').length!==ms.length)return!1;
    var sig=String(f.openid)+':'+ms.length+':'+String(ms[ms.length-1]&&ms[ms.length-1].MsgId||'');
    if(sig!==stableSig){stableSig=sig;stableSince=Date.now();return!1}
    return Date.now()-stableSince>=250&&(Date.now()-tStart)>=300;
  },7e3,50);
  return pack(a);
}
async function __weLegacy(e){const t=String(e||"").trim();if(!t)return{ok:!1,error:"缺少搜索关键词",rows:[],mode:""};if(!document.querySelector("#app"))return{ok:!1,error:"页面还没就绪（拿不到 #app）",rows:[],mode:""};let r=se.viewReady?function(){const e=me();return e&&de(fe()).includes("搜访客")?e:null}():null,n=r?de(fe()):"";if(!r){if(se.viewReady=!1,!await l(()=>null!==le("已接待"),12e3,200))return{ok:!1,error:"侧栏没渲染出来（找不到「已接待」）",rows:[],mode:""};const e=le("已接待");if(e){const t=ue(e);await z(t.x,t.y),await d(120)}if(!await l(()=>null!==fe(),ce,200))return{ok:!1,error:"找不到搜索模式按钮（搜索区没渲染）",rows:[],mode:""};if(n=de(fe()),!n.includes("搜访客")){const e=fe();if(!e)return{ok:!1,error:"找不到搜索模式按钮",rows:[],mode:""};const t=ue(e);if(await z(t.x,t.y),!await l(()=>null!==pe("搜访客"),ce,200))return{ok:!1,error:`搜索模式不是「搜访客」（当前「${n}」）且菜单打不开`,rows:[],mode:n};const r=pe("搜访客");if(!r)return{ok:!1,error:"菜单里找不到「搜访客」",rows:[],mode:n};const o=ue(r);if(await z(o.x,o.y),await d(120),n=de(fe()),!n.includes("搜访客"))return{ok:!1,error:`切换搜索模式失败（仍是「${n}」）`,rows:[],mode:n}}if(!await l(()=>null!==me(),ce,200))return{ok:!1,error:"搜索框没出现（模式或视图不对）",rows:[],mode:n};if(r=me(),!r)return{ok:!1,error:"搜索框没出现（模式或视图不对）",rows:[],mode:n};se.viewReady=!0}const o=ue(r);await z(o.x,o.y),await J("selectAll"),await V(t),await J("Enter");const i=se.rowsSignature;if(i){if(!await l(()=>_e(he().map(e=>de(e)))!==i,2e3,100))return se.rowsSignature=_e(he().map(e=>de(e))),{ok:!0,error:"",rows:[],mode:n};await d(150)}else{const st=__arStore(),prevList=st?st.state.history&&st.state.history.list:null;let fired=!1,unsub=null;try{if(st&&"function"==typeof st.subscribe)unsub=st.subscribe(m=>{if(m&&/SET_HISTORYLIST/i.test(String(m.type||"")))fired=!0});await l(()=>fired||(st&&(st.state.history&&st.state.history.list)!==prevList)||he().length>0,4e3,100)}finally{if(unsub)try{unsub()}catch(e){}}await d(150)}const a=he().map((e,t)=>{const nm=de(e);return{index:t,name:nm,...__arRowMeta(t,nm),...ue(e)}});return se.rowsSignature=_e(a.map(e=>e.name)),{ok:!0,error:"",rows:a,mode:n}}function __geLegacy(e,t=""){const r=Math.trunc(Number(e)),n=he();if(!n.length)return{ok:!1,error:"结果列表里没有行（可能被刷新了）",friend_openid:"",friend_name:"",friend_app_id:"",messages:0};let o=Number.isFinite(r)?n[r]:void 0;if(!t||o&&de(o)===t||(o=n.find(e=>de(e)===t)),!o)return{ok:!1,error:`找不到第 ${e} 行${t?`（${t}）`:""}`,friend_openid:"",friend_name:"",friend_app_id:"",messages:0};const idx=n.indexOf(o),meta=__arRowMeta(idx,de(o)),exp=meta.openid||"",st=__arStore(),prev=st&&st.state.chat.friend&&st.state.chat.friend.openid||"",prevMsgs=st&&st.state.chat.messages;let friendMutAt=0,unsub=null;const pack=ok=>{const c=st?st.state.chat:{},s=c&&c.friend||{},u=String(s.openid||""),nm=String(s.name||""),fa=String(s.wechatapp_id||""),p=Array.isArray(c&&c.messages)?c.messages.length:0;return{ok,error:ok?"":`点了行但会话没就绪（目标 ${exp||t}，当前 ${u||"空"}）`,friend_openid:u,friend_name:nm,friend_app_id:fa,messages:p}};return(async()=>{try{if(st&&"function"==typeof st.subscribe)try{unsub=st.subscribe(m=>{if(m&&(m.type==="SET_FRIEND"||m.type==="setFriendInfoLoad"))friendMutAt=Date.now()})}catch(e){}const pos=ue(o);await z(pos.x,pos.y);let okStreak=0;const a=await l(()=>{if(!st)return!1;const c=st.state.chat,f=c&&c.friend,ms=c&&c.messages;if(!f||!f.openid||!Array.isArray(ms)||ms.length===0){okStreak=0;return!1}if(exp){if(String(f.openid)!==exp){okStreak=0;return!1}}else if(String(f.openid)===prev&&friendMutAt===0){okStreak=0;return!1}if(ms===prevMsgs&&String(f.openid)===prev&&friendMutAt===0){okStreak=0;return!1}if(document.querySelectorAll("[msg-id]").length!==ms.length){okStreak=0;return!1}okStreak+=1;return okStreak>=3},7e3,100);return pack(a)}finally{if(unsub)try{unsub()}catch(e){}}})()}function ye(e,t){const r=e[t];if("string"!=typeof r||!r)throw new Error(`动作参数缺少 ${t}`);return r}async function be(e,t){try{if("collect_customers"===e.name){const t=Number(e.params.limit)||0,r=Array.isArray(e.params.skip_ids)?e.params.skip_ids.filter(e=>"string"==typeof e):[];return{ok:!0,result:{...await q(t,r)},error:""}}if("goto_customer"===e.name){const t=await y(ye(e.params,"openid"),"string"==typeof e.params.app_id?e.params.app_id:"");return{ok:t.ok,result:{...t},error:t.error}}if("remove_star"===e.name){const t=await x(ye(e.params,"openid"),"string"==typeof e.params.app_id?e.params.app_id:"","string"==typeof e.params.color?e.params.color:"");return{ok:t.ok,result:{...t},error:t.error}}if("read_messages"===e.name){const t="number"==typeof e.params.since_ms?e.params.since_ms:null,r=await v(t);return{ok:r.ok,result:{ok:r.ok,staff_id:r.staff_id,messages:r.messages,history_complete:r.history_complete,min_msg_ts:r.min_msg_ts},error:r.ok?"":"读取会话消息失败"}}if("prepare_evidence"===e.name){const t=await oe(ye(e.params,"order_no"),"string"==typeof e.params.device_no?e.params.device_no:"",ye(e.params,"anchor_msg_id"));return{ok:t.ok,result:{...t},error:t.error}}if("capture_evidence"===e.name){const r=await ae(ye(e.params,"order_no"),"string"==typeof e.params.run_id?e.params.run_id:"",t,"string"==typeof e.params.device_no?e.params.device_no:"");return{ok:r.ok,result:{...r},error:r.error}}if("search_customer"===e.name){const t=await we(ye(e.params,"keyword"));return{ok:t.ok,result:{...t},error:t.error}}if("open_search_row"===e.name){const t=await ge(Number(e.params.index)||0,"string"==typeof e.params.name?e.params.name:"");return{ok:t.ok,result:{...t},error:t.error}}return{ok:!1,result:{},error:`未知动作: ${e.name}`}}catch(e){return{ok:!1,result:{},error:e instanceof Error?e.message:String(e)}}}!function(){const e=window;if(e.__ar_auto_booted)return void console.log("[AR_auto] 已注入过，跳过重复初始化");e.__ar_auto_booted=!0;const t={base:"http://localhost:9900",token:"string"==typeof window.AR_localToken?window.AR_localToken:""},r=new D(t,e=>be(e,t)),n={version:"claim-automation-2",staffId:m,collectCustomers:q,switchCustomer:y,readMessages:v,removeStar:x,prepareEvidence:oe,captureEvidence:(e,r)=>ae(e,r,t),searchCustomer:we,openSearchRow:ge,execute:e=>be(e,t),driver:r,start:()=>r.start(),stop:()=>r.stop()};e.AR_auto=n,r.start(),console.log(`[AR_auto] 工具箱已就绪（客服 ${n.staffId()||"未知"}，等待本机服务下发动作）`)}()})();
;window.__AR_SEARCH_BACKFILL__=async function(limit,exclude){var _ex=exclude&&exclude.length?new Set(exclude):null;
  var sleep=function(ms){return new Promise(function(r){setTimeout(r,ms)})};
  var l=function(fn,to,step){return new Promise(function(res){var end=Date.now()+to;(function chk(){if(fn())return res(true);if(Date.now()>=end)return res(false);setTimeout(chk,step||200)})()})};
  var p=function(){var app=document.querySelector('#app');var vue=app&&app.__vue__;if(!vue)return null;return vue.$store||vue.$root&&vue.$root.$store||null};
  var _st=p();var uid=String((_st&&(_st.getters||{}).user_id)||(_st&&_st.state&&_st.state.user&&_st.state.user.user_id)||(document.cookie.match(/xkf_userid=(\d+)/)||[])[1]||'');
  var devTokens=function(name){var t=String(name||'').trim();if(!t)return'';var out=[],seen={};var parts=t.split(/[^0-9A-Za-z]+/);for(var k=0;k<parts.length;k++){var s=parts[k];if(/^\d{6,14}$/.test(s)){if(s==='810054169')continue;if(s.length===11&&!/^[2-9]\d{10}$/.test(s))continue;if(!seen[s]){seen[s]=1;out.push(s)}}else if(/^[CcMm]\d{5,12}$/.test(s)){if(!seen[s]){seen[s]=1;out.push(s)}}}return out.join(',')};
  if(!uid)return{items:[]};
  var curHash=location.hash;
  var searchHash='#/search?wechatapp_id=506998';
  var chatHash='#/chat/receive?wechatapp_id=506998&type=2';
  var out=[];
  var deadline=Date.now()+30000;
  try{
    // 切到搜索页(不销毁主chat页,hash路由切换)
    if(location.hash.indexOf('/search')<0){location.hash=searchHash;if(!await l(function(){return location.hash.indexOf('/search')>=0},8000,200))return{items:[]};}
    var root=null;for(var w=0;w<30&&!root;w++){root=document.querySelector('.chat_search');if(!root){await sleep(500);if(w===4){var menu=document.querySelector('li.search-menu');if(menu)menu.click();else location.hash=searchHash}}}
    if(!root)throw new Error('search component missing');
    var comp=root.__vue__;
    if(!comp){var all=document.querySelectorAll('*');for(var i=0;i<all.length;i++){if(root.contains(all[i])&&all[i].__vue__){comp=all[i].__vue__;break}}}
    if(!comp||typeof comp.getNewVersionData!=='function')throw new Error('search comp not ready');
    if(typeof comp.getSearchParams==='function'){try{await comp.getSearchParams()}catch(_){}}
    await l(function(){return !!(comp.appList&&comp.appList.length>0&&String(comp.quanbu||'').length>0)},8000,200);
    var more=document.querySelector('.more-search-item-btn');if(more&&String(more.textContent||'').indexOf('查看更多')>=0){more.click();await sleep(400)}
    var now=new Date(),y=now.getFullYear(),mo=now.getMonth();
    var stSec=Math.floor(new Date(y,mo,1).getTime()/1000);
    var enSec=Math.floor(new Date(y,mo+1,0,23,59,59).getTime()/1000);
    comp.over='';comp.assign_channel_id='';comp.staff_group_id='';comp.staff_user_id=uid;comp.start_time=stSec;comp.end_time=enSec;
    comp.newPageData=comp.newPageData||{};comp.newPageData.searchType='';comp.newPageData.searchValue='';comp.newPageData.page=1;comp.newPageData.contents=[];comp.newPageData.has_more=true;
    comp.newPageData.isAlldata=false;comp.newPageData.list_loading=false;
    await comp.getNewVersionData();
    var firstCs=comp.newPageData.contents||[];
    if(!firstCs.length){await sleep(1200);comp.newPageData.list_loading=false;try{await comp.getNewVersionData()}catch(_){}firstCs=comp.newPageData.contents||[];}
    if(!firstCs.length)return{items:[]};
    if(Date.now()>deadline)return{items:[]};
    var seen={},pages=1,empty=0;
    var countNew=function(){var n=0;var cs=comp.newPageData.contents||[];for(var i=0;i<cs.length;i++){var o=String((cs[i]._source||{}).openid||'');if(o&&!seen[o]){seen[o]=1;n++}}return n};
    countNew();
    while(pages<20&&empty<2&&Date.now()<deadline&&(!limit||out.length<limit)){
      comp.newPageData.page+=1;comp.newPageData.list_loading=false;
      try{await comp.getNewVersionData()}catch(e){break}
      for(var w2=0;w2<40&&comp.newPageData.list_loading;w2++)await sleep(250);
      pages++;
      if(countNew()===0)empty++;else empty=0;
    }
    var cs=comp.newPageData.contents||[];
    var seen2={};
    for(var i=0;i<cs.length;i++){
      var src=cs[i]._source||{},oid=String(src.openid||'');
      if(!oid||seen2[oid])continue;if(_ex&&_ex.has(oid))continue;seen2[oid]=1;
      var devs=src.device_nos||src.deviceNo||src.devices||src.device||'';
      if(Array.isArray(devs))devs=devs.join(',');
      if(!devs)devs=devTokens(String(src.nickname||src.name||''));
      out.push({openid:oid,app_id:String(src.app_id||src.wechatapp_id||''),nickname:String(src.nickname||src.name||''),device_nos:(Array.isArray(devs)?devs.map(String):String(devs||'').split(/[^\dCcMm]+/)).filter(Boolean),star_color:'',last_chat_time_ms:Number(src.create_time||0)*1000||0,last_chat_from:''});
    }
  }catch(err){}
  finally{
    // 切回聊天页并等待store就绪(完全修复: p()每次重取store,不持旧引用)
    try{location.hash=chatHash}catch(e){}
    for(var w3=0;w3<40;w3++){
      if(location.hash.indexOf('/chat/receive')>=0&&p()&&p().state&&p().state.receive)break;
      await sleep(200);
    }
  }
  return{items:out};
};

;;window.__AR_STAR_SET__=async function(){
  var sleep=function(ms){return new Promise(function(r){setTimeout(r,ms)})};
  var l=function(fn,to,step){return new Promise(function(res){var end=Date.now()+to;(function chk(){if(fn())return res(true);if(Date.now()>=end)return res(false);setTimeout(chk,step||200)})()})};
  var p=function(){var app=document.querySelector('#app');var vue=app&&app.__vue__;if(!vue)return null;return vue.$store||vue.$root&&vue.$root.$store||null};
  var st=p();
  if(!st)return{ok:false,error:'页面 store 不可用',ids:[]};
  var curHash=location.hash;
  var chatHash='#/chat/receive?wechatapp_id=506998&type=2';
  var tabFn=function(txt){var tabs=Array.from(document.querySelectorAll('.list-filter-tab'));for(var i=0;i<tabs.length;i++){var t=String(tabs[i].textContent||'').trim();if(txt==='全部'?t==='全部':t.indexOf(txt)===0)return tabs[i]}return null};
  var origSdf=null;
  try{origSdf=JSON.parse(JSON.stringify(st.state.receive.starDateFilter||null))}catch(_){}
  var deadline=Date.now()+120000;
  var okSwitched=false;
  try{
    if(location.hash.indexOf('/chat/receive')<0){location.hash=chatHash;await l(function(){return location.hash.indexOf('/chat/receive')>=0},8000,200)}
    await l(function(){return !!tabFn('星标')},8000,200);
    var tab=tabFn('星标');
    if(!tab)return{ok:false,error:'未找到星标筛选入口',ids:[]};
    if(st.state.receive.lable!=='星标'){
      tab.click();
      await l(function(){return st.state.receive.lable==='星标'},2500,150);
      if(st.state.receive.lable!=='星标'){
        var r0=tab.getBoundingClientRect();
        var evs=['pointerdown','mousedown','pointerup','mouseup','click'];
        for(var ei=0;ei<evs.length;ei++){var nm=evs[ei];var Ctor=(nm.indexOf('pointer')===0&&typeof PointerEvent!=='undefined')?PointerEvent:MouseEvent;tab.dispatchEvent(new Ctor(nm,{bubbles:true,cancelable:true,clientX:r0.x+r0.width/2,clientY:r0.y+r0.width/2}));await sleep(30)}
        await l(function(){return st.state.receive.lable==='星标'},5000,150);
      }
    }
    if(st.state.receive.lable!=='星标')return{ok:false,error:'切换星标筛选失败（lable 未变为星标）',ids:[]};
    okSwitched=true;
    try{st.commit('SET_RECEIVE_STAR_DATE',{type:'custom',range:['2000-01-01','2099-12-31']})}catch(_){}
    try{await st.dispatch('GetReceiveList',{page:1})}catch(_){}
    await l(function(){return st.state.receive.receiveIsLoading!==true},8000,200);
    await sleep(500);
    var seen={},ids=[],nids=0;
    var collect=function(){var lst=st.state.receive.list||[];for(var i=0;i<lst.length;i++){var o=String(lst[i].openid||'');if(o&&!seen[o]){seen[o]=1;ids.push(o);nids++}}};
    collect();
    var panel=document.querySelector('.receive-list-box .__panel');
    var stable=0,steps=0;
    while(steps<60&&stable<3&&Date.now()<deadline){
      steps++;
      var before=nids;
      if(panel){
        panel.scrollTop=panel.scrollHeight;
        try{panel.dispatchEvent(new WheelEvent('wheel',{deltaY:900,bubbles:true,cancelable:true}));panel.dispatchEvent(new WheelEvent('wheel',{deltaY:900,bubbles:true,cancelable:true}))}catch(_){}
      }
      await sleep(700);
      collect();
      if(nids>before)stable=0;else stable++;
    }
    collect();
    try{window.__arStarIds={at:Date.now(),ids:ids};localStorage.setItem('__arStarIds',JSON.stringify(window.__arStarIds))}catch(_){}
    return{ok:true,ids:ids};
  }catch(e){
    return{ok:false,error:String((e&&e.message)||e),ids:[]};
  }finally{
    if(okSwitched){
      try{var allT=tabFn('全部');if(allT&&st.state.receive.lable!=='全部')allT.click()}catch(_){}
      try{if(origSdf)st.commit('SET_RECEIVE_STAR_DATE',origSdf)}catch(_){}
    }
    try{if(location.hash!==curHash&&curHash.indexOf('/chat/receive')>=0)location.hash=curHash}catch(_){}
  }
};
;window.__AR_PICKUP_QUERY__=async function(excludeOpenids){
  var sleep=function(ms){return new Promise(function(r){setTimeout(r,ms)})};
  var l=function(fn,to,step){return new Promise(function(res){var end=Date.now()+to;(function chk(){if(fn())return res(true);if(Date.now()>=end)return res(false);setTimeout(chk,step||200)})()})};
  var p=function(){var app=document.querySelector('#app');var vue=app&&app.__vue__;if(!vue)return null;return vue.$store||vue.$root&&vue.$root.$store||null};
  var _st=p();var uid=String((_st&&(_st.getters||{}).user_id)||(_st&&_st.state&&_st.state.user&&_st.state.user.user_id)||(document.cookie.match(/xkf_userid=(\d+)/)||[])[1]||'');
  var devTokens=function(name){var t=String(name||'').trim();if(!t)return'';var out=[],seen={};var parts=t.split(/[^0-9A-Za-z]+/);for(var k=0;k<parts.length;k++){var s=parts[k];if(/^\d{6,14}$/.test(s)){if(s==='810054169')continue;if(s.length===11&&!/^[2-9]\d{10}$/.test(s))continue;if(!seen[s]){seen[s]=1;out.push(s)}}else if(/^[CcMm]\d{5,12}$/.test(s)){if(!seen[s]){seen[s]=1;out.push(s)}}}return out.join(',')};
  if(!uid)return{items:[]};
  var curHash=location.hash;
  var searchHash='#/search?wechatapp_id=506998';
  var chatHash='#/chat/receive?wechatapp_id=506998&type=2';
  var starOpenidList=[];if(typeof window.__AR_STAR_SET__==='function'){var _sr=await window.__AR_STAR_SET__();if(!_sr||!_sr.ok)return{items:[],error:'尾量补漏已取消：实时星标列表拉取失败（'+String((_sr&&_sr.error)||'未知')+'），为防误扫星标本次未执行'};starOpenidList=_sr.ids||[];}else{return{items:[],error:'尾量补漏已取消：缺少实时星标查询函数 __AR_STAR_SET__'};}var exSet={};if(excludeOpenids&&excludeOpenids.length){for(var q0=0;q0<excludeOpenids.length;q0++)exSet[String(excludeOpenids[q0])]=1}for(var s0=0;s0<starOpenidList.length;s0++){if(starOpenidList[s0])exSet[String(starOpenidList[s0])]=1}var exPre={};for(var ek in exSet){if(exSet.hasOwnProperty(ek)&&ek)exPre[ek.split('.')[0]]=1}
  try{var _sj=JSON.parse(localStorage.getItem('__arStarIds')||'null');if(_sj&&Array.isArray(_sj.ids)&&Date.now()-Number(_sj.at||0)<21600000){exSet=exSet||{};for(var _sk=0;_sk<_sj.ids.length;_sk++){var _sv=String(_sj.ids[_sk]||'');if(_sv){exSet[_sv]=1;if(_sv.indexOf('.')>0)exSet[_sv.split('.')[0]]=1}}}}catch(_se){}
  var out=[];
  var deadline=Date.now()+900000;
  try{
    if(location.hash.indexOf('/search')<0){location.hash=searchHash;if(!await l(function(){return location.hash.indexOf('/search')>=0},8000,200))return{items:[]};}
    var root=null;for(var w=0;w<30&&!root;w++){root=document.querySelector('.chat_search');if(!root){await sleep(500);if(w===4){var menu=document.querySelector('li.search-menu');if(menu)menu.click();else location.hash=searchHash}}}
    if(!root)throw new Error('search component missing');
    var comp=root.__vue__;
    if(!comp){var all=document.querySelectorAll('*');for(var i=0;i<all.length;i++){if(root.contains(all[i])&&all[i].__vue__){comp=all[i].__vue__;break}}}
    if(!comp||typeof comp.getNewVersionData!=='function')throw new Error('search comp not ready');
    if(typeof comp.getSearchParams==='function'){try{await comp.getSearchParams()}catch(_){}}
    await l(function(){return !!(comp.appList&&comp.appList.length>0&&String(comp.quanbu||'').length>0)},8000,200);
    var more=document.querySelector('.more-search-item-btn');if(more&&String(more.textContent||'').indexOf('查看更多')>=0){more.click();await sleep(400)}
    var now=new Date(),y=now.getFullYear(),mo=now.getMonth();
    var stSec=Math.floor(new Date(y,mo,1).getTime()/1000);
    var enSec=Math.floor(new Date(y,mo+1,0,23,59,59).getTime()/1000);
    comp.over='';comp.assign_channel_id='';comp.staff_group_id='';comp.staff_user_id=uid;comp.start_time=stSec;comp.end_time=enSec;
    comp.newPageData=comp.newPageData||{};comp.newPageData.searchType='';comp.newPageData.searchValue='';comp.newPageData.page=1;comp.newPageData.contents=[];comp.newPageData.has_more=true;
    comp.newPageData.isAlldata=false;comp.newPageData.list_loading=false;
    await comp.getNewVersionData();
    var firstCs=comp.newPageData.contents||[];
    if(!firstCs.length){await sleep(1200);comp.newPageData.list_loading=false;try{await comp.getNewVersionData()}catch(_){}firstCs=comp.newPageData.contents||[];}
    if(!firstCs.length)return{items:[]};
    var seen={},pages=1,empty=0;try{localStorage.setItem('__arPickupLiveProg',JSON.stringify({phase:'query',pages:1,found:0,at:Date.now()}))}catch(_p0){}
    var countNew=function(){var n=0;var cs=comp.newPageData.contents||[];for(var i=0;i<cs.length;i++){var o=String((cs[i]._source||{}).openid||'');if(o&&!seen[o]){seen[o]=1;n++}}return n};
    countNew();
    while(pages<1000&&empty<2&&Date.now()<deadline){
      comp.newPageData.page+=1;comp.newPageData.list_loading=false;
      try{await comp.getNewVersionData()}catch(e){break}
      for(var w2=0;w2<40&&comp.newPageData.list_loading;w2++)await sleep(250);
      await sleep(150);
      pages++;
      if(countNew()===0)empty++;else empty=0;
      try{localStorage.setItem('__arPickupLiveProg',JSON.stringify({phase:'query',pages:pages,found:Object.keys(seen||{}).length,at:Date.now()}))}catch(_pg){}
    }
    var cs=comp.newPageData.contents||[];
    var seen2={};
    for(var i=0;i<cs.length;i++){
      var src=cs[i]._source||{},oid=String(src.openid||'');
      if(!oid||seen2[oid])continue;if(exSet&&exSet[oid])continue;if(exPre[oid.split('.')[0]])continue;seen2[oid]=1;
      var devs=src.device_nos||src.deviceNo||src.devices||src.device||'';
      if(Array.isArray(devs))devs=devs.join(',');
      if(!devs)devs=devTokens(String(src.nickname||src.name||''));
      out.push({openid:oid,app_id:String(src.app_id||src.wechatapp_id||'506998'),nickname:String(src.nickname||src.name||''),device_nos:(Array.isArray(devs)?devs.map(String):String(devs||'').split(/[^\dCcMm]+/)).filter(Boolean),star_color:'',last_chat_time_ms:Number(src.create_time||0)*1000||0,last_chat_from:''});
    }
  }catch(err){}
  finally{
    try{location.hash=chatHash}catch(e){}
    for(var w3=0;w3<40;w3++){
      if(location.hash.indexOf('/chat/receive')>=0&&p()&&p().state&&p().state.receive)break;
      await sleep(200);
    }
  }
  return{items:out,pages:pages,starOpenids:starOpenidList};
};
/* __AR_PICKUP_WATCHER_377_START__ */;(function(){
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
})();/* __AR_PICKUP_WATCHER_377_END__ */
