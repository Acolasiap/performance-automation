# -*- coding: utf-8 -*-
"""1.1.368 plugin.bundle.js：
1) 面板手动暂停按钮在确认后先写 __arAutoState='paused'（立即使看门狗与 bundle 续跑退避停下，无需等 noteRunStatus）。
2) 面板启动业绩按钮先写 __arAutoState='working'（明确开启总开关）。
3) 末尾追加主窗口自愈看门狗 IIFE（随热更下发，不依赖 asar build/lib 更新）：
   - 仅在主窗口 chatView 运行（screenX >= -10000 且 host 含 xiaokefu.com.cn），防 perfWindow 内重复跑。
   - 每 45s（首次延迟 25s）：通过 fetch('http://localhost:9900/proxy/claim-auto/window', {action:'open'})
     走 Electron session protocol 拦截调主进程 openPerfWindow()（幂等，已开返回 already_open=true 不重载）。
     若刚新建窗口（already_open=false），本轮先 return 给足注入与初始化时间。
   - 主轮自续：仅当 localStorage.__arAutoState === 'working' 时生效；'paused' 永不拉起。
     查询 /proxy/claim-auto/status，无 running run 且距上次看门狗 start 超过 60s 时，二次复核 __arAutoState==='working' 后 POST start register。
"""
import os
import sys
import shutil
import hashlib
import subprocess

BUNDLE = r'D:/upgrade_343/asar_new/modules/plugin.bundle.js'

STOP_OLD = "if(!window.confirm('确认暂停'+nm+'？已处理的结果会保留。'))return;"
STOP_NEW = STOP_OLD + "try{localStorage.setItem('__arAutoState','paused');window.__arManualPauseAt=Date.now()}catch(_){}"

START_OLD = 'g.AR_toast("业绩任务启动中…","success");fetch(t+"/proxy/claim-auto/window",'
START_NEW = 'g.AR_toast("业绩任务启动中…","success");try{localStorage.setItem("__arAutoState","working")}catch(_){}fetch(t+"/proxy/claim-auto/window",'

WATCHDOG = r"""
;(function(){
  if(window.__arMainGuardV368)return;
  try{if(window.screenX<-10000)return}catch(_){return}
  try{if(!location.hostname||location.hostname.indexOf('xiaokefu.com.cn')<0)return}catch(_){return}
  window.__arMainGuardV368=true;
  var BASE='http://localhost:9900';
  var busy=false,lastStartAt=0,lastOpenAt=0;
  function hdrs(){return{'Content-Type':'application/json','X-Zhima-Token':String(window.AR_localToken||'')}}
  async function post(p,b){var r=await fetch(BASE+p,{method:'POST',headers:hdrs(),body:JSON.stringify(b||{})});return await r.json()}
  async function get(p){var r=await fetch(BASE+p,{headers:hdrs()});return await r.json()}
  async function tick(){
    if(busy)return;busy=true;
    try{
      var ls='';try{ls=localStorage.getItem('__arAutoState')||''}catch(_){}
      if(ls==='working'||ls==='idle'||ls===''){
        try{
          var w=await post('/proxy/claim-auto/window',{action:'open'});
          if(w&&w.already_open===false){lastOpenAt=Date.now();return}
        }catch(_){}
      }
      if(ls!=='working')return;
      var st=await get('/proxy/claim-auto/status');
      var run=st&&st.run;
      if(run&&run.status==='running')return;
      if(Date.now()-lastStartAt<60000)return;
      try{if((localStorage.getItem('__arAutoState')||'')!=='working')return}catch(_){return}
      lastStartAt=Date.now();
      await post('/proxy/claim-auto/start',{limit:0,mode:'register'});
    }catch(_){}finally{busy=false}
  }
  setTimeout(function(){tick();setInterval(tick,45000)},25000);
})();
"""


def main():
    raw = open(BUNDLE, 'rb').read()
    bak = BUNDLE + '.bak-before-368'
    if not os.path.exists(bak):
        shutil.copy2(BUNDLE, bak)
    s = raw.decode('utf-8')
    if '__arMainGuardV368' in s:
        print('already patched plugin 368, skip')
        return
    for label, old in [('STOP_OLD', STOP_OLD), ('START_OLD', START_OLD)]:
        assert s.count(old) == 1, f'{label} count={s.count(old)}'
    s = s.replace(STOP_OLD, STOP_NEW, 1).replace(START_OLD, START_NEW, 1)
    if not s.endswith('\n'):
        s += '\n'
    s += WATCHDOG
    tmp = r'D:/upgrade_343/_check_368_plugin.js'
    open(tmp, 'w', encoding='utf-8').write(s)
    r = subprocess.run(['node', '--check', tmp], capture_output=True, text=True)
    assert r.returncode == 0, 'node syntax failed: ' + r.stderr
    os.remove(tmp)
    out = s.encode('utf-8')
    open(BUNDLE, 'wb').write(out)
    print('plugin 368 written', BUNDLE, len(out), 'md5', hashlib.md5(out).hexdigest())


if __name__ == '__main__':
    main()
