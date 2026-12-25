# -*- coding: utf-8 -*-
"""1.1.358 #2: 尾量补漏查询排除当前本月星标集合。
- q() 采集完本月星标后，把星标 openid 写 localStorage `__arStarIds`（TTL 6h）
- __AR_PICKUP_QUERY__ 读取该集合加入 exSet，候选剔除星标客户
"""
import hashlib, json, shutil, time

ap = r'D:/upgrade_343/asar_new/modules/automation.bundle.js'
pp = r'D:/upgrade_343/asar_new/modules/plugin.bundle.js'
man_p = r'D:/upgrade_343/asar_new/build/plugin-integrity.json'

s = open(ap, encoding='utf-8').read()
shutil.copy2(ap, ap + '.bak-before-358')

anchor1 = "\n try{window.__arStarCache=null;localStorage.removeItem('__arStarCache')}catch(_){}\n"
assert s.count(anchor1) == 1, ('anchor1', s.count(anchor1))
ins1 = anchor1 + (" try{var _sid=[];for(var _si=0;_si<i.length;_si++){_sid.push(String((i[_si]||{}).openid||''))}"
                  "window.__arStarIds={at:Date.now(),ids:_sid};"
                  "try{localStorage.setItem('__arStarIds',JSON.stringify(window.__arStarIds))}catch(_se){}}catch(_se){}\n")
s = s.replace(anchor1, ins1, 1)

anchor2 = "  var exSet=null;if(excludeOpenids&&excludeOpenids.length){exSet={};for(var q0=0;q0<excludeOpenids.length;q0++)exSet[excludeOpenids[q0]]=1}\n"
assert s.count(anchor2) == 1, ('anchor2', s.count(anchor2))
ins2 = anchor2 + ("  try{var _sj=JSON.parse(localStorage.getItem('__arStarIds')||'null');"
                  "if(_sj&&Array.isArray(_sj.ids)&&Date.now()-Number(_sj.at||0)<21600000){exSet=exSet||{};"
                  "for(var _sk=0;_sk<_sj.ids.length;_sk++){var _sv=String(_sj.ids[_sk]||'');"
                  "if(_sv){exSet[_sv]=1;if(_sv.indexOf('.')>0)exSet[_sv.split('.')[0]]=1}}}}catch(_se){}\n")
s = s.replace(anchor2, ins2, 1)

open(ap, 'w', encoding='utf-8').write(s)

man = json.load(open(man_p))
man['plugin.bundle.js'] = hashlib.sha256(open(pp, 'rb').read()).hexdigest()
man['automation.bundle.js'] = hashlib.sha256(open(ap, 'rb').read()).hexdigest()
json.dump(man, open(man_p, 'w'), separators=(',', ':'))
print('bundle patched; automation sha256', man['automation.bundle.js'][:16], 'size', len(s))
