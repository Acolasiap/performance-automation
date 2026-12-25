const http = require('http');
function get(url){return new Promise((res,rej)=>{http.get(url,r=>{let b='';r.on('data',d=>b+=d);r.on('end',()=>res(b));}).on('error',rej);});}
function ev(wsUrl, expr, timeout=360000){
  return new Promise(resolve=>{
    let done=false; const ws=new WebSocket(wsUrl);
    const fin=v=>{if(!done){done=true;try{ws.close();}catch(e){} resolve(v);}};
    setTimeout(()=>fin('TIMEOUT'), timeout);
    ws.onopen=()=>ws.send(JSON.stringify({id:1,method:'Runtime.evaluate',params:{expression:expr,returnByValue:true,awaitPromise:true}}));
    ws.onmessage=e=>{const m=JSON.parse(e.data); if(m.id===1) fin((((m.result||{}).result)||{}).value || JSON.stringify(m).slice(0,500));};
    ws.onerror=()=>fin('WS_ERR');
  });
}
const JS = `(async () => {
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  const st = () => { const a=document.querySelector('#app'); const v=a&&a.__vue__; return v&&v.$store||null; };
  for (let i=0;i<40 && !st();i++) await sleep(500);
  const s = st();
  if (!s) return JSON.stringify({ok:false, error:'store not ready'});
  const tab = [...document.querySelectorAll('.list-filter-tabs .list-filter-tab')].find(e => (e.textContent||'').trim().startsWith('星标'));
  if (!tab) return JSON.stringify({ok:false, error:'no star tab', lable: s.state.receive.lable});
  if (s.state.receive.lable !== '星标') tab.click();
  for (let i=0;i<30 && s.state.receive.lable !== '星标'; i++) await sleep(300);
  const now = new Date();
  const fmt = d => d.getFullYear()+'-'+String(d.getMonth()+1).padStart(2,'0')+'-'+String(d.getDate()).padStart(2,'0');
  const m0 = new Date(now.getFullYear(), now.getMonth(), 1);
  try {
    s.commit('SET_RECEIVE_STAR_DATE', {type:'custom', range:[fmt(m0), fmt(now)]});
    await s.dispatch('GetReceiveList', {page:1});
  } catch (e) {}
  for (let i=0;i<60;i++){ if (!s.state.receive.receiveIsLoading) break; await sleep(300); }
  await sleep(800);
  const seen = {};
  const collect = () => (s.state.receive.list||[]).forEach(x => { if (x && x.openid) seen[String(x.openid)] = 1; });
  collect();
  let growth = 0, rounds = 0;
  const panel = document.querySelector('.receive-list-box .__panel') || document.querySelector('.__panel');
  for (; rounds < 30 && growth < 3; rounds++) {
    const before = Object.keys(seen).length;
    if (panel) { panel.scrollTop = panel.scrollHeight; panel.dispatchEvent(new WheelEvent('wheel',{deltaY:900,bubbles:true,cancelable:true})); }
    for (let k=0;k<20;k++){ await sleep(250); collect(); if (Object.keys(seen).length > before) break; }
    collect();
    growth = Object.keys(seen).length > before ? 0 : growth + 1;
  }
  return JSON.stringify({ok:true, lable:s.state.receive.lable, total:s.state.receive.all_totals, star_total:s.state.receive.star_total_num, rounds, count:Object.keys(seen).length, ids:Object.keys(seen)});
})()`;
(async()=>{
  const ts=JSON.parse(await get('http://127.0.0.1:9222/json/list'));
  const perf=ts.find(x=>x.type==='page' && x.id.startsWith('42BD627A')) || ts.filter(x=>x.type==='page' && (x.url||'').includes('xiaokefu')).find(x=>x.title.includes('客服 - '));
  if(!perf){console.log('NO PERF PAGE');return;}
  console.log('PERF', perf.id.slice(0,8), perf.title);
  const r = await ev(perf.webSocketDebuggerUrl, JS);
  require('fs').writeFileSync('C:/tmp/star_ids.json', String(r));
  try { const o=JSON.parse(String(r)); console.log('ok', o.ok, 'lable', o.lable, 'total', o.total, 'rounds', o.rounds, 'count', o.count, o.error||''); } catch(e) { console.log(String(r).slice(0,300)); }
})();
