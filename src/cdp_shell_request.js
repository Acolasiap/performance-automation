'use strict';
// 通过客服页 CDP 发起 localhost:9900 请求，命中 Electron shell 的 installLocalApiProxy。
// 用法: node cdp_shell_request.js '<json body for /proxy/claim-auto/window>'
const http = require('http');
const fs = require('fs');
const BODY = process.argv[2] || '{"action":"open"}';
const TOKEN = fs.readFileSync('D:/upgrade_343/cdp_token.txt', 'utf8').trim();
http.get('http://127.0.0.1:9222/json/list', r => {
  let d = ''; r.on('data', c => d += c); r.on('end', () => {
    const p = JSON.parse(d).find(x => x.type === 'page' && x.url.includes('im.xiaokefu.com.cn'));
    if (!p) { console.log('NO_PAGE'); process.exit(1); }
    const ws = new WebSocket(p.webSocketDebuggerUrl);
    const t = setTimeout(() => { console.log('TIMEOUT'); process.exit(2); }, 20000);
    ws.onopen = () => {
      const expr = `(async()=>{try{const r=await fetch('http://localhost:9900/proxy/claim-auto/window',{method:'POST',headers:{'Content-Type':'application/json','X-Zhima-Token':${JSON.stringify(TOKEN)}},body:${JSON.stringify(BODY)}});return 'HTTP '+r.status+' '+(await r.text()).slice(0,300)}catch(e){return 'ERR '+String(e)}})()`;
      ws.onmessage = e => {
        const m = JSON.parse(e.data);
        if (m.id === 1) {
          console.log(m.result && m.result.result && m.result.result.value || 'UNKNOWN');
          clearTimeout(t); ws.close(); process.exit(0);
        }
      };
      ws.send(JSON.stringify({ id: 1, method: 'Runtime.evaluate', params: { expression: expr, awaitPromise: true, returnByValue: true } }));
    };
    ws.onerror = e => { console.log('WS_ERR', e.message); clearTimeout(t); process.exit(3); };
  });
});
