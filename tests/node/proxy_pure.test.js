'use strict';
// node --test tests/node/proxy_pure.test.js
// 以 vm 加载 proxy.js（stub electron），只验证纯函数，不建立真实代理。
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

function sourcePath() {
  const candidates = [
    path.join(__dirname, '..', '..', 'src', 'asar', 'build', 'lib', 'proxy.js'),
    'D:/upgrade_343/asar_new/build/lib/proxy.js',
  ];
  for (const p of candidates) if (fs.existsSync(p)) return p;
  throw new Error('proxy.js not found');
}

function loadProxy() {
  const src = fs.readFileSync(sourcePath(), 'utf8');
  const moduleObj = { exports: {} };
  const stubRequire = (id) => {
    if (id === 'electron') return { net: { fetch: async () => ({}) }, session: { defaultSession: {} }, screen: {}, BrowserWindow: function () {} };
    if (id === './state') return {
      state: { mainWindow: null, chatView: null },
      API_PORT: 9900,
      AUTH_SERVER_PORT: 9901,
      LOCAL_API_HOST_PATTERN: /^https?:\/\/localhost:9900/,
      LOCAL_API_TOKEN_HOST_PATTERN: /^https?:\/\/localhost:9900/,
      SCREENSHOT_PATH_PATTERN: /\/proxy\/screenshot/,
      EXEC_POST_PATTERN: /\/proxy\/exec/,
      INPUT_POST_PATTERN: /\/proxy\/input/,
      CLAIM_WINDOW_POST_PATTERN: /\/proxy\/claim-auto\/window/,
      NATIVE_WINDOW_POST_PATTERN: /\/proxy\/native-window/,
      AUTH_HOST_PATTERN: /^https?:\/\/localhost:9901/,
    };
    if (id === './paths') return { isJsonRecord: (v) => v !== null && typeof v === 'object' && !Array.isArray(v), readLocalToken: () => 'tok' };
    if (id === './perf-window') return { getPerfWindow: () => null, openPerfWindow: () => ({ alreadyOpen: false }), closePerfWindow: () => 'none' };
    if (id === './business-activity') return { trackBusinessRequest: (_m, _p, fn) => fn() };
    if (id === './devtools') return { isDevToolsShortcut: () => false, toggleDevToolsFor: () => {} };
    if (id === './logger') return { warn: () => {}, error: () => {}, info: () => {} };
    return require(id);
  };
  const sandbox = {
    module: moduleObj, exports: moduleObj.exports, require: stubRequire,
    Headers, Response, URL, setTimeout, clearTimeout, console, process,
  };
  vm.runInNewContext(src + '\n;module.exports.__pure = { measurePanel, execTimeoutMs, resolveShellTarget, forwardHeaders, withTimeout };', sandbox, { filename: 'proxy.js' });
  return moduleObj.exports;
}

function fakeImage(width, height, ink = 0) {
  const bytes = Buffer.alloc(width * height * 4, 255);
  if (ink > 0) {
    const count = Math.floor(width * height * ink);
    for (let i = 0; i < count; i++) {
      bytes[i * 4] = 0; bytes[i * 4 + 1] = 0; bytes[i * 4 + 2] = 0;
    }
  }
  return {
    getSize: () => ({ width, height }),
    crop: () => ({ getBitmap: () => bytes }),
  };
}

test('panelBoxExpression 返回可执行表达式且含 iframe 主机', () => {
  const p = loadProxy();
  const expr = p.panelBoxExpression();
  assert.equal(typeof expr, 'string');
  assert.match(expr, /xzmkf\.andwifi\.com/);
});

test('measurePanel 按视口缩放裁剪并判空白', () => {
  const p = loadProxy();
  const box = { x: 100, y: 50, width: 200, height: 100, viewportWidth: 1000, viewportHeight: 500 };
  const blank = p.__pure.measurePanel(fakeImage(1000, 500, 0), box);
  assert.equal(blank.blank, true);
  assert.equal(blank.width, 200);
  assert.equal(blank.height, 100);
  const inked = p.__pure.measurePanel(fakeImage(1000, 500, 0.5), box);
  assert.equal(inked.blank, false);
  assert.ok(inked.ink > 0);
  assert.equal(p.__pure.measurePanel(fakeImage(1000, 500, 0), { ...box, width: 10 }), null);
});

test('execTimeoutMs 限幅 1s~120s', () => {
  const p = loadProxy();
  assert.equal(p.__pure.execTimeoutMs(undefined), 20000);
  assert.equal(p.__pure.execTimeoutMs(0), 1000);
  assert.equal(p.__pure.execTimeoutMs(999999), 120000);
  assert.equal(p.__pure.execTimeoutMs(5000), 5000);
});

test('resolveShellTarget 未知目标与窗口缺失返回 error', () => {
  const p = loadProxy();
  assert.match(p.__pure.resolveShellTarget('bogus').error, /未知目标/);
  assert.match(p.__pure.resolveShellTarget('perf').error, /未打开/);
  assert.match(p.__pure.resolveShellTarget('chat').error, /不存在/);
});

test('forwardHeaders 对本地 API 删除 CORS 头并注入 token', () => {
  const p = loadProxy();
  const h = p.__pure.forwardHeaders(new Headers({ origin: 'http://evil', 'X-Test': '1' }), 'http://localhost:9900/api/x', 'TOK123');
  assert.equal(h.has('origin'), false);
  assert.equal(h.get('X-Test'), '1');
  assert.equal(h.get('X-Zhima-Token'), 'TOK123');
  const h2 = p.__pure.forwardHeaders(new Headers({ origin: 'http://ok' }), 'https://example.com', 'TOK123');
  assert.equal(h2.get('origin'), 'http://ok');
  assert.equal(h2.has('X-Zhima-Token'), false);
});

test('withTimeout 正常与超时', async () => {
  const p = loadProxy();
  assert.equal(await p.__pure.withTimeout(Promise.resolve(42), 1000), 42);
  await assert.rejects(() => p.__pure.withTimeout(new Promise(() => {}), 20), /执行超时/);
});
