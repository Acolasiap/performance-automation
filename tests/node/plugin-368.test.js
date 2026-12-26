// 1.1.368 plugin 看门狗与手动暂停/启动按钮标记测试
const fs = require('fs');
const vm = require('vm');
const assert = require('assert');

const s = fs.readFileSync('D:/upgrade_343/asar_new/modules/plugin.bundle.js', 'utf8');
assert(s.includes("__arAutoState','paused'") || s.includes('__arAutoState\',\'paused\''), 'stop button must write paused');
const stopIdx = s.indexOf("fetch('http://localhost:9900/proxy/claim-auto/stop'");
const lsBeforeStop = s.slice(Math.max(0, stopIdx - 350), stopIdx);
assert(lsBeforeStop.includes("localStorage.setItem('__arAutoState','paused')"), 'paused must be set BEFORE fetch /stop');

const wdStart = s.lastIndexOf(';(function(){\n  if(window.__arMainGuardV368)return;');
assert(wdStart > 0, 'watchdog IIFE not found');
const wdCode = s.slice(wdStart);

async function runWatchdogCase({ ls, alreadyOpen, statusRun, screenX = 0 }) {
  const storeMap = ls === null ? {} : { __arAutoState: ls };
  const calls = [];
  const timers = [];
  const sandbox = {
    console,
    location: { hostname: 'im.xiaokefu.com.cn' },
    localStorage: {
      getItem(k) { return Object.prototype.hasOwnProperty.call(storeMap, k) ? storeMap[k] : null; },
      setItem(k, v) { storeMap[k] = String(v); },
    },
    window: { screenX },
    setTimeout: (fn, ms) => { timers.push({ type: 'timeout', fn, ms }); return timers.length; },
    setInterval: (fn, ms) => { timers.push({ type: 'interval', fn, ms }); return timers.length; },
    fetch: async (url, opts) => {
      const body = opts && opts.body ? JSON.parse(opts.body) : null;
      calls.push({ url, body });
      if (url.endsWith('/window')) {
        return { json: async () => ({ ok: true, opened: true, already_open: alreadyOpen }) };
      }
      if (url.endsWith('/status')) {
        return { json: async () => ({ ok: true, run: statusRun }) };
      }
      return { json: async () => ({ ok: true }) };
    },
  };
  vm.createContext(sandbox);
  vm.runInContext(wdCode, sandbox);
  // perfWindow 不应注册任何定时器
  if (screenX < -10000) {
    assert.strictEqual(timers.length, 0, 'perfWindow must not start watchdog timer');
    return { calls, storeMap };
  }
  assert.strictEqual(timers.length, 1, 'main window must register initial timer');
  assert.strictEqual(timers[0].ms, 25000);
  await timers[0].fn(); // 触发首轮 tick
  await new Promise(r => setImmediate(r));
  await new Promise(r => setImmediate(r));
  return { calls, storeMap };
}

(async () => {
  // 1. perfWindow 内不跑看门狗
  {
    const r = await runWatchdogCase({ ls: 'working', alreadyOpen: true, statusRun: null, screenX: -20000 });
    assert.strictEqual(r.calls.length, 0);
  }
  // 2. ls=working 且窗口已在、无 running run -> start register
  {
    const r = await runWatchdogCase({ ls: 'working', alreadyOpen: true, statusRun: null });
    const starts = r.calls.filter(c => c.url.endsWith('/start'));
    assert.strictEqual(starts.length, 1, 'working + idle should start');
    assert.strictEqual(starts[0].body.mode, 'register');
  }
  // 3. ls=working 但窗口刚打开(already_open=false) -> 先不开跑，下轮再启动
  {
    const r = await runWatchdogCase({ ls: 'working', alreadyOpen: false, statusRun: null });
    assert.strictEqual(r.calls.filter(c => c.url.endsWith('/start')).length, 0, 'just opened window should wait one tick');
    assert.strictEqual(r.calls.filter(c => c.url.endsWith('/window')).length, 1);
  }
  // 4. ls=paused 永不 start；且不强行开窗
  {
    const r = await runWatchdogCase({ ls: 'paused', alreadyOpen: true, statusRun: null });
    assert.strictEqual(r.calls.filter(c => c.url.endsWith('/start')).length, 0, 'paused must never auto start');
  }
  // 5. ls=working 但已有 running run -> 不重复 start
  {
    const r = await runWatchdogCase({ ls: 'working', alreadyOpen: true, statusRun: { status: 'running', mode: 'recheck' } });
    assert.strictEqual(r.calls.filter(c => c.url.endsWith('/start')).length, 0);
  }
  console.log('ALL plugin 368 node tests PASSED');
})().catch(e => { console.error(e); process.exit(1); });
