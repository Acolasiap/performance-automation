// 1.1.368 bundle 离线测试：从构建后的 automation.bundle.js 切出真实 q / D 代码在 vm 中执行
const fs = require('fs');
const vm = require('vm');
const assert = require('assert');

const bundlePath = process.env.BUNDLE_368 || 'D:/upgrade_343/asar_new/modules/automation.bundle.js';
const s = fs.readFileSync(bundlePath, 'utf8');

// ---- 切出 D 类 ----
const dStart = s.indexOf('var D=class{');
const dEnd = s.indexOf(',F="xzmkf.andwifi.com"', dStart);
assert(dStart > 0 && dEnd > dStart, 'D class slice not found');
const dCode = s.slice(dStart, dEnd) + '; D';

// ---- 切出 q 函数 ----
const qStart = s.indexOf('async function q(e,t){');
const qEnd = s.indexOf('var R=["completed","stopped","failed"]', qStart);
assert(qStart > 0 && qEnd > qStart, 'q slice not found');
const qCode = s.slice(qStart, qEnd);

function makeSandbox({ lsInit = 'working', screenX = -20000, statusRun = null } = {}) {
  const storeMap = { __arAutoState: lsInit };
  const localStorage = {
    getItem(k) { return Object.prototype.hasOwnProperty.call(storeMap, k) ? storeMap[k] : null; },
    setItem(k, v) { storeMap[k] = String(v); },
    removeItem(k) { delete storeMap[k]; },
  };
  let timers = [];
  let timerSeq = 1;
  const nowVal = { t: 1000000 };
  let nowOffset = 0;
  const setTimeoutFake = (fn, ms) => {
    const id = timerSeq++;
    timers.push({ id, fn, at: nowVal.t + nowOffset + (ms || 0), delay: ms || 0 });
    return id;
  };
  const clearTimeoutFake = (id) => { timers = timers.filter(t => t.id !== id); };

  const fetchCalls = [];
  const fetchFake = async (url, opts) => {
    fetchCalls.push({ url: String(url), opts: opts || null });
    if (String(url).endsWith('/status')) {
      return { json: async () => ({ ok: true, run: statusRun }) };
    }
    if (String(url).endsWith('/start')) {
      return { json: async () => ({ ok: true }) };
    }
    return { json: async () => ({ ok: true }) };
  };

  const sandbox = {
    console,
    window: { screenX, AR_localToken: 'tok' },
    localStorage,
    fetch: fetchFake,
    setTimeout: setTimeoutFake,
    clearTimeout: clearTimeoutFake,
    Date: { now: () => nowVal.t + nowOffset },
    Promise,
  };
  sandbox.window.setTimeout = setTimeoutFake;
  sandbox.window.clearTimeout = clearTimeoutFake;
  vm.createContext(sandbox);

  async function advance(ms) {
    const step = 100;
    for (let t = 0; t < ms; t += step) {
      nowOffset += step;
      const due = timers.filter(x => x.at <= nowVal.t + nowOffset).sort((a, b) => a.at - b.at);
      for (const x of due) {
        timers = timers.filter(y => y.id !== x.id);
        x.fn();
      }
      await new Promise(r => setImmediate(r));
    }
  }

  return { sandbox, localStorage, storeMap, advance, fetchCalls, timers: () => timers.slice() };
}

async function testDriverD() {
  // 1. completed 且 collected<=20（含 0 和 5）：绝不写 paused，必须自动续跑
  for (const col of [0, 5]) {
    const env = makeSandbox({ lsInit: 'working' });
    const D = vm.runInContext("var R=['completed','stopped','failed'];\n"+dCode, env.sandbox);
    const drv = new D({ base: 'http://localhost:9900', token: '' }, async () => ({}), () => {});
    drv.stopped = false;
    drv.noteRunStatus({ run: { run_id: 'r1', mode: 'register', status: 'completed', stats: { collected: col } } });
    assert.strictEqual(env.storeMap.__arAutoState, 'working', `collected=${col} must keep working`);
    assert.notStrictEqual(env.sandbox.window.__arAutoContinueOff, true, 'must not set __arAutoContinueOff');
    const d = drv.idleDelay({ run: { run_id: 'r1', mode: 'register', status: 'completed', stats: { collected: col } } });
    assert(d <= 20000 && d > 0, 'idleDelay should keep fast loop');
    await env.advance(col === 0 ? 46000 : 21000);
    const starts = env.fetchCalls.filter(c => c.url.endsWith('/start'));
    assert.strictEqual(starts.length, 1, `collected=${col} should trigger exactly 1 start, got ${starts.length}`);
    assert(starts[0].opts.body.includes('"mode":"register"'));
  }

  // 2. 连续空轮退避（45s -> 90s -> 180s），永不写 paused
  {
    const env = makeSandbox({ lsInit: 'working' });
    const D = vm.runInContext("var R=['completed','stopped','failed'];\n"+dCode, env.sandbox);
    const drv = new D({ base: 'http://localhost:9900', token: '' }, async () => ({}), () => {});
    drv.stopped = false;
    for (let i = 1; i <= 5; i++) {
      const n = drv.idleDelay({ run: { run_id: 'r' + i, mode: 'register', status: 'completed', stats: { collected: 0 } } });
      assert.strictEqual(env.storeMap.__arAutoState, 'working');
      await env.advance(40000);
      // 45s/90s/180s 周期中，首次 45s 内不一定触发，但只要推进对应周期最终会触发 start
      await env.advance(150000);
      env.sandbox.window.__arLastAutoStart = 0; // 清 20s 防抖以测试周期本身
    }
    assert.strictEqual(env.storeMap.__arAutoState, 'working', 'never paused after repeated empty rounds');
  }

  // 3. failed：noteRunStatus 不写 paused，idleDelay 退避后自动重开
  {
    const env = makeSandbox({ lsInit: 'working' });
    const D = vm.runInContext("var R=['completed','stopped','failed'];\n"+dCode, env.sandbox);
    const drv = new D({ base: 'http://localhost:9900', token: '' }, async () => ({}), () => {});
    drv.stopped = false;
    drv.noteRunStatus({ run: { run_id: 'rf', mode: 'register', status: 'failed', stats: { collected: 0 } } });
    assert.strictEqual(env.storeMap.__arAutoState, 'working', 'failed must not write paused');
    drv.idleDelay({ run: { run_id: 'rf', mode: 'register', status: 'failed', stats: { collected: 0 } } });
    await env.advance(59000);
    assert.strictEqual(env.fetchCalls.filter(c => c.url.endsWith('/start')).length, 0, 'fail backoff is 60s');
    await env.advance(2000);
    assert.strictEqual(env.fetchCalls.filter(c => c.url.endsWith('/start')).length, 1, '60s later auto restart after fail');
  }

  // 4. 手动停止 stopped / ls=paused：写 paused，绝不自动拉起
  {
    const env = makeSandbox({ lsInit: 'working' });
    const D = vm.runInContext("var R=['completed','stopped','failed'];\n"+dCode, env.sandbox);
    const drv = new D({ base: 'http://localhost:9900', token: '' }, async () => ({}), () => {});
    drv.stopped = false;
    // 先挂一个待触发的 completed timer，再手动 stopped，必须被清掉
    drv.idleDelay({ run: { run_id: 'r1', mode: 'register', status: 'completed', stats: { collected: 10 } } });
    drv.noteRunStatus({ run: { run_id: 'r1', mode: 'register', status: 'stopped', stats: { collected: 10 } } });
    assert.strictEqual(env.storeMap.__arAutoState, 'paused', 'stopped must write paused');
    drv.idleDelay({ run: { run_id: 'r1', mode: 'register', status: 'stopped', stats: { collected: 10 } } });
    await env.advance(400000);
    assert.strictEqual(env.fetchCalls.filter(c => c.url.endsWith('/start')).length, 0, 'manual stopped must never auto start');

    // ls 已是 paused 时，即使看到 completed/failed 也不调度
    drv.idleDelay({ run: { run_id: 'r2', mode: 'register', status: 'failed', stats: {} } });
    await env.advance(400000);
    assert.strictEqual(env.fetchCalls.filter(c => c.url.endsWith('/start')).length, 0);
  }

  // 5. 尾量补漏 recheck 跑完：ls=working 接回主轮；ls=paused 不接
  {
    const envW = makeSandbox({ lsInit: 'working' });
    const D1 = vm.runInContext("var R=['completed','stopped','failed'];\n"+dCode, envW.sandbox);
    const d1 = new D1({ base: 'http://localhost:9900', token: '' }, async () => ({}), () => {});
    d1.stopped = false;
    d1.noteRunStatus({ run: { run_id: 'rc', mode: 'recheck', status: 'completed', stats: { collected: 0 } } });
    assert.strictEqual(envW.storeMap.__arAutoState, 'working', 'recheck running/completed must not clobber working');
    d1.idleDelay({ run: { run_id: 'rc', mode: 'recheck', status: 'completed', stats: {} } });
    await envW.advance(21000);
    assert.strictEqual(envW.fetchCalls.filter(c => c.url.endsWith('/start')).length, 1, 'recheck finished should resume register when working');

    const envP = makeSandbox({ lsInit: 'paused' });
    const D2 = vm.runInContext("var R=['completed','stopped','failed'];\n"+dCode, envP.sandbox);
    const d2 = new D2({ base: 'http://localhost:9900', token: '' }, async () => ({}), () => {});
    d2.stopped = false;
    d2.noteRunStatus({ run: { run_id: 'rc2', mode: 'recheck', status: 'completed', stats: {} } });
    d2.idleDelay({ run: { run_id: 'rc2', mode: 'recheck', status: 'completed', stats: {} } });
    await envP.advance(300000);
    assert.strictEqual(envP.fetchCalls.filter(c => c.url.endsWith('/start')).length, 0, 'paused user must stay paused even after recheck');
  }

  // 6. 触发 timer 时若已有其他 running run（例如手动已启动），不重复 start
  {
    const env = makeSandbox({ lsInit: 'working', statusRun: { status: 'running', mode: 'recheck' } });
    const D = vm.runInContext("var R=['completed','stopped','failed'];\n"+dCode, env.sandbox);
    const drv = new D({ base: 'http://localhost:9900', token: '' }, async () => ({}), () => {});
    drv.stopped = false;
    drv.idleDelay({ run: { run_id: 'r1', mode: 'register', status: 'completed', stats: { collected: 30 } } });
    await env.advance(25000);
    assert.strictEqual(env.fetchCalls.filter(c => c.url.endsWith('/start')).length, 0, 'skip start when another run is running');
  }
}

async function testCollectQ() {
  // q 在页面 hash 不在聊天页、tab 初始不存在时，会先切回聊天 hash 再继续，不立刻抛“未找到星标筛选入口”
  const loc = { hash: '#/chat/history?wechatapp_id=506998' };
  let tabsVisible = false;
  const fakeTab = {
    textContent: '星标',
    click() { store.state.receive.lable = '星标'; },
    getBoundingClientRect() { return { x: 0, y: 0, width: 40, height: 20 }; },
    dispatchEvent() {},
  };
  const store = {
    state: { receive: { lable: '全部', receiveIsLoading: false, list: [{ openid: 'u1', last_chat_time_ms: 0 }], starDateFilter: null } },
    commit() {},
    async dispatch() { store.state.receive.receiveIsLoading = false; },
  };
  const sandbox = {
    console,
    window: {},
    location: loc,
    localStorage: { setItem() {}, removeItem() {} },
    document: {
      querySelector(sel) {
        if (sel === '#app') return { __vue__: { $store: store } };
        if (sel === '.list-filter-tabs .list-filter-tab') return tabsVisible ? fakeTab : null;
        if (sel === '.receive-list-box .__panel') return null;
        return null;
      },
      querySelectorAll(sel) {
        if (sel === '.list-filter-tabs .list-filter-tab' || sel === '.list-filter-tab') return tabsVisible ? [fakeTab] : [];
        return [];
      },
    },
    d: async () => {
      // 模拟 hash 切到聊天页后 2 个 tick 渲染出 tab
      if (loc.hash.indexOf('/chat/receive') >= 0) tabsVisible = true;
    },
    l: async (fn) => !!fn(),
    p: () => store,
    N: () => (tabsVisible ? fakeTab : null),
    u: '星标',
    w: (st) => st.state.receive.list,
    T: async () => false,
    C: (r) => ({ openid: r.openid, app_id: '506998', last_chat_time_ms: 0 }),
    A: (r) => r.openid + '::506998',
  };
  vm.createContext(sandbox);
  vm.runInContext(qCode + '; this.__q = q;', sandbox);
  const res = await sandbox.__q(100, []);
  assert(loc.hash.includes('/chat/receive'), 'q must switch location.hash back to chat view');
  assert(res && Array.isArray(res.items), 'q must return items without throwing');
}

(async () => {
  await testDriverD();
  await testCollectQ();
  console.log('ALL bundle 368 node tests PASSED');
})().catch(e => { console.error(e); process.exit(1); });
