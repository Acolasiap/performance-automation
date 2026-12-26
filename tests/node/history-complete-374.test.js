// 1.1.374 automation.bundle.js read_messages history_complete Node 沙箱测试
// d 与 l 定义在 VM 内部，使用 VM 内的假 setTimeout（同步回调并推进假时钟），零真实等待。
const fs = require('fs');
const vm = require('vm');
const assert = require('assert');

const code = fs.readFileSync('D:/upgrade_343/out/automation-374.js', 'utf8');
const iV = code.indexOf('async function v(e,t=2e4)');
assert(iV >= 0, 'new v function not found');
const iEnd = code.indexOf('function k(e)', iV);
const vSrc = code.slice(iV, iEnd);

const iDisp = code.indexOf('if("read_messages"===e.name)');
const dispEnd = code.indexOf('if("prepare_evidence"===e.name)', iDisp);
const dispSrc = code.slice(iDisp, dispEnd);

function makeSandbox(opts) {
  const store = {messages: opts.messages.slice()};
  let fakeNow = 1700000000000;
  const documentStub = {body: {innerText: opts.bodyText || ''}};

  const box = {
    _top: 100,
    set scrollTop(v) {
      this._top = v;
      if (v === 0 && opts.onScroll) {
        const older = opts.onScroll(store.messages);
        if (Array.isArray(older) && older.length) {
          store.messages = older.concat(store.messages);
        }
      }
    },
    get scrollTop() { return this._top; },
  };

  function fakeSetTimeout(cb, ms) {
    fakeNow += (typeof ms === 'number' ? ms : 0);
    cb();
    return 1;
  }

  const ctx = {
    p: () => ({}),
    g: (r) => store.messages,
    k: (arr) => {
      let t = null;
      for (const m of arr) {
        const ms = Number(m.create_time_msec) || 0;
        if (ms && (t === null || ms < t)) t = ms;
      }
      return t;
    },
    b: () => (opts.noBox ? null : box),
    m: () => '810081292',
    S: (m) => ({MsgId: String(m.MsgId || ''), FromUserName: String(m.FromUserName || ''), content: String(m.content || ''), create_time_msec: Number(m.create_time_msec) || 0, create_time: Math.floor((Number(m.create_time_msec) || 0) / 1000), MsgType: 'text', mine: false}),
    document: documentStub,
    setTimeout: fakeSetTimeout,
    Date: {now: () => fakeNow},
  };
  vm.createContext(ctx);
  vm.runInContext(
    'function d(e){return new Promise(t=>setTimeout(t,e))}\n' +
    'async function l(e,t,r=200){const n=Date.now()+t;for(;;){if(e())return!0;if(Date.now()>=n)return!1;await d(r)}}\n' +
    vSrc + '\nthis.__v = v;',
    ctx
  );
  return {ctx, store, v: ctx.__v};
}

(async () => {
  const DAY = 86400000;
  const since = 1700000000000 - 30 * DAY;
  const now = 1700000000000;

  // 1 初始已覆盖窗口
  {
    const s = makeSandbox({messages: [{create_time_msec: since - DAY, content: 'old'}, {create_time_msec: now, content: 'new'}]});
    const r = await s.v(since);
    assert.strictEqual(r.history_complete, true);
    assert(r.min_msg_ts === since - DAY);
  }
  // 2 多次滚动后覆盖窗口
  {
    let calls = 0;
    const s = makeSandbox({
      messages: [{create_time_msec: now, content: 'recent'}],
      onScroll: (cur) => { calls += 1; return [{create_time_msec: cur[0].create_time_msec - 7 * DAY, content: 'o' + calls}]; },
    });
    const r = await s.v(since);
    assert.strictEqual(r.history_complete, true);
    assert(r.min_msg_ts <= since && calls <= 24);
  }
  // 3 出现「没有更多消息」文本且滚动无新增 -> 到底 complete=true
  {
    const s = makeSandbox({
      messages: [{create_time_msec: now - 5 * DAY, content: 'm'}], bodyText: '聊天记录 没有更多消息了', onScroll: () => [],
    });
    const r = await s.v(since);
    assert.strictEqual(r.history_complete, true);
  }
  // 4 无文本提示但连续滚顶均无增长 -> 确认到底 complete=true
  {
    const s = makeSandbox({messages: [{create_time_msec: now - 10 * DAY, content: 'm'}], bodyText: '聊天记录', onScroll: () => []});
    const r = await s.v(since);
    assert.strictEqual(r.history_complete, true);
  }
  // 5 超大历史：24 次循环用完仍有新增且未达 30 天前 -> complete=false（不判死）
  {
    const s = makeSandbox({
      messages: [{create_time_msec: now - DAY, content: 'm0'}],
      onScroll: (cur) => [{create_time_msec: cur[0].create_time_msec - DAY, content: 'older'}],
    });
    const r = await s.v(since);
    assert.strictEqual(r.history_complete, false, 'scene5 must be incomplete');
    assert(r.min_msg_ts > since);
  }
  // 6 慢加载预算耗尽 -> complete=false（每次 l 轮询真实推进假时钟 250ms，足够次数后超预算）
  {
    const s = makeSandbox({
      messages: [{create_time_msec: now - DAY, content: 'm0'}],
      onScroll: (cur) => [{create_time_msec: cur[0].create_time_msec - 60000, content: 'tiny'}, ], // 只多 1 分钟
    });
    // 传预算 t=4000ms，单次 l 轮询最多推进 2500ms，两次滚动后时间超过预算 break -> incomplete
    const r = await s.v(since, 4000);
    assert.strictEqual(r.history_complete, false, 'scene6 budget exhausted must be incomplete');
  }
  // 7 since_ms=null -> complete=true
  {
    const s = makeSandbox({messages: [{create_time_msec: now, content: 'm'}]});
    const r = await s.v(null);
    assert.strictEqual(r.history_complete, true);
  }
  // 8 动作分派透传 history_complete 与 min_msg_ts
  {
    const fakeV = async () => ({ok: true, staff_id: '1', messages: [{a: 1}], history_complete: false, min_msg_ts: 123});
    const ctx = {v: fakeV};
    vm.createContext(ctx);
    vm.runInContext('this.__d = async function(e){ ' + dispSrc + ' }', ctx);
    const out = await ctx.__d({name: 'read_messages', params: {since_ms: 12345}});
    assert(out && out.ok === true && out.result.history_complete === false && out.result.min_msg_ts === 123);
  }

  console.log('history-complete-374.test.js ALL 8 SCENARIOS PASSED');
  process.exit(0);
})().catch(e => { console.error(e); process.exit(1); });
