# -*- coding: utf-8 -*-
"""1.1.366 bundle：
1. y()（switchCustomer）getFriendInfo 返回空时重试 3 次（间隔 0.5s/1.0s），降低瞬时假「客户已失效或无法加载」；
2. 新增 window.__AR_STAR_SET__()：切星标 tab + 全日期（2000-01-01~2099-12-31）拉全所有星标客户，失败 fail-closed；
3. __AR_PICKUP_QUERY__ 起扫前先拉实时星标全集，按精确 openid 与点前缀双重排除星标，返回 starOpenids；
4. watcher 遇 res.error 直接结束报错（不触发 recheck），否则把 star_openids 一并传给后端。
"""
import hashlib
import sys
sys.path[:0] = ['D:/2026-12-04-23-31-49']
from patch_io import env_path, write_output

BUNDLE = env_path('BUNDLE_366', r'D:/upgrade_343/asar_new/modules/automation.bundle.js')

STAR_SET_FN = r"""
;window.__AR_STAR_SET__=async function(){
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
"""


def main():
    raw = open(BUNDLE, 'rb').read()
    s = raw.decode('utf-8')
    if '__AR_STAR_SET__=' in s and 'star_openids:' in s:
        print('bundle 366 already patched, skip')
        return
    assert '__AR_STAR_SET__=' not in s, 'partial star set present'

    # 1) y() getFriendInfo 重试
    old_y = 'else{const r=await n.dispatch("getFriendInfo",{openid:e,wechatapp_id:t||void 0}),a=r&&"object"==typeof r?r:null;if(!a||!a.openid)return{ok:!1,error:"客户已失效或无法加载",waited_ms:Date.now()-i,friend_openid:""};await o.openChat(a)}'
    new_y = 'else{let a=null;for(let _t=0;_t<3;_t++){if(_t>0)await new Promise(function(r){setTimeout(r,500*_t)});const info=await n.dispatch("getFriendInfo",{openid:e,wechatapp_id:t||void 0});if(info&&"object"==typeof info&&info.openid){a=info;break}}if(!a||!a.openid)return{ok:!1,error:"客户已失效或无法加载",waited_ms:Date.now()-i,friend_openid:""};await o.openChat(a)}'
    assert s.count(old_y) == 1
    s = s.replace(old_y, new_y, 1)

    # 2) 注入 __AR_STAR_SET__
    anchor_q = 'window.__AR_PICKUP_QUERY__=async function(excludeOpenids){'
    assert s.count(anchor_q) == 1
    s = s.replace(anchor_q, STAR_SET_FN.strip() + '\n;' + anchor_q, 1)

    # 3) __AR_PICKUP_QUERY__ 起扫前实时拉星标并构建 exSet / exPre
    old_ex = 'var exSet=null;if(excludeOpenids&&excludeOpenids.length){exSet={};for(var q0=0;q0<excludeOpenids.length;q0++)exSet[excludeOpenids[q0]]=1}'
    new_ex = (
        "var starOpenidList=[];"
        "if(typeof window.__AR_STAR_SET__==='function'){"
        "var _sr=await window.__AR_STAR_SET__();"
        "if(!_sr||!_sr.ok)return{items:[],error:'尾量补漏已取消：实时星标列表拉取失败（'+String((_sr&&_sr.error)||'未知')+'），为防误扫星标本次未执行'};"
        "starOpenidList=_sr.ids||[];"
        "}else{return{items:[],error:'尾量补漏已取消：缺少实时星标查询函数 __AR_STAR_SET__'};}"
        "var exSet={};if(excludeOpenids&&excludeOpenids.length){for(var q0=0;q0<excludeOpenids.length;q0++)exSet[String(excludeOpenids[q0])]=1}"
        "for(var s0=0;s0<starOpenidList.length;s0++){if(starOpenidList[s0])exSet[String(starOpenidList[s0])]=1}"
        "var exPre={};for(var ek in exSet){if(exSet.hasOwnProperty(ek)&&ek)exPre[ek.split('.')[0]]=1}"
    )
    assert s.count(old_ex) == 1
    s = s.replace(old_ex, new_ex, 1)

    old_flt = 'if(!oid||seen2[oid])continue;if(exSet&&exSet[oid])continue;seen2[oid]=1;'
    new_flt = "if(!oid||seen2[oid])continue;if(exSet&&exSet[oid])continue;if(exPre[oid.split('.')[0]])continue;seen2[oid]=1;"
    assert s.count(old_flt) == 1
    s = s.replace(old_flt, new_flt, 1)

    old_ret = 'return{items:out,pages:pages};'
    new_ret = 'return{items:out,pages:pages,starOpenids:starOpenidList};'
    assert s.count(old_ret) == 1
    s = s.replace(old_ret, new_ret, 1)

    # 4) watcher 处理 error 并传 star_openids
    old_w = "var items=(res&&res.items)||[];"
    new_w = (
        "var items=(res&&res.items)||[];"
        "if(res&&res.error){window.__arPickupDoneTs=req;window.__arPickupBusy=false;"
        "try{localStorage.removeItem('__arPickupPending');localStorage.setItem('__arPickupResult',JSON.stringify({ok:false,error:String(res.error),at:Date.now()}))}catch(_){}"
        "return null;}"
    )
    assert s.count(old_w) == 1
    s = s.replace(old_w, new_w, 1)

    old_body = "body:JSON.stringify({scope:'pickup',candidates:items})"
    new_body = "body:JSON.stringify({scope:'pickup',candidates:items,star_openids:(res&&res.starOpenids)||[]})"
    assert s.count(old_body) == 1
    s = s.replace(old_body, new_body, 1)

    write_output(BUNDLE, s.encode('utf-8'))
    print('bundle 366 written, md5', hashlib.md5(s.encode('utf-8')).hexdigest())


if __name__ == '__main__':
    main()
