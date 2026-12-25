# -*- coding: utf-8 -*-
"""1.1.360 automation.bundle.js 搜索取人提速（不改归属判定规则）：
1. we() 去掉 0 结果白等 8s：首次无基线签名时监听 Vuex SET_HISTORYLIST 或 4s 上限；已有基线签名且已变化时不再等 length>0。
2. ge() 校验目标行 openid 与消息归属当前会话（msg.openid === friend.openid），超时 12s -> 6s，轮询 200ms -> 100ms。
3. 返回行附带 openid/wechatapp_id（来自 history.list / receive.list），供 pyrt 精确优先匹配。
"""
import sys
sys.path.insert(0, r'D:/2026-12-04-23-31-49')
from patch_io import write_output

from patch_io import env_path
BUNDLE = env_path('BUNDLE_360', r'D:/upgrade_343/asar_new/modules/automation.bundle.js')


def clean_replacement():
    # 用干净可读版替换（避免上面的占位变量混淆）
    return r'''function __arStore(){const a=document.querySelector("#app"),v=a&&a.__vue__;return v&&v.$store||null}function __arRowMeta(idx,name){const st=__arStore(),want=String(name||"").replace(/\s+/g,"");if(!st)return{};const lists=[st.state.history&&st.state.history.list,st.state.receive&&st.state.receive.list].filter(l=>Array.isArray(l)),domCount=he().length;for(const l of lists){const it=l.length===domCount?l[idx]:null;if(it&&(!want||String(it.name||"").replace(/\s+/g,"")===want))return{openid:String(it.openid||""),wechatapp_id:String(it.wechatapp_id||"")}}for(const l of lists){const it=want?l.find(x=>String(x.name||"").replace(/\s+/g,"")===want):null;if(it)return{openid:String(it.openid||""),wechatapp_id:String(it.wechatapp_id||"")}}return{}}async function we(e){const t=String(e||"").trim();if(!t)return{ok:!1,error:"缺少搜索关键词",rows:[],mode:""};if(!document.querySelector("#app"))return{ok:!1,error:"页面还没就绪（拿不到 #app）",rows:[],mode:""};let r=se.viewReady?function(){const e=me();return e&&de(fe()).includes("搜访客")?e:null}():null,n=r?de(fe()):"";if(!r){if(se.viewReady=!1,!await l(()=>null!==le("已接待"),12e3,200))return{ok:!1,error:"侧栏没渲染出来（找不到「已接待」）",rows:[],mode:""};const e=le("已接待");if(e){const t=ue(e);await z(t.x,t.y),await d(120)}if(!await l(()=>null!==fe(),ce,200))return{ok:!1,error:"找不到搜索模式按钮（搜索区没渲染）",rows:[],mode:""};if(n=de(fe()),!n.includes("搜访客")){const e=fe();if(!e)return{ok:!1,error:"找不到搜索模式按钮",rows:[],mode:""};const t=ue(e);if(await z(t.x,t.y),!await l(()=>null!==pe("搜访客"),ce,200))return{ok:!1,error:`搜索模式不是「搜访客」（当前「${n}」）且菜单打不开`,rows:[],mode:n};const r=pe("搜访客");if(!r)return{ok:!1,error:"菜单里找不到「搜访客」",rows:[],mode:n};const o=ue(r);if(await z(o.x,o.y),await d(120),n=de(fe()),!n.includes("搜访客"))return{ok:!1,error:`切换搜索模式失败（仍是「${n}」）`,rows:[],mode:n}}if(!await l(()=>null!==me(),ce,200))return{ok:!1,error:"搜索框没出现（模式或视图不对）",rows:[],mode:n};if(r=me(),!r)return{ok:!1,error:"搜索框没出现（模式或视图不对）",rows:[],mode:n};se.viewReady=!0}const o=ue(r);await z(o.x,o.y),await J("selectAll"),await V(t),await J("Enter");const i=se.rowsSignature;if(i){if(!await l(()=>_e(he().map(e=>de(e)))!==i,2e3,100))return se.rowsSignature=_e(he().map(e=>de(e))),{ok:!0,error:"",rows:[],mode:n};await d(150)}else{const st=__arStore(),prevList=st?st.state.history&&st.state.history.list:null;let fired=!1,unsub=null;try{if(st&&"function"==typeof st.subscribe)unsub=st.subscribe(m=>{if(m&&/SET_HISTORYLIST/i.test(String(m.type||"")))fired=!0});await l(()=>fired||(st&&(st.state.history&&st.state.history.list)!==prevList)||he().length>0,4e3,100)}finally{if(unsub)try{unsub()}catch(e){}}await d(150)}const a=he().map((e,t)=>{const nm=de(e);return{index:t,name:nm,...__arRowMeta(t,nm),...ue(e)}});return se.rowsSignature=_e(a.map(e=>e.name)),{ok:!0,error:"",rows:a,mode:n}}function ge(e,t=""){const r=Math.trunc(Number(e)),n=he();if(!n.length)return{ok:!1,error:"结果列表里没有行（可能被刷新了）",friend_openid:"",friend_name:"",friend_app_id:"",messages:0};let o=Number.isFinite(r)?n[r]:void 0;if(!t||o&&de(o)===t||(o=n.find(e=>de(e)===t)),!o)return{ok:!1,error:`找不到第 ${e} 行${t?`（${t}）`:""}`,friend_openid:"",friend_name:"",friend_app_id:"",messages:0};const idx=n.indexOf(o),meta=__arRowMeta(idx,de(o)),exp=meta.openid||"",st=__arStore(),prev=st&&st.state.chat.friend&&st.state.chat.friend.openid||"",prevMsgs=st&&st.state.chat.messages;let friendMutAt=0,unsub=null;const pack=ok=>{const c=st?st.state.chat:{},s=c&&c.friend||{},u=String(s.openid||""),nm=String(s.name||""),fa=String(s.wechatapp_id||""),p=Array.isArray(c&&c.messages)?c.messages.length:0;return{ok,error:ok?"":`点了行但会话没就绪（目标 ${exp||t}，当前 ${u||"空"}）`,friend_openid:u,friend_name:nm,friend_app_id:fa,messages:p}};return(async()=>{try{if(st&&"function"==typeof st.subscribe)try{unsub=st.subscribe(m=>{if(m&&(m.type==="SET_FRIEND"||m.type==="setFriendInfoLoad"))friendMutAt=Date.now()})}catch(e){}const pos=ue(o);await z(pos.x,pos.y);const a=await l(()=>{if(!st)return!1;const c=st.state.chat,f=c&&c.friend,ms=c&&c.messages;if(!f||!f.openid||!Array.isArray(ms)||ms.length===0)return!1;if(exp){if(String(f.openid)!==exp)return!1}else if(String(f.openid)===prev&&friendMutAt===0)return!1;if(ms===prevMsgs&&String(f.openid)===prev&&friendMutAt===0)return!1;if(document.querySelectorAll("[msg-id]").length!==ms.length)return!1;return!0},6e3,100);return pack(a)}finally{if(unsub)try{unsub()}catch(e){}}})()}'''


def main():
    s = open(BUNDLE, encoding='utf-8').read()
    if '__arRowMeta(' in s:
        print('already patched, skip')
        return
        return
    start = s.find('async function we(e){')
    end = s.find('function ye(e,t){')
    assert start > 0 and end > start, (start, end)
    ns = clean_replacement()
    out = s[:start] + ns + s[end:]
    assert out.count('async function we(e){') == 1 and out.count('function ge(e,t=""){') == 1
    assert 'he().length>0,8e3' not in out
    write_output(BUNDLE, out.encode('utf-8'))
    print('bundle patched ->', BUNDLE, 'len', len(out))


if __name__ == '__main__':
    main()
