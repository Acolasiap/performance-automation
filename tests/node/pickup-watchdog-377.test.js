// 1.1.377 尾量补漏防看门狗重载 + 重载自动接管 + 实时进度 + 面板假「工作中」修复 · 真实产物代码段 VM 测试
const fs = require('fs');
const vm = require('vm');
const assert = require('assert');

const AUTO_OUT = process.argv[2] || 'D:/upgrade_343/out/automation-377.js';
const PLUGIN_OUT = process.argv[3] || 'D:/upgrade_343/out/plugin-377.js';
const autoSrc = fs.readFileSync(AUTO_OUT, 'utf8');
const pluginSrc = fs.readFileSync(PLUGIN_OUT, 'utf8');

const wm = autoSrc.match(/\/\* __AR_PICKUP_WATCHER_377_START__ \*\/[\s\S]*?\/\* __AR_PICKUP_WATCHER_377_END__ \*\//);
assert(wm, 'watcher 377 markers missing');
const watcherCode = wm[0];

const qStart = autoSrc.indexOf('window.__AR_PICKUP_QUERY__=async function');
assert(qStart > 0);
const qEnd = autoSrc.indexOf(';(function(){', qStart);
assert(qEnd > qStart);
const queryCode = autoSrc.slice(qStart, qEnd);

function makeSharedLS(init) {
  const m = Object.assign({}, init || {});
  return {
    _m: m,
    getItem(k) { return Object.prototype.hasOwnProperty.call(m, k) ? m[k] : null; },
    setItem(k, v) { m[k] = String(v); },
    removeItem(k) { delete m[k]; },
  };
}

function makeWindowCtx(localStorage, opts) {
  opts = opts || {};
  let fakeNow = opts.now || 1798321000000;
  const timers = [];
  let seq = 1;
  class FakeDate extends Date { static now() { return fakeNow; } }

  const windowObj = { localStorage, AR_localToken: 'tok', __diagId: opts.name || 'w' };
  const fetches = [];
  const fetchImpl = opts.fetchImpl || (() => ({ json: async () => ({ ok: true, run_id: 'r_def', picked: 0, candidates: 0 }) }));

  const ctx = {
    window: windowObj, localStorage, document: opts.document || { querySelector: () => null, querySelectorAll: () => [], cookie: 'xkf_userid=12345' },
    location: opts.location || { hash: '#/chat/receive?wechatapp_id=506998&type=2' },
    Date: FakeDate, Math, JSON, Object, Array, String, Number, Boolean, Promise, RegExp, Error, setTimeout: null, clearTimeout: null, setInterval: null, clearInterval: null,
    fetch: (...a) => { fetches.push(a); return Promise.resolve(fetchImpl(...a)); },
  };

  function setT(fn, ms) { const id = seq++; timers.push({ id, at: fakeNow + Math.max(0, Number(ms) || 0), fn, interval: null }); return id; }
  function setI(fn, ms) { const id = seq++; timers.push({ id, at: fakeNow + Math.max(1, Number(ms) || 1), fn, interval: Math.max(1, Number(ms) || 1) }); return id; }
  function clearT(id) { const i = timers.findIndex(t => t.id === id); if (i >= 0) timers.splice(i, 1); }
  ctx.setTimeout = setT; ctx.setInterval = setI; ctx.clearTimeout = clearT; ctx.clearInterval = clearT;

  vm.createContext(ctx);

  async function flush() { for (let i = 0; i < 12; i++) await new Promise(r => setImmediate(r)); }
  async function advance(ms) {
    const target = fakeNow + ms;
    let guard = 0;
    while (fakeNow < target && guard++ < 10000) {
      await flush();
      const pend = timers.filter(t => t.at <= target).sort((a, b) => a.at - b.at);
      if (!pend.length) { fakeNow = target; await flush(); break; }
      const n = pend[0];
      fakeNow = Math.max(fakeNow, n.at);
      timers.splice(timers.indexOf(n), 1);
      if (n.interval) { n.at = fakeNow + n.interval; timers.push(n); }
      n.fn();
      await flush();
    }
    await flush();
  }
  function killContextTimers() { timers.length = 0; } // simulate page reload destroying JS timers

  return { ctx, windowObj, timers, advance, flush, killContextTimers, setNow: v => { fakeNow = v; }, getNow: () => fakeNow, fetches, run: (code) => vm.runInContext(code, ctx) };
}

async function main() {
  // ---- T1: real __AR_PICKUP_QUERY__ loop writes live progress & excludes star list ----
  {
    const ls = makeSharedLS({});
    const pagesData = [
      [{ _source: { openid: 'star1', nickname: 'A' } }, { _source: { openid: 'u1', nickname: '10000001' } }],
      [{ _source: { openid: 'u1', nickname: '10000001' } }, { _source: { openid: 'u2', nickname: '10000002' } }],
      [{ _source: { openid: 'u1', nickname: '10000001' } }],
      [{ _source: { openid: 'u2', nickname: '10000002' } }],
    ];
    let callIdx = 0;
    const comp = {
      appList: [1], quanbu: 'all',
      getSearchParams: async () => {},
      newPageData: { contents: [], list_loading: false, has_more: true },
      getNewVersionData: async function() {
        const batch = pagesData[Math.min(callIdx, pagesData.length - 1)] || [];
        callIdx++;
        // accumulate contents like real component
        this.newPageData.contents = (this.newPageData.contents || []).concat(batch);
      },
    };
    const doc = {
      cookie: 'xkf_userid=12345',
      querySelector: (sel) => {
        if (sel === '#app') return { __vue__: { $store: { getters: { user_id: 'u_self' }, state: { receive: {} } } } };
        if (sel === '.chat_search') return { __vue__: comp };
        return null;
      },
      querySelectorAll: () => [],
    };
    const env = makeWindowCtx(ls, { document: doc, location: { hash: '#/chat/receive' } });
    env.windowObj.__AR_STAR_SET__ = async () => ({ ok: true, ids: ['star1'] });
    env.run(queryCode);
    const p = env.run('window.__AR_PICKUP_QUERY__(null)');
    await env.advance(20000);
    const res = await p;
    const progRaw = ls.getItem('__arPickupLiveProg');
    assert(progRaw, 'live progress must be written to localStorage');
    const prog = JSON.parse(progRaw);
    assert.strictEqual(prog.phase, 'query');
    assert(prog.pages >= 2, 'progress pages advanced: ' + JSON.stringify(prog));
    assert.strictEqual(res.items.length, 2, 'expected 2 non-star candidates u1,u2, got ' + JSON.stringify(res.items));
    assert.strictEqual(res.starOpenids[0], 'star1');
    console.log('[PASS] T1 真实 __AR_PICKUP_QUERY__ 翻页循环实时写 __arPickupLiveProg（页数+候选数）并排除实时星标');
  }

  // ---- T2: busy lock prevents watchdog seeing busy=false even when AR_auto writes false; normal completion releases cleanly ----
  {
    const ls = makeSharedLS();
    const env = makeWindowCtx(ls, { name: 'A' });
    env.run(watcherCode);
    let resolveQ;
    const slowQ = new Promise(r => { resolveQ = r; });
    env.windowObj.__AR_PICKUP_QUERY__ = () => slowQ;

    ls.setItem('__arPickupReq', String(env.getNow()));
    ls.setItem('__arPickupPending', String(env.getNow()));
    env.windowObj.__arPickupTick377();
    assert.strictEqual(env.windowObj.__arPerfStepBusy, true, 'busy must be true at start');

    // simulate AR_auto step finally repeatedly setting false
    for (let i = 0; i < 20; i++) { env.windowObj.__arPerfStepBusy = false; assert.strictEqual(env.windowObj.__arPerfStepBusy, true, 'lock getter must force true while pickup query active'); }
    await env.advance(7000); // keep-alive interval ticks, updates hb & heartbeat
    const j = JSON.parse(ls.getItem('__arPickupJob377'));
    assert(j && j.hb > Number(j.startedAt) && j.hb >= env.getNow() - 3500, 'job heartbeat refreshed: ' + JSON.stringify(j) + ' now=' + env.getNow());
    assert(env.windowObj.__arPerfHeartbeat >= env.getNow() - 3500, 'perfHeartbeat refreshed');

    resolveQ({ items: [{ openid: 'o1' }, { openid: 'o2' }], starOpenids: ['s1'], pages: 4 });
    await env.flush();
    assert.strictEqual(ls.getItem('__arPickupJob377'), null, 'job cleared after completion');
    assert.strictEqual(ls.getItem('__arPickupPending'), null, 'pending cleared after completion');
    assert.strictEqual(env.windowObj.__arPerfStepBusy, false, 'busy restored false after completion');
    assert.strictEqual(Object.getOwnPropertyDescriptor(env.windowObj, '__arPerfStepBusy').writable, true, 'busy property restored writable');
    const res = JSON.parse(ls.getItem('__arPickupResult'));
    assert.strictEqual(res.ok, true);
    assert.strictEqual(res.picked, 0, 'default mock returned picked 0');
    console.log('[PASS] T2 看门狗 busy 属性锁抗 AR_auto finally 改写 + 任务心跳持续刷新 + 正常完成后彻底释放锁');
  }

  // ---- T3: mid-query reload -> second window (fresh JS context, same localStorage) auto-resumes job ----
  {
    const ls = makeSharedLS();
    const A = makeWindowCtx(ls, { name: 'A' });
    A.run(watcherCode);
    A.windowObj.__AR_PICKUP_QUERY__ = () => new Promise(() => {}); // hangs forever (page about to be killed)
    ls.setItem('__arPickupReq', String(A.getNow()));
    A.windowObj.__arPickupTick377();
    assert.strictEqual(JSON.parse(ls.getItem('__arPickupJob377')).attempts, 1);

    // simulate reload: kill A timers and advance clock 22s so A heartbeat goes stale
    A.killContextTimers();
    const now = A.getNow() + 22000;

    const B = makeWindowCtx(ls, { name: 'B', now });
    B.run(watcherCode);
    let bQueryCalls = 0;
    B.windowObj.__AR_PICKUP_QUERY__ = async () => { bQueryCalls++; return { items: [{ openid: 'rec1' }], starOpenids: [], pages: 3 }; };
    B.setNow(now);
    B.windowObj.__arPickupTick377();
    await B.flush();
    const res = JSON.parse(ls.getItem('__arPickupResult'));
    assert.strictEqual(bQueryCalls, 1, 'B should take over orphaned job once');
    assert.strictEqual(res.ok, true);
    assert.strictEqual(ls.getItem('__arPickupJob377'), null, 'job cleaned after recovery');
    assert.strictEqual(B.windowObj.__arPerfStepBusy, false, 'B busy lock released after recovery');
    console.log('[PASS] T3 模拟查询中途页面重载：新窗口 20s 心跳失联后自动接管并完成补漏任务');
  }

  // ---- T4: repeated interruptions >=3 attempts -> fail closed cleanly without hanging or 20-min fake working ----
  {
    const ls = makeSharedLS();
    const t0 = 1798321000000;
    ls.setItem('__arPickupJob377', JSON.stringify({ id: 'pk_x', req: t0, phase: 'query', startedAt: t0, hb: t0 - 30000, owner: 'dead_old_window', attempts: 3 }));
    ls.setItem('__arPickupPending', String(t0));
    const D = makeWindowCtx(ls, { name: 'D', now: t0 });
    D.run(watcherCode);
    let called = 0;
    D.windowObj.__AR_PICKUP_QUERY__ = async () => { called++; return { items: [] }; };
    D.windowObj.__arPickupTick377();
    await D.flush();
    assert.strictEqual(called, 0, 'must not start a 4th query attempt');
    assert.strictEqual(ls.getItem('__arPickupJob377'), null, 'stuck job removed');
    assert.strictEqual(ls.getItem('__arPickupPending'), null, 'pending removed');
    const res = JSON.parse(ls.getItem('__arPickupResult'));
    assert.strictEqual(res.ok, false);
    assert(res.error.includes('多次被中断'), 'clear failure reason: ' + res.error);
    assert.strictEqual(D.windowObj.__arPerfStepBusy, false);
    console.log('[PASS] T4 连续重载达上限（3 次尝试）立即熔断写明确错误结果并清「工作中」标志，绝不无限重载死循环');
  }

  // ---- T5: two concurrent live windows do not duplicate query ----
  {
    const ls = makeSharedLS();
    const A = makeWindowCtx(ls, { name: 'A' });
    A.run(watcherCode);
    A.windowObj.__AR_PICKUP_QUERY__ = () => new Promise(() => {});
    ls.setItem('__arPickupReq', String(A.getNow()));
    A.windowObj.__arPickupTick377();

    const B = makeWindowCtx(ls, { name: 'B', now: A.getNow() + 5000 });
    B.run(watcherCode);
    let bCalls = 0;
    B.windowObj.__AR_PICKUP_QUERY__ = async () => { bCalls++; return { items: [] }; };
    B.windowObj.__arPickupTick377();
    await B.flush();
    assert.strictEqual(bCalls, 0, 'second live window must not duplicate query');
    assert.strictEqual(JSON.parse(ls.getItem('__arPickupJob377')).attempts, 1);
    console.log('[PASS] T5 双窗口同时在线且首个窗口心跳新鲜时，第二窗口不重复执行');
  }

  // ---- T6: plugin _pkPend logic drops false "working" when heartbeat stale even within 20-min old timer ----
  {
    const idx = pluginSrc.indexOf('var _pkPend=false;try{var _pkT=Number(localStorage.getItem(\'__arPickupPending\')');
    assert(idx > 0, '_pkPend snippet present');
    // extract up to first ';if(' or end of line — our NEW_PK_PEND ends with '}catch(_e){}'
    const endM = pluginSrc.slice(idx, idx + 700).indexOf('}catch(_e){}');
    assert(endM > 0);
    const pendExpr = pluginSrc.slice(idx, idx + endM + '}catch(_e){}'.length);

    function evalPend(lsObj) {
      const ctx = { localStorage: lsObj, Date: class extends Date { static now() { return 1798321000000; } } };
      vm.createContext(ctx);
      return vm.runInContext('(function(){' + pendExpr + '; return _pkPend;})()', ctx);
    }
    const now = 1798321000000;
    // fresh job hb -> true
    assert.strictEqual(evalPend(makeSharedLS({ __arPickupPending: String(now - 60000), __arPickupJob377: JSON.stringify({ hb: now - 5000, startedAt: now - 60000 }) })), true);
    // stale job hb (40s old) but __arPickupPending only 5min old (<20min) -> MUST be false (fix phantom 20-min working!)
    assert.strictEqual(evalPend(makeSharedLS({ __arPickupPending: String(now - 300000), __arPickupJob377: JSON.stringify({ hb: now - 40000, startedAt: now - 300000 }) })), false);
    // legacy pending without job record still works within 20min
    assert.strictEqual(evalPend(makeSharedLS({ __arPickupPending: String(now - 60000) })), true);
    console.log('[PASS] T6 plugin「查客户中/工作中」预置判定改为看任务心跳（35s 内新鲜才算），彻底告别 20 分钟假「工作中」');
  }

  console.log('\nALL 6 PICKUP WATCHDOG 377 TEST GROUPS PASSED');
}

const realTimeout = setTimeout;
Promise.race([
  main(),
  new Promise((_, reject) => { realTimeout(() => reject(new Error('TEST WATCHDOG TIMEOUT (hung await)')), 20000); }),
]).then(() => process.exit(0)).catch(e => { console.error(e); process.exit(1); });
