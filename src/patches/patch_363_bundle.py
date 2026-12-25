# -*- coding: utf-8 -*-
"""1.1.363 bundle 修复出图锚点定位与 ge 静默窗口（要求 bundle 已含 361 __arRowMeta 与 ge DOM 同步）。"""
import sys
sys.path.insert(0, r'D:/2026-12-04-23-31-49')
from patch_io import env_path, write_output

BUNDLE = env_path('BUNDLE_363', r'D:/upgrade_343/asar_new/modules/automation.bundle.js')


def main():
    s = open(BUNDLE, encoding='utf-8').read()
    assert '__arRowMeta(' in s, 'requires bundle with __arRowMeta'

    old_ge_cond = 'const a=await l(()=>{if(!st)return!1;const c=st.state.chat,f=c&&c.friend,ms=c&&c.messages;if(!f||!f.openid||!Array.isArray(ms)||ms.length===0)return!1;if(exp){if(String(f.openid)!==exp)return!1}else if(String(f.openid)===prev&&friendMutAt===0)return!1;if(ms===prevMsgs&&String(f.openid)===prev&&friendMutAt===0)return!1;if(document.querySelectorAll("[msg-id]").length!==ms.length)return!1;return!0},6e3,100);'
    new_ge_cond = 'let okStreak=0;const a=await l(()=>{if(!st)return!1;const c=st.state.chat,f=c&&c.friend,ms=c&&c.messages;if(!f||!f.openid||!Array.isArray(ms)||ms.length===0){okStreak=0;return!1}if(exp){if(String(f.openid)!==exp){okStreak=0;return!1}}else if(String(f.openid)===prev&&friendMutAt===0){okStreak=0;return!1}if(ms===prevMsgs&&String(f.openid)===prev&&friendMutAt===0){okStreak=0;return!1}if(document.querySelectorAll("[msg-id]").length!==ms.length){okStreak=0;return!1}okStreak+=1;return okStreak>=3},7e3,100);'
    assert s.count(old_ge_cond) == 1, ('ge cond', s.count(old_ge_cond))
    s = s.replace(old_ge_cond, new_ge_cond, 1)

    start_marker = 'async function oe(e,t,r){const n=await async function(e){'
    end_marker = 'if(!n.found)return{ok:!1,stage:"anchor"'
    i0 = s.find(start_marker)
    i1 = s.find(end_marker, i0)
    assert i0 > 0 and i1 > i0, ('oe markers', i0, i1)

    inner_body = (
        'let t=0,stale=0,prevSig="";'
        'const all=()=>Array.from(document.querySelectorAll("[msg-id]"));'
        'const sig=()=>{const a=all();return a.length?(a[0].getAttribute("msg-id")||"")+"|"+(a[a.length-1].getAttribute("msg-id")||"")+"|"+a.length:""};'
        'let r=ne(e);'
        'for(;!r&&t<10;){'
        'const n=b();if(!n)break;'
        'const sg=sig();if(sg&&sg===prevSig){stale+=1;if(stale>=2)break}else stale=0;'
        'prevSig=sg;n.scrollTop=0;t+=1;'
        'await l(()=>{if(ne(e))return!0;const g=sig();return g&&g!==sg},2200,120);'
        'r=ne(e);'
        '}'
        'if(!r)return{found:!1,visible:!1,rounds:t};'
        'const n=b();if(!n)return{found:!0,visible:!1,rounds:t};'
        'for(let e=0;e<3;e+=1){const e=r.getBoundingClientRect(),t=n.getBoundingClientRect(),o=e.top-t.top-.4*n.clientHeight;if(Math.abs(o)<2)break;n.scrollTop+=o,await d(60)}'
        'return{found:!0,visible:await l(()=>{const e=r.getBoundingClientRect(),t=n.getBoundingClientRect();return e.bottom>t.top&&e.top<t.bottom},2e3,100),rounds:t}'
    )
    out = s[:i0] + 'async function oe(e,t,r){const n=await async function(e){' + inner_body + '}(r);' + s[i1:]
    assert out.count('async function oe(e,t,r){') == 1 and 'okStreak>=3' in out
    write_output(BUNDLE, out.encode('utf-8'))
    print('bundle 363 written len', len(out))


if __name__ == '__main__':
    main()
