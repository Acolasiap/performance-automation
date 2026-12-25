# -*- coding: utf-8 -*-
"""v19：q() 改为「每轮服务端本月筛选 + 强制刷新」，不再复用旧快照。

- 每轮开跑 commit('SET_RECEIVE_STAR_DATE',{type:'custom',range:[本月1日,今天]}) + dispatch('GetReceiveList')
- 只滚本月 4 页（list_total≈95），连续 3 次无新增 / 20 页上限
- 删除 __arStarCache 命中分支与写入（避免旧列表漏新增客户）
"""
import os as _self_os, sys as _self_sys
_self_dir = _self_os.path.dirname(_self_os.path.abspath(__file__))
if _self_dir not in _self_sys.path:
    _self_sys.path.insert(0, _self_dir)
import os, sys
from patch_io import env_path

BUNDLE = env_path('BUNDLE', r'D:/asar_check_work/modules/automation.bundle.js')
START = 'async function q('
END = 'var R=["completed","stopped","failed"];'

NEW_Q = """async function q(e,t){const r=p();if(!r)throw new Error("页面 store 不可用");
 if(await async function(e){if(e.state.receive?.lable===u)return;const t=await async function(){const e=Date.now()+8e3;for(;;){const t=N();if(t)return t;if(Date.now()>=e)return null;await d(200)}}();if(!t)throw new Error("未找到星标筛选入口（列表未渲染完或页面不在聊天视图）");if(await l(()=>!0!==e.state.receive?.receiveIsLoading,5e3),await d(400),t.click(),await l(()=>e.state.receive?.lable===u,2e3))return;const r=t.getBoundingClientRect(),n={bubbles:!0,cancelable:!0,clientX:r.x+r.width/2,clientY:r.y+r.width/2};for(const e of["pointerdown","mousedown","pointerup","mouseup","click"]){const r=e.startsWith("pointer")&&"function"==typeof PointerEvent?PointerEvent:MouseEvent;t.dispatchEvent(new r(e,n)),await d(40)}if(!await l(()=>e.state.receive?.lable===u,6e3))throw new Error("切换星标筛选失败（store.receive.lable 未变）")}(r),!await l(()=>!0!==r.state.receive?.receiveIsLoading&&w(r).length>0,8e3,250)){if(r.state.receive?.lable!==u)throw new Error("切换星标筛选失败（store.receive.lable 未变）");if(!0===r.state.receive?.receiveIsLoading)throw new Error("星标列表加载超时（页面仍在加载）");return{items:[],scanned:0,exhausted:!0}}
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
 if(typeof window.__AR_SEARCH_BACKFILL__==='function'){
  try{
   var extra=await window.__AR_SEARCH_BACKFILL__(16,Array.from(n));
   if(extra&&Array.isArray(extra.items)){
    for(var k=0;k<extra.items.length;k++){var it=extra.items[k];var key=A(it);if(!o.has(key)){o.add(key);i.push(it);if(i.length>=e)break}}
   }
  }catch(err){}
 }
 return{items:i,scanned:a,exhausted:c>=3||pg>=20}}
"""


def main():
    s = open(BUNDLE, encoding='utf-8').read()
    i = s.find(START)
    j = s.find(END, i)
    assert i >= 0 and j > i, '锚点未找到'
    s2 = s[:i] + NEW_Q + s[j:]
    open(BUNDLE, 'w', encoding='utf-8').write(s2)
    print('q() 已替换:', len(s), '->', len(s2))


if __name__ == '__main__':
    main()
