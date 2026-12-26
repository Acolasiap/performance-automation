'use strict';
const fs = require('fs');
const vm = require('vm');
const assert = require('assert');

const MOD = 'D:/upgrade_343/asar_new/modules';
const pSrc = fs.readFileSync(`${MOD}/plugin.bundle.js`, 'utf8');
const bSrc = fs.readFileSync(`${MOD}/automation.bundle.js`, 'utf8');

// Extract real code blocks
const rStart = pSrc.indexOf('window.__AR_TS_REFRESH__=function(){');
const rEnd = pSrc.indexOf("bindPause('auto');bindPause('leak');");
assert(rStart > 0 && rEnd > rStart, 'plugin refresh/bindPause block not found');
let pBlock = pSrc.slice(rStart, rEnd);
assert(pBlock.includes('if(which===\'auto\')'), '372 bindPause not in extracted block');
pBlock = pBlock.replace(/var set=function/, 'this.__setFn=window.__setFn||null;var set=function'); // harmless no-op safeguard

const iStart = bSrc.indexOf('idleDelay(e){');
const iEnd = bSrc.indexOf('describeFailure(e,t){');
assert(iStart > 0 && iEnd > iStart, 'bundle idleDelay/noteRunStatus block not found');
const bBlock = bSrc.slice(iStart, iEnd);

const guardStart = pSrc.lastIndexOf('(function(){', pSrc.indexOf('__arMainGuardV368'));
const guardEnd = pSrc.indexOf('})();', guardStart) + 5;
const guardCode = pSrc.slice(guardStart, guardEnd);
assert(guardCode.includes('__arMainGuardV368'), 'watchdog code not extracted');

function makeWorld(runRef) {
  const store = {};
  const timers = [];
  let timerSeq = 1;
  const nowObj = { t: 1000000 };
  const localStorage = {
    getItem: (k) => (k in store ? store[k] : null),
    setItem: (k, v) => { store[k] = String(v); },
    removeItem: (k) => { delete store[k]; },
  };
  const els = {};
  function mkEl(id) {
    if (!els[id]) els[id] = { id, textContent: '', style: {}, onclick: null, color: '', background: '' };
    return els[id];
  }
  const fetchCalls = [];
  const toasts = [];
  const windowObj = {
    screenX: 0,
    __AR_TS_RUNMODE__: '',
    __AR_TS_SOURCE__: '',
    AR_toast: (m, kind) => { toasts.push({ m, kind }); },
    confirm: () => { throw new Error('confirm MUST NOT be called by auto pause'); },
    localStorage,
  };
  const documentObj = {
    getElementById: (id) => mkEl(id),
    querySelectorAll: () => [],
  };
  const fetchMock = (url, opts) => {
    fetchCalls.push({ url: String(url), method: (opts && opts.method) || 'GET', body: opts && opts.body });
    if (String(url).includes('/proxy/claim-auto/status')) {
      return Promise.resolve({ json: () => Promise.resolve(runRef.body || { run: null }) });
    }
    if (String(url).includes('/proxy/claim-auto/stop')) {
      // emulate pyrt stop: run becomes stopped
      if (runRef.body && runRef.body.run) runRef.body.run.status = 'stopped';
      return Promise.resolve({ json: () => Promise.resolve({ ok: true }) });
    }
    if (String(url).includes('/proxy/claim-auto/start')) {
      return Promise.resolve({ json: () => Promise.resolve({ ok: true }) });
    }
    if (String(url).includes('/proxy/claim-auto/window')) {
      return Promise.resolve({ json: () => Promise.resolve({ ok: true, already_open: true }) });
    }
    return Promise.resolve({ json: () => Promise.resolve({ ok: true }) });
  };
  const setTimeoutFake = (fn, ms) => {
    const id = timerSeq++;
    timers.push({ id, fn, at: nowObj.t + (ms || 0), interval: 0 });
    return id;
  };
  const setIntervalFake = (fn, ms) => {
    const id = timerSeq++;
    timers.push({ id, fn, at: nowObj.t + (ms || 0), interval: ms || 0 });
    return id;
  };
  const clearTimerFake = (id) => {
    for (let i = timers.length - 1; i >= 0; i--) if (timers[i].id === id) timers.splice(i, 1);
  };
  const locationObj = { hostname: 'xiaokefu.com.cn', hash: '#/chat/receive' };

  class FakeDate extends Date {
    constructor(...args) { if (args.length === 0) super(nowObj.t); else super(...args); }
    static now() { return nowObj.t; }
  }
  const sandbox = {
    window: windowObj, localStorage, document: documentObj, fetch: fetchMock,
    location: locationObj, setTimeout: setTimeoutFake, setInterval: setIntervalFake, clearTimeout: clearTimerFake,
    clearInterval: clearTimerFake, Promise, Date: FakeDate, console,
    R: ['completed', 'stopped', 'failed'],
  };
  sandbox.globalThis = sandbox;
  // expose setTimeout/clearTimeout also on window for code paths using window.setTimeout? (code uses bare identifiers)
  vm.createContext(sandbox);

  // run plugin refresh + bindPause
  vm.runInContext(pBlock, sandbox);

  // run bundle idleDelay/noteRunStatus as class D methods
  const dFactory = vm.runInContext(
    `var R=['completed','stopped','failed'];\nclass D { constructor(){ this.stopped=false; this.lastRunStatus=''; this.log=function(){}; }\n${bBlock}\n}\n; D`,
    sandbox
  );

  async function advance(ms) {
    const end = nowObj.t + ms;
    while (true) {
      const due = timers.filter(t => t.at <= end).sort((a, b) => a.at - b.at)[0];
      if (!due) break;
      nowObj.t = due.at;
      if (due.interval) due.at += due.interval;
      else clearTimerFake(due.id);
      try { due.fn(); } catch (e) { throw e; }
      await new Promise(r => setImmediate(r));
    }
    nowObj.t = end;
    await new Promise(r => setImmediate(r));
  }

  return { sandbox, windowObj, localStorage, els, mkEl, fetchCalls, toasts, advance, D: dFactory };
}

(async () => {
  // === 场景 1：批间空档（completed、__AR_TS_RUNMODE__=''）点暂停立即生效、不调 confirm、调 /stop ===
  {
    const runRef = { body: { run: { run_id: 'r_gap', mode: 'register', status: 'completed', stats: {} }, recent_runs: [] } };
    const w = makeWorld(runRef);
    w.localStorage.setItem('__arAutoState', 'working');
    await w.sandbox.window.__AR_TS_REFRESH__();
    await w.advance(50);
    assert.strictEqual(w.windowObj.__AR_TS_RUNMODE__, '', 'gap must produce empty RUNMODE like before');
    assert.strictEqual(w.mkEl('ar-ts-auto-state').textContent, '巡检待命', 'gap should show 巡检待命, got: ' + w.mkEl('ar-ts-auto-state').textContent);

    // pre-bind via eval of bindPause? Note: pBlock included bindPause definition & bindPause calls? rEnd excluded bindPause('auto') call!
    // run bindPause('auto') explicitly:
    vm.runInContext("bindPause('auto'); bindPause('pickup');", w.sandbox);
    const pauseBtn = w.mkEl('ar-ts-auto-pause');
    assert.strictEqual(typeof pauseBtn.onclick, 'function', 'pause button onclick not bound');
    pauseBtn.onclick({ stopPropagation() {} });

    assert.strictEqual(w.localStorage.getItem('__arAutoState'), 'paused', 'must write paused synchronously');
    assert(w.windowObj.__arManualPauseAt, 'manualPauseAt must be set');
    assert.strictEqual(w.mkEl('ar-ts-auto-state').textContent, '已暂停', 'must show 已暂停 immediately');
    await w.advance(50);
    assert(w.fetchCalls.some(c => c.url.includes('/proxy/claim-auto/stop') && c.method === 'POST'), 'must POST /stop');
  }

  // === 场景 2：暂停后隐藏窗轮询到 running/completed/stopped 并推进 200 秒，绝不回写 working 或拉起 start ===
  {
    const runRef = { body: { run: { run_id: 'r1', mode: 'register', status: 'running', stats: { collected: 5 } }, recent_runs: [] } };
    const w = makeWorld(runRef);
    w.localStorage.setItem('__arAutoState', 'paused');
    w.sandbox.window.__arAutoContinueOff = true;
    vm.runInContext(guardCode, w.sandbox);  // start watchdog too

    const drv = new w.D();
    for (const st of ['running', 'completed', 'stopped', 'running', 'running']) {
      drv.noteRunStatus({ run: { run_id: 'r1', status: st, mode: 'register' } });
      drv.idleDelay({ run: { run_id: 'r1', status: st, mode: 'register', stats: {} } });
      assert.strictEqual(w.localStorage.getItem('__arAutoState'), 'paused', `noteRunStatus/idleDelay overwrote paused on ${st}`);
    }
    await w.advance(200000);
    assert.strictEqual(w.localStorage.getItem('__arAutoState'), 'paused', 'paused must survive 200s of polls & watchdog');
    assert(!w.fetchCalls.some(c => c.url.includes('/proxy/claim-auto/start')), 'start must NEVER be called while paused');
    assert(!w.sandbox.window.__arAutoContinueTimer, 'continue timer must be falsy (none scheduled)');
  }

  // === 场景 3：非手动原因 stopped（ls='working'）仍保持 369 自愈退避续跑，不被误改成永久暂停 ===
  {
    const runRef = { body: { run: { run_id: 'r3', mode: 'register', status: 'stopped', stats: {} }, recent_runs: [] } };
    const w = makeWorld(runRef);
    w.localStorage.setItem('__arAutoState', 'working');
    const drv = new w.D();
    drv.noteRunStatus({ run: { run_id: 'r3', status: 'stopped', mode: 'register' } });
    drv.idleDelay({ run: { run_id: 'r3', status: 'stopped', mode: 'register', stats: {} } });
    assert.strictEqual(w.localStorage.getItem('__arAutoState'), 'working', 'non-manual stopped must keep working intent');
    await w.advance(60000);
    assert(w.fetchCalls.some(c => c.url.includes('/proxy/claim-auto/start')), 'auto recovery start should fire for non-manual stopped');
  }

  // === 场景 4：恢复启动闭环 —— 点启动写 working 后，面板恢复工作/待命且不再显示已暂停 ===
  {
    const runRef = { body: { run: { run_id: 'r4', mode: 'register', status: 'completed', stats: {} }, recent_runs: [] } };
    const w = makeWorld(runRef);
    w.localStorage.setItem('__arAutoState', 'paused');
    vm.runInContext("bindPause('auto');", w.sandbox);
    await w.sandbox.window.__AR_TS_REFRESH__();
    await w.advance(20);
    assert.strictEqual(w.mkEl('ar-ts-auto-state').textContent, '已暂停');

    // simulate clicking main start button logic (writes working)
    w.localStorage.setItem('__arAutoState', 'working');
    const drv = new w.D();
    drv.noteRunStatus({ run: { run_id: 'r4', status: 'running', mode: 'register' } });
    runRef.body.run = { run_id: 'r5', mode: 'register', status: 'running', stats: {} };
    await w.sandbox.window.__AR_TS_REFRESH__();
    await w.advance(20);
    assert.strictEqual(w.localStorage.getItem('__arAutoState'), 'working');
    assert.strictEqual(w.mkEl('ar-ts-auto-state').textContent, '工作中', 'should show 工作中 when running');
  }

  // === 场景 5：pickup/leak 按钮原拦截逻辑不被改动 ===
  {
    const runRef = { body: { run: null, recent_runs: [] } };
    const w = makeWorld(runRef);
    w.localStorage.setItem('__arAutoState', 'working');
    vm.runInContext("bindPause('pickup');", w.sandbox);
    w.sandbox.window.__AR_TS_RUNMODE__ = '';
    w.mkEl('ar-ts-pickup-pause').onclick({ stopPropagation() {} });
    assert.strictEqual(w.localStorage.getItem('__arAutoState'), 'working', 'pickup pause button must keep original behavior');
    assert(w.toasts.some(t => String(t.m).includes('尾量补漏未在工作')));
  }

  console.log('ALL pause-372 sandbox tests PASSED (5 scenarios: gap pause, poll-race immunity + watchdog, non-manual recovery, resume loop, pickup isolation)');
})().catch(e => { console.error('TEST FAILED:', e); process.exit(1); });
