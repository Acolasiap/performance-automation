# -*- coding: utf-8 -*-
"""1.1.367 bundle：
将 we()（搜访客）与 ge()（点行开会话）改为优先走页面 chat-content 组件原生方法：
- we：设置 cc.info / cc.searchType=1 / 清 isLoad 后调 cc.handleSearch()，等 cc.isLoad 变 false 确认请求完成，
  把 store.state.history.list 快照到 window.__arSearchSnapshot，返回带 index/openid 的 rows；
- ge：按 name 在快照中匹配未使用项（兼容 Python `row.get('index') or index` 的 0 值与重排），直接 cc.openChat(item)，
  保留原有 300ms 静默窗 + DOM [msg-id] 同步校验（期望 openid == item.openid）；
- 找不到组件或原生调用异常时回退到原 legacy 实现（__weLegacy / __geLegacy），零硬失败面。
全部局部 sleep 用内联 Promise 命名 sleepMs，避免撞局部变量（如 y 内的 const d）。
"""
import hashlib
import sys
sys.path[:0] = ['D:/2026-12-04-23-31-49']
from patch_io import env_path, write_output

BUNDLE = env_path('BUNDLE_367', r'D:/upgrade_343/asar_new/modules/automation.bundle.js')

HELPERS_AND_WE_GE = r"""
function __findChatContent(){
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
"""


def main():
    raw = open(BUNDLE, 'rb').read()
    s = raw.decode('utf-8')
    if 'function __findChatContent()' in s:
        print('bundle 367 already patched, skip')
        return

    old_we_head = 'async function we(e){'
    assert s.count(old_we_head) == 1, ('we count', s.count(old_we_head))
    s = s.replace(old_we_head, 'async function __weLegacy(e){', 1)

    old_ge_head = 'function ge(e,t=""){'
    assert s.count(old_ge_head) == 1, ('ge count', s.count(old_ge_head))
    s = s.replace(old_ge_head, 'function __geLegacy(e,t=""){', 1)

    # 插在 __weLegacy 之前
    pos = s.index('async function __weLegacy(e){')
    s = s[:pos] + HELPERS_AND_WE_GE.strip() + '\n' + s[pos:]

    write_output(BUNDLE, s.encode('utf-8'))
    print('bundle 367 written, md5', hashlib.md5(s.encode('utf-8')).hexdigest())


if __name__ == '__main__':
    main()
