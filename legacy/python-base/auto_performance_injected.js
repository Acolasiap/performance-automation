/* 注入到客服小助手页面——复用客服登录态 + 接收core命令 */
(function () {
  if (window.__AR_PERF_BOOTED__) return;
  window.__AR_PERF_BOOTED__ = true;

  function store() {
    try {
      var app = document.querySelector('#app');
      return app && app.__vue__ ? app.__vue__.$store : null;
    } catch (e) { return null; }
  }

  function collect() {
    var st = store();
    if (!st) return { ok: false, error: 'no-store' };
    var uid = '';
    try {
      uid = String((st.getters && st.getters.user_id) ||
                   (st.state.user && (st.state.user.user_id || st.state.user.id)) || '');
    } catch (e) {}
    var list = ((st.state.receive || {}).list) || [];
    return {
      ok: true, staff_id: uid, url: location.href,
      receiveCount: list.length,
      sample: list.slice(0, 3).map(function (c) {
        return { name: String((c && (c.nickname || c.name)) || '').slice(0, 30) };
      }),
      ts: Date.now()
    };
  }

  function report() {
    fetch('http://127.0.0.1:18700/api/v1/auto/perf-report', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(collect())
    }).catch(function () {});
  }

  // 轮询core命令（页面内发起，走Electron拦截，能打开弹窗）
  async function pollCommand() {
    try {
      var r = await fetch('http://127.0.0.1:18700/api/v1/auto/perf-command?staff=' + encodeURIComponent((collect().staff_id||'')), {cache:'no-store'});
      var d = await r.json();
      if (d && d.cmd === 'dump_buttons') {
        var btns = [];
        document.querySelectorAll('[id^=ar-]').forEach(function(b){
          var id = String(b.id||'');
          if (id !== 'ar-my-auto-run' && id.indexOf('claim') < 0) return;
          var rect = b.getBoundingClientRect();
          btns.push({
            id: id,
            text: String((b.textContent||'').trim()).slice(0,12),
            visible: rect.width>0 && rect.height>0
          });
        });
        await fetch('http://127.0.0.1:18700/api/v1/auto/perf-report', {
          method:'POST', headers:{'Content-Type':'application/json'},
          body: JSON.stringify({dump_buttons:true, buttons:btns, ts:Date.now()})
        }).catch(function(){});
      }
      if (d && d.cmd === 'open_perf_window') {
        // 关键：从页面内请求，走Electron proxy.js拦截 → openPerfWindow
        await fetch('http://localhost:9900/proxy/claim-auto/window', {
          method: 'POST', headers: {'Content-Type':'application/json','X-Zhima-Token': String(window.AR_localToken||'')},
          body: JSON.stringify({action:'open'})
        }).catch(function(){});
        await fetch('http://127.0.0.1:18700/api/v1/auto/perf-command-ack', {
          method:'POST', headers:{'Content-Type':'application/json'},
          body: JSON.stringify({cmd:'open_perf_window', staff:(collect().staff_id||'')})
        }).catch(function(){});
      }
    } catch (e) {}
  }

  setTimeout(report, 3000);
  setInterval(report, 30000);
  setInterval(pollCommand, 2000);  // 每2秒查命令


  // 在「登业绩」面板里动态插入「一键全自动」按钮（不动asar，纯运行时DOM操作）
  function injectAutoButton() {
    try {
      if (window.__AR_AUTO_BTN__) return;
      var panel = document.querySelector('.ar-claim-header') ||
                  (document.getElementById('ar-claim-input') && document.getElementById('ar-claim-input').closest('div'));
      if (!panel) return;
      if (document.getElementById('ar-my-auto-run')) { window.__AR_AUTO_BTN__ = true; return; }
      var btn = document.createElement('button');
      btn.id = 'ar-my-auto-run';
      btn.type = 'button';
      btn.textContent = '一键全自动';
      btn.style.cssText = 'margin-left:auto;margin-right:8px;padding:4px 12px;border:1px solid #16a34a;border-radius:6px;background:#16a34a;color:#fff;font-size:13px;cursor:pointer;white-space:nowrap';
      btn.onclick = function () {
        try {
          var t = 'http://localhost:9900';
          var h = { 'Content-Type': 'application/json', 'X-Zhima-Token': String(window.AR_localToken || '') };
          if (window.AR_toast) window.AR_toast('业绩任务启动中…', 'success');
          fetch(t + '/proxy/claim-auto/window', {method:'POST', headers:h, body:JSON.stringify({action:'open'})})
            .then(function(){ return new Promise(function(r){ setTimeout(r, 6000); }); })
            .then(function(){
              return fetch(t + '/proxy/claim-auto/start', {method:'POST', headers:h, body:JSON.stringify({limit:20,mode:'register'})});
            })
            .then(function(r){ return r.json(); })
            .then(function(d){
              if (window.AR_toast) window.AR_toast(d && d.ok ? '已提交任务，请在弹出的窗口看进度' : ('启动失败:'+((d&&d.error)||'未知')), d&&d.ok?'success':'error');
            })
            .catch(function(e){ if (window.AR_toast) window.AR_toast('失败:'+e.message,'error'); });
        } catch (e) {}
      };
      var header = document.querySelector('.ar-claim-header');
      if (header) header.insertBefore(btn, header.querySelector('.ar-claim-close-btn'));
      else panel.appendChild(btn);
      window.__AR_AUTO_BTN__ = true;
      console.log('[AR_perf] 一键全自动按钮已注入');
    } catch (e) {}
  }
  // 面板是动态创建的，定时检测
  setInterval(injectAutoButton, 1000);

  console.log('[AR_perf] 采集+命令脚本已启动');
})();
