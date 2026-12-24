'use strict';
// node --test tests/node/perf-recovery.test.js
// 以 vm + 可控计时器加载 perf-window.js / proxy.js，验证 1.1.353 崩溃自愈与定时回收。
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

function source(name) {
  const candidates = [
    path.join(__dirname, '..', '..', 'src', 'asar', 'build', 'lib', name),
    'D:/upgrade_343/asar_new/build/lib/' + name,
  ];
  for (const p of candidates) if (fs.existsSync(p)) return fs.readFileSync(p, 'utf8');
  throw new Error(name + ' not found');
}

function harness() {
  const timeouts = [];
  const intervals = [];
  let seq = 0;
  const state = { perfWindow: null, mainWindow: null, chatView: null };
  const logs = [];
  const windows = [];
  class FakeWindow {
    constructor(opts) {
      this.opts = opts;
      this.id = ++seq;
      this.destroyed = false;
      this.crashed = false;
      this.hidden = false;
      this.opacity = 1;
      this.handlers = {};
      this.wcHandlers = {};
      this.heartbeat = Date.now();
      this.busy = false;
      this.reloads = 0;
      this.wc = {
        on: (ev, fn) => { this.wcHandlers[ev] = fn; },
        setWindowOpenHandler: () => {},
        isDestroyed: () => this.destroyed,
        isCrashed: () => this.crashed,
        executeJavaScript: async () => JSON.stringify({ hb: this.heartbeat, busy: this.busy }),
        reload: () => { this.reloads++; this.heartbeat = Date.now(); },
      };
      this.webContents = this.wc;
      windows.push(this);
    }
    on(ev, fn) { this.handlers[ev] = fn; }
    isDestroyed() { return this.destroyed; }
    isVisible() { return !this.hidden; }
    isMinimized() { return false; }
    showInactive() { this.hidden = false; }
    hide() { this.hidden = true; }
    setSkipTaskbar() {}
    setPosition() {}
    getOpacity() { return this.opacity; }
    setOpacity(v) { this.opacity = v; }
    moveTop() {}
    blur() {}
    loadURL() {}
    close() { if (this.handlers.close) this.handlers.close({ preventDefault() {} }); else this.destroy(); }
    destroy() { this.destroyed = true; if (this.handlers.closed) this.handlers.closed(); }
  }
  const fakeSetTimeout = (fn, ms) => { timeouts.push({ fn, ms }); return timeouts.length; };
  const fakeSetInterval = (fn, ms) => { intervals.push({ fn, ms }); return intervals.length; };
  const fakeClearInterval = () => {};
  const stubRequire = (id) => {
    if (id === 'electron') return { BrowserWindow: FakeWindow, screen: { getPrimaryDisplay: () => ({ workArea: { x: 0, y: 0, width: 1920, height: 1080 } }) } };
    if (id === './inject') return { injectAutomationBundle: () => Promise.resolve() };
    if (id === './devtools') return { isDevToolsShortcut: () => false, toggleDevToolsFor: () => {} };
    if (id === './state') return { state, CHAT_URL: 'https://im.xiaokefu.com.cn/message/chat/' };
    if (id === './logger') return { info: (m) => logs.push('info:' + m), warn: (m) => logs.push('warn:' + m), error: (m) => logs.push('error:' + m) };
    return require(id);
  };
  const moduleObj = { exports: {} };
  const sandbox = {
    module: moduleObj, exports: moduleObj.exports, require: stubRequire,
    process: { platform: 'win32', env: {} },
    setTimeout: fakeSetTimeout, clearTimeout: () => {}, setInterval: fakeSetInterval, clearInterval: fakeClearInterval,
    Date, JSON, Math, Boolean, String, Number, WeakSet, Promise,
  };
  vm.runInNewContext(source('perf-window.js'), sandbox, { filename: 'perf-window.js' });
  return {
    api: moduleObj.exports, state, windows, logs, timeouts, intervals,
    runTimeouts() { const list = timeouts.splice(0); for (const t of list) t.fn(); },
    runIntervals() { const list = intervals.slice(); for (const t of list) t.fn(); },
  };
}

test('getPerfWindow 在渲染进程 isCrashed 时返回 null 并清理 state', () => {
  const h = harness();
  h.api.openPerfWindow();
  const win = h.state.perfWindow;
  assert.ok(win);
  win.crashed = true;
  assert.equal(h.api.getPerfWindow(), null);
  assert.equal(h.state.perfWindow, null);
});

test('render-process-gone 触发防抖重建（3s 后销毁旧窗口并新建）', () => {
  const h = harness();
  h.api.openPerfWindow();
  const old = h.state.perfWindow;
  old.wcHandlers['render-process-gone']({}, { reason: 'oom', exitCode: -536870904 });
  assert.equal(h.timeouts.length, 1);
  assert.equal(h.timeouts[0].ms, 3000);
  h.runTimeouts();
  assert.equal(old.destroyed, true);
  assert.ok(h.state.perfWindow);
  assert.notEqual(h.state.perfWindow.id, old.id);
  assert.equal(h.api.perfWindowDiagnostics().recoverCount, 1);
});

test('崩溃次数超过上限后暂停自动重建（防崩溃风暴）', () => {
  const h = harness();
  h.api.openPerfWindow();
  for (let i = 0; i < 7; i++) {
    const win = h.state.perfWindow;
    win.wcHandlers['render-process-gone']({}, { reason: 'oom' });
    h.runTimeouts();
  }
  assert.equal(h.api.perfWindowDiagnostics().recoverCount, 5);
  assert.ok(h.logs.some(l => l.includes('暂停自动重建')));
});

test('perfWatchTick：心跳超时且非 busy 时安全 reload', async () => {
  const h = harness();
  h.api.openPerfWindow();
  const win = h.state.perfWindow;
  win.heartbeat = Date.now() - 130000;
  win.busy = false;
  await h.api.perfWindowDiagnostics; // no-op await
  // 直接调用 watch tick：通过 intervals 定时器回调触发
  const tick = h.intervals.find(i => i.ms === 60000);
  assert.ok(tick);
  await tick.fn();
  await new Promise(r => setTimeout(r, 20));
  assert.equal(win.reloads, 1);
});

test('perfWatchTick：busy 时定时回收不 reload', async () => {
  const h = harness();
  h.api.openPerfWindow();
  const win = h.state.perfWindow;
  win.heartbeat = Date.now() - 130000;
  win.busy = true;
  await h.api.perfWatchTick ? null : null;
  const tick = h.intervals.find(i => i.ms === 60000);
  await tick.fn();
  assert.equal(win.reloads, 0);
});

test('proxy.js 支持 recover / diagnostics 分支', async () => {
  const src = source('proxy.js');
  const moduleObj = { exports: {} };
  let recovered = 0;
  const stubRequire = (id) => {
    if (id === './perf-window') return {
      getPerfWindow: () => null, openPerfWindow: () => ({ alreadyOpen: false }),
      closePerfWindow: () => 'closed', recoverPerfWindow: () => { recovered++; return { alreadyOpen: false }; },
      perfWindowDiagnostics: () => ({ open: false, recoverCount: recovered }),
    };
    if (id === './state') return {
      state: { mainWindow: null, chatView: null }, API_PORT: 9900, AUTH_SERVER_PORT: 9901,
      LOCAL_API_HOST_PATTERN: /^https?:\/\/localhost:9900/, LOCAL_API_TOKEN_HOST_PATTERN: /^https?:\/\/localhost:9900/,
      SCREENSHOT_PATH_PATTERN: /x/, EXEC_POST_PATTERN: /x/, INPUT_POST_PATTERN: /x/,
      CLAIM_WINDOW_POST_PATTERN: /x/, NATIVE_WINDOW_POST_PATTERN: /x/, AUTH_HOST_PATTERN: /x/,
    };
    if (id === './paths') return { isJsonRecord: (v) => v && typeof v === 'object' && !Array.isArray(v), readLocalToken: () => 'tok' };
    if (id === './business-activity') return { trackBusinessRequest: (_m, _p, fn) => fn() };
    if (id === './devtools') return { isDevToolsShortcut: () => false, toggleDevToolsFor: () => {} };
    if (id === './logger') return { warn: () => {}, error: () => {}, info: () => {} };
    if (id === 'electron') return { net: { fetch: async () => ({ status: 200, json: async () => ({ ok: true, mode: 'electron', action: 'recover' }) }) }, session: {}, screen: {}, BrowserWindow: function () {} };
    return require(id);
  };
  const sb = { module: moduleObj, exports: moduleObj.exports, require: stubRequire, Headers, Response, URL, setTimeout, clearTimeout, console, process };
  vm.runInNewContext(src, sb, { filename: 'proxy.js' });
  const res = await moduleObj.exports.claimAutoWindowResponse('http://localhost:9900/proxy/claim-auto/window', '{}');
  const body = await res.json();
  assert.equal(body.ok, true);
  assert.equal(body.recovered, true);
  assert.equal(recovered, 1);
});
