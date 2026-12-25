# -*- coding: utf-8 -*-
"""前端注入：新增「自定义订单」按钮，调用 /proxy/claim-auto/leak 带 source=custom。"""
import os as _self_os, sys as _self_sys
_self_dir = _self_os.path.dirname(_self_os.path.abspath(__file__))
if _self_dir not in _self_sys.path:
    _self_sys.path.insert(0, _self_dir)
import os
from patch_io import env_path

P = env_path('P', r"D:\asar_custom_work\modules\plugin.bundle.js")
d = open(P, encoding="utf-8").read()

# 1) 函数支持 source 参数
a = 'AR_showClaimAutoLeak=function(){var t="http://localhost:9900"'
b = 'AR_showClaimAutoLeak=function(source){var t="http://localhost:9900"'
assert d.count(a) == 1, d.count(a)
d = d.replace(a, b)

# 2) body 带 source
a = 'body:JSON.stringify({limit:200})}).then(function(r){return r.json()}).then(function(d){g.AR_toast(d&&d.ok?"捡漏已发起"'
b = 'body:JSON.stringify({limit:200,source:source||"commission"})}).then(function(r){return r.json()}).then(function(d){g.AR_toast(d&&d.ok?"捡漏已发起"'
assert d.count(a) == 1, d.count(a)
d = d.replace(a, b)

# 3) 在「开始捡漏」按钮后插入「自定义订单」按钮
a = 'b.onclick=function(e){e.stopPropagation();e.preventDefault();if(!window.confirm("开始捡漏会真实登记业绩（不可撤销）。确认继续？"))return;g.AR_showClaimAutoLeak()};src.insertAdjacentElement("afterend",b)},1500)})();'
b = ('b.onclick=function(e){e.stopPropagation();e.preventDefault();if(!window.confirm("开始捡漏会真实登记业绩（不可撤销）。确认继续？"))return;g.AR_showClaimAutoLeak()};src.insertAdjacentElement("afterend",b);'
     'if(!document.getElementById("ar-claim-custom")){'
     'var c=src.cloneNode(true);c.id="ar-claim-custom";c.textContent="自定义订单";'
     'c.title="从奇成自定义收款列表发起一轮捡漏（写业绩，不可撤销）";'
     'c.style.cssText=src.style.cssText;c.style.background="#ea580c";c.style.borderColor="#ea580c";'
     'c.onclick=function(e){e.stopPropagation();e.preventDefault();'
     'if(!window.confirm("自定义订单会真实登记业绩（不可撤销）。确认继续？"))return;'
     'g.AR_showClaimAutoLeak("custom")};b.insertAdjacentElement("afterend",c)}'
     '},1500)})();')
assert d.count(a) == 1, d.count(a)
d = d.replace(a, b)

open(P, "w", encoding="utf-8").write(d)
print("前端改造完成，文件大小", len(d))
