
import os as _self_os, sys as _self_sys
_self_dir = _self_os.path.dirname(_self_os.path.abspath(__file__))
if _self_dir not in _self_sys.path:
    _self_sys.path.insert(0, _self_dir)
from patch_io import env_path# -*- coding: utf-8 -*-
"""前端证据图：自定义收款（订单号 zb 开头）跳过展开订单卡，只截聊天+客户资料。"""
P = env_path('P', r"D:\asar_custom_work\modules\automation.bundle.js")
d = open(P, encoding="utf-8").read()

old = "const o=await re(e,t);return{ok:o.ok,stage:o.stage,error:o.error,panel_device:o.panel_device,anchor_found:!0,anchor_visible:!0,card_expanded:o.card_expanded}"
new = ("const _isCustom=String(e||'').startsWith('zb');"
       "const o=_isCustom?{ok:!0,card_expanded:!1,panel_device:'',stage:'',error:''}:await re(e,t);"
       "return{ok:o.ok,stage:o.stage,error:o.error,panel_device:o.panel_device,anchor_found:!0,anchor_visible:!0,card_expanded:o.card_expanded}"
       "}catch(_e){return{ok:!1,stage:'custom',error:String(_e),panel_device:'',card_expanded:!1}")
# 注意：原 oe 结尾是 `...card_expanded:o.card_expanded}}var ie=...`
# 上面替换需保留 } 闭合函数。原串末尾的 } 是函数闭合，我新增 catch 后需再闭合。
# 重新精确构造：只替换 const o=...return{...} 部分，保留尾部 }
old = "const o=await re(e,t);return{ok:o.ok,stage:o.stage,error:o.error,panel_device:o.panel_device,anchor_found:!0,anchor_visible:!0,card_expanded:o.card_expanded}"
new = ("const _isCustom=String(e||'').startsWith('zb');"
       "const o=_isCustom?{ok:!0,card_expanded:!1,panel_device:'',stage:'',error:''}:await re(e,t);"
       "return{ok:o.ok,stage:o.stage,error:o.error,panel_device:o.panel_device,anchor_found:!0,anchor_visible:!0,card_expanded:o.card_expanded}")
assert d.count(old) == 1, d.count(old)
d = d.replace(old, new)

# 另一个分支：re() 里可能因为 device_no 不匹配去重新登录。custom 时 e=zb 单号，t=device_no 仍传入。
# 由于上面直接跳过 re()，不受影响。

open(P, "w", encoding="utf-8").write(d)
print("前端证据图改造完成，长度", len(d))
