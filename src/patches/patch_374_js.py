# -*- coding: utf-8 -*-
"""1.1.374 automation.bundle.js：read_messages 返回历史加载完备性 history_complete 与 min_msg_ts。

背景：pyrt 判定层 `no_staff_message` 在 1.1.374 按用户拍板「确认历史读全后无本人消息才判无效去星；
历史未读全落 failed 冷却重试不判死」。原 read_messages(v) 最多滚 12 次/12s，滚不动就 break 返回 ok:true，
Python 无法区分「到底了确实无消息」与「历史太长没滚到 30 天前/超时」，导致假 no_staff_message。

改动仅两处（其余字节零改动，截图/锚点/出图/搜索全不动）：
1) v(e, t=2e4)：最多 24 次滚动、20s 预算。只有「已加载最早消息 <= since_ms」或「滚顶多次无新增（或顶部出现没有更多消息）确认到底」才 history_complete=true；
   预算超时或 24 次滚完仍未到窗口起点则 history_complete=false。返回附带 min_msg_ts。
2) 动作分派 read_messages：把 result 透传 history_complete、min_msg_ts 给 Python。
"""
import hashlib
import sys

SRC = r'C:/Users/Administrator/AppData/Roaming/zhima-desktop/zhima-hotpatch/modules/automation.bundle.js'
OUT = r'D:/upgrade_343/out/automation-374.js'
SRC_MD5 = 'e27162316e36b445b0721286281f4504'

raw = open(SRC, 'rb').read()
md5 = hashlib.md5(raw).hexdigest()
assert md5 == SRC_MD5, f'automation src md5 mismatch: {md5}'
s = raw.decode('utf-8')

old_v = 'async function v(e,t=12e3){const r=p();if(!r)return{ok:!1,staff_id:"",messages:[]};const n=Date.now()+t;if(null!==e&&Number.isFinite(e))for(let t=0;t<12;t+=1){const t=g(r),o=k(t);if(null!==o&&o<=e)break;if(Date.now()>=n)break;const i=b();if(!i)break;const a=t.length;if(i.scrollTop=0,!await l(()=>g(r).length>a,2500,250))break}const o=g(r).map(S);return{ok:!0,staff_id:m(),messages:o}}'
assert s.count(old_v) == 1, f'old_v count={s.count(old_v)}'

new_v = 'async function v(e,t=2e4){const r=p();if(!r)return{ok:!1,staff_id:"",messages:[],history_complete:!1,min_msg_ts:null};const n=Date.now()+t;let o=null===e||!Number.isFinite(e);if(!o){for(let i=0;i<24;i+=1){const t=g(r),a=k(t);if(null!==a&&a<=e){o=!0;break}if(Date.now()>=n)break;const s=b();if(!s)break;const u=t.length;if(s.scrollTop=0,!await l(()=>g(r).length>u,2500,250)){await d(800);if(g(r).length>u)continue;let c=!1;try{const t=(document.body&&document.body.innerText)||"";c=t.indexOf("没有更多消息")>=0||t.indexOf("没有更多了")>=0}catch(_){}if(c){o=!0;break}const f=g(r).length;if(s.scrollTop=0,!await l(()=>g(r).length>f,1500,200)&&g(r).length<=f){o=!0;break}}}}const i=g(r);return{ok:!0,staff_id:m(),messages:i.map(S),history_complete:o,min_msg_ts:k(i)}}'
s = s.replace(old_v, new_v, 1)

old_disp = 'if("read_messages"===e.name){const t="number"==typeof e.params.since_ms?e.params.since_ms:null,r=await v(t);return{ok:r.ok,result:{ok:r.ok,staff_id:r.staff_id,messages:r.messages},error:r.ok?"":"读取会话消息失败"}}'
new_disp = 'if("read_messages"===e.name){const t="number"==typeof e.params.since_ms?e.params.since_ms:null,r=await v(t);return{ok:r.ok,result:{ok:r.ok,staff_id:r.staff_id,messages:r.messages,history_complete:r.history_complete,min_msg_ts:r.min_msg_ts},error:r.ok?"":"读取会话消息失败"}}'
assert s.count(old_disp) == 1, f'old_disp count={s.count(old_disp)}'
s = s.replace(old_disp, new_disp, 1)

open(OUT, 'w', encoding='utf-8', newline='').write(s)
print('written', OUT, 'bytes=', len(s.encode('utf-8')), 'md5=', hashlib.md5(s.encode('utf-8')).hexdigest())
