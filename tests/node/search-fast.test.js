'use strict';
// 1.1.360 we()/ge() 去盲等与防读错会话离线单测（vm 沙箱，不连真实页面）
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('fs');
const vm = require('vm');

const BUNDLE = process.env.KFP_BUNDLE_360 || 'D:/upgrade_343/asar_new/modules/automation.bundle.js';
const src = fs.readFileSync(BUNDLE, 'utf8');

function extract(src, startMarker, endMarker) {
  const a = src.indexOf(startMarker);
  const b = src.indexOf(endMarker, a);
  if (a < 0 || b < 0) throw new Error('marker not found: ' + startMarker);
  return src.slice(a, b);
}

const fnCode = extract(src, 'function __arStore(){', 'function __findChatContent(){') + '\n' + extract(src, 'async function __weLegacy(e){', 'function ye(e,t){');

function makeSandbox(opts) {
  const state = {
    history: { list: opts.histList || [] },
    receive: { list: opts.recvList || [], receiveIsLoading: false, receiveRequestId: 1 },
    chat: {
      friend: opts.friend || { openid: 'prev-openid', wechatapp_id: 506998 },
      messages: opts.messages || [{ openid: 'prev-openid' }],
      friendInfoLoad: true,
    },
  };
  const subs = [];
  const store = {
    state,
    subscribe(fn) { subs.push(fn); return () => { const i = subs.indexOf(fn); if (i >= 0) subs.splice(i, 1); }; },
    emit(type) { for (const f of subs.slice()) f({ type }); },
  };
  const rows = opts.domRows || [];
  const els = rows.map((name, idx) => ({ __text: name, __idx: idx }));
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

  const sb = {
    console,
    Date,
    Math,
    Promise,
    Array,
    String,
    Number,
    Object,
    Boolean,
    RegExp,
    JSON,
    document: {
      querySelector: (s) => (s === '#app' ? { __vue__: { $store: store } } : { tagName: 'INPUT' }),
      querySelectorAll: (s) => {
        if (s === '[msg-id]') {
          const n = opts.domCount !== undefined ? opts.domCount : (state.chat.messages || []).length;
          return Array.from({ length: n }, () => ({}));
        }
        return [];
      },
    },
    se: { viewReady: true, rowsSignature: opts.signature || null },
    me: () => ({ __input: true }),
    fe: () => ({ __text: '搜访客' }),
    le: () => ({}),
    pe: () => ({}),
    de: (e) => e.__text,
    ue: (e) => ({ x: e.__idx + 1, y: e.__idx + 10 }),
    z: async (x, y) => { if (sb.__onClick) sb.__onClick(x, y); },
    J: async () => {},
    V: async () => {},
    d: (ms) => sleep(Math.min(ms, 30)),
    l: async (fn, timeout, step) => {
      const end = Date.now() + Math.min(timeout, 200);
      for (;;) {
        if (fn()) return true;
        if (Date.now() >= end) return false;
        await sleep(Math.min(step || 50, 20));
      }
    },
    ce: 100,
    _e: (arr) => arr.join(','),
  };
  // he() 返回最新行 DOM 列表（允许测试中动态替换 opts.domRows）
  sb.he = () => (opts.domRows || []).map((name, idx) => ({ __text: name, __idx: idx }));
  vm.createContext(sb);
  vm.runInContext(fnCode + '\n;globalThis.__we=__weLegacy;globalThis.__ge=__geLegacy;', sb);
  return { sb, store, state, subs };
}

test('we: 已有基线签名且 0 结果时不再白等 8s（<1s 返回空）', async () => {
  const opts = { signature: '上一行客户A', domRows: ['上一行客户A'] };
  const { sb } = makeSandbox(opts);
  // 回车后 200ms 变成 0 行（签名从非空变 ''）
  setTimeout(() => { opts.domRows = []; }, 150);
  const t0 = Date.now();
  const r = await sb.__we('123456');
  const cost = Date.now() - t0;
  assert.equal(r.ok, true);
  assert.deepEqual(r.rows, []);
  assert.ok(cost < 1000, 'cost should be <1000ms, got ' + cost);
});

test('we: 首次搜索 0 行，SET_HISTORYLIST 触发即返回且附带 openid', async () => {
  const opts = { signature: null, domRows: [] };
  const ctx = makeSandbox(opts);
  setTimeout(() => {
    ctx.state.history.list = [{ name: '设备 123', openid: 'wmOID_1.506998', wechatapp_id: 506998 }];
    ctx.sb_he || 0;
    opts.domRows = ['设备 123'];
    ctx.store.emit('SET_HISTORYLIST');
  }, 120);
  const t0 = Date.now();
  const r = await ctx.sb.__we('123');
  const cost = Date.now() - t0;
  assert.equal(r.rows.length, 1);
  assert.equal(r.rows[0].openid, 'wmOID_1.506998');
  assert.ok(cost < 1000, 'cost=' + cost);
  assert.equal(ctx.subs.length, 0, 'subscribe 必须注销，不能泄漏');
});

test('ge: friend.openid 命中目标且消息属于该会话时返回 ok', async () => {
  const opts = {
    domRows: ['客户A'],
    histList: [{ name: '客户A', openid: 'OID_A.506998', wechatapp_id: 506998 }],
    friend: { openid: 'prev-openid' },
    messages: [{ openid: 'prev-openid' }],
  };
  const { sb, state } = makeSandbox(opts);
  // 点击后切到目标会话
  sb.__onClick = () => {
    setTimeout(() => {
      state.chat.friend = { openid: 'OID_A.506998', name: '客户A', wechatapp_id: 506998 };
      state.chat.messages = [{ openid: 'OID_A.506998', MsgId: 'm1' }];
    }, 80);
  };
  const r = await sb.__ge(0, '客户A');
  assert.equal(r.ok, true);
  assert.equal(r.friend_openid, 'OID_A.506998');
});

test('ge: 停留在上一人会话/残留消息不误判成功（返回 ok:false）', async () => {
  const opts = {
    domRows: ['客户B'],
    histList: [{ name: '客户B', openid: 'OID_B.506998', wechatapp_id: 506998 }],
    friend: { openid: 'OID_A.506998', name: '客户A', wechatapp_id: 506998 },
    messages: [{ openid: 'OID_A.506998' }],
  };
  const { sb } = makeSandbox(opts);
  // 不切换 friend，一直是上一人的会话
  const r = await sb.__ge(0, '客户B');
  assert.equal(r.ok, false);
  assert.match(r.error, /会话没就绪/);
});

test('ge: DOM [msg-id] 未渲染齐时不提前返回（DOM 同步后才 ok）', async () => {
  const opts = {
    domRows: ['客户B'],
    histList: [{ name: '客户B', openid: 'OID_B.506998', wechatapp_id: 506998 }],
    friend: { openid: 'prev-openid' },
    messages: [{ openid: 'prev-openid' }],
    domCount: 1,
  };
  const { sb, state } = makeSandbox(opts);
  sb.__onClick = () => {
    // 立即切 friend 与消息，但 DOM 迟迟不同步，300ms 后才渲染齐
    state.chat.friend = { openid: 'OID_B.506998', name: '客户B', wechatapp_id: 506998 };
    state.chat.messages = [{ openid: 'OID_B.506998' }, { openid: 'OID_B.506998' }];
    opts.domCount = 1;
    setTimeout(() => { opts.domCount = 2; }, 100);
  };
  const t0 = Date.now();
  const r = await sb.__ge(0, '客户B');
  const cost = Date.now() - t0;
  assert.equal(r.ok, true);
  assert.ok(cost >= 90, 'should wait for DOM sync, cost=' + cost);
});

test('ge: DOM 一直不同步则超时返回 ok:false', async () => {
  const opts = {
    domRows: ['客户B'],
    histList: [{ name: '客户B', openid: 'OID_B.506998', wechatapp_id: 506998 }],
    friend: { openid: 'OID_B.506998' },
    messages: [{ openid: 'OID_B.506998' }, { openid: 'OID_B.506998' }],
    domCount: 1,
  };
  const { sb } = makeSandbox(opts);
  const r = await sb.__ge(0, '客户B');
  assert.equal(r.ok, false);
});

test('ge 源码超时常量已由 12e3 降为 7e3（含 300ms 静默窗）', () => {
  const geSrc = extract(src, 'function __geLegacy(e,t=""){', 'function ye(e,t){');
  assert.ok(geSrc.includes(',7e3,100)'));
  assert.ok(!geSrc.includes('12e3'));
});
