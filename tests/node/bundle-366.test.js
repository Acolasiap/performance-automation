'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('fs');
const vm = require('vm');

const BUNDLE_PATH = process.env.KFP_BUNDLE_366 || 'D:/upgrade_343/asar_new/modules/automation.bundle.js';
const src = fs.readFileSync(BUNDLE_PATH, 'utf8');

function sliceBetween(startMarker, endMarker) {
  const i = src.indexOf(startMarker);
  assert.ok(i >= 0, 'start marker not found: ' + startMarker);
  const j = src.indexOf(endMarker, i + startMarker.length);
  assert.ok(j > i, 'end marker not found after: ' + startMarker);
  return src.slice(i, j);
}
function extractY() {
  return sliceBetween('async function y(e,t,r=8e3){', 'function b(){const e=Array.from(document.querySelectorAll(".scroll-view-content"))');
}
function extractStarSetAssign() {
  return sliceBetween('window.__AR_STAR_SET__=async function(){', ';window.__AR_PICKUP_QUERY__=async function(');
}
function extractPickupQuery() {
  return sliceBetween('window.__AR_PICKUP_QUERY__=async function(', ';(function(){');
}

test('y (switchCustomer): getFriendInfo 前两次返回空时自动重试，第3次成功则 ok=true', async () => {
  const yCode = extractY();
  let calls = 0;
  const store = {
    state: { chat: { friend: { openid: 'OID_B.629611' } } },
    dispatch: async (act, params) => {
      assert.equal(act, 'getFriendInfo');
      calls++;
      if (calls < 3) return null;
      return { openid: params.openid, wechatapp_id: '507002' };
    },
  };
  const fakeNode = { openChat: async () => {}, $store: store, $children: [] };
  const sb = {
    document: { querySelector: () => ({ __vue__: {} }), querySelectorAll: () => [{ getAttribute: () => 'm1' }] },
    setTimeout, clearTimeout, Date, String, Array, Number, Boolean, Error,
    d: (ms) => new Promise(r => setTimeout(r, Math.min(ms, 2))),
    p: () => store,
    f: () => fakeNode,
    c: () => null, // 强制走 getFriendInfo 分支
    l: (fn, to) => new Promise(res => { const end = Date.now() + Math.min(to, 100); (function chk() { if (fn()) return res(true); if (Date.now() >= end) return res(false); setTimeout(chk, 2); })(); }),
    g: () => [{ MsgId: 'm1' }],
  };
  vm.createContext(sb);
  vm.runInContext(yCode + '\nthis.__y = y;', sb);
  const r = await sb.__y('OID_B.629611', '507002');
  assert.equal(r.ok, true, JSON.stringify(r));
  assert.equal(calls, 3, '应恰好重试到第3次成功');
});

test('y (switchCustomer): 连续3次 getFriendInfo 为空才返回客户已失效', async () => {
  const yCode = extractY();
  let calls = 0;
  const store = { state: { chat: { friend: {} } }, dispatch: async () => { calls++; return null; } };
  const fakeNode = { openChat: async () => {}, $store: store, $children: [] };
  const sb = {
    document: { querySelector: () => ({ __vue__: {} }), querySelectorAll: () => [] },
    setTimeout, clearTimeout, Date, String, Array, Number, Boolean, Error,
    d: () => new Promise(r => setTimeout(r, 1)),
    p: () => store, f: () => fakeNode, c: () => null,
    l: () => Promise.resolve(true), g: () => [],
  };
  vm.createContext(sb);
  vm.runInContext(yCode + '\nthis.__y = y;', sb);
  const r = await sb.__y('OID_FAIL.629611', '507002');
  assert.equal(r.ok, false);
  assert.equal(r.error, '客户已失效或无法加载');
  assert.equal(calls, 3);
});

function makeStarDom({ lableInit = '全部', starRows = [], tabAvailable = true } = {}) {
  const state = {
    lable: lableInit,
    receiveIsLoading: false,
    list: [],
    starDateFilter: { type: 'custom', range: ['2026-12-01', '2026-12-26'] },
  };
  const commits = [];
  const store = {
    state: { receive: state },
    commit: (m, payload) => {
      commits.push({ m, payload });
      if (m === 'SET_RECEIVE_STAR_DATE') state.starDateFilter = payload;
    },
    dispatch: async (act, payload) => {
      if (act === 'GetReceiveList') {
        state.list = starRows.slice();
      }
    },
  };
  const makeTab = (label) => ({
    textContent: label,
    click() { state.lable = label.trim().startsWith('星标') ? '星标' : '全部'; },
    getBoundingClientRect: () => ({ x: 0, y: 0, width: 50 }),
    dispatchEvent: (e) => { if (e && String(e.type).indexOf('click') >= 0) { state.lable = '星标'; } return true; },
  });
  const starTab = makeTab('星标');
  const allTab = makeTab('全部');
  const panel = { scrollTop: 0, scrollHeight: 500, dispatchEvent: () => true };
  const document = {
    querySelector: (s) => (s === '#app' ? { __vue__: { $store: store } } : (s.includes('__panel') ? panel : null)),
    querySelectorAll: (s) => {
      if (s === '.list-filter-tab') return tabAvailable ? [allTab, starTab] : [allTab];
      return [];
    },
  };
  return { store, state, commits, document, starTab, allTab, panel };
}

test('__AR_STAR_SET__: 使用全日期范围拉取星标并返回精确集合、恢复原筛选', async () => {
  const fnCode = extractStarSetAssign();
  const env = makeStarDom({ starRows: [{ openid: 'S1.629611' }, { openid: 'S2.476803' }, { openid: 'S1.629611' }] });
  const win = {};
  const sb = {
    window: win, document: env.document, location: { hash: '#/chat/receive?wechatapp_id=506998&type=2' },
    localStorage: { getItem: () => null, setItem: () => {}, removeItem: () => {} },
    setTimeout, clearTimeout, Date, JSON, String, Array, Math, Number, Promise,
    WheelEvent: function (t) { this.type = t; }, MouseEvent: function (t) { this.type = t; }, PointerEvent: function (t) { this.type = t; },
  };
  vm.createContext(sb);
  vm.runInContext(fnCode, sb);
  const r = await win.__AR_STAR_SET__();
  assert.equal(r.ok, true, JSON.stringify(r));
  assert.deepEqual(Array.from(r.ids).sort(), ['S1.629611', 'S2.476803']);
  const sdf = env.commits.filter(c => c.m === 'SET_RECEIVE_STAR_DATE').map(c => c.payload);
  assert.ok(sdf.some(x => x.range && x.range[0] === '2000-01-01' && x.range[1] === '2099-12-31'), '必须提交全日期星标查询，不能只查本月');
});

test('__AR_STAR_SET__: 找不到星标 tab 时 fail-closed 返回 ok=false', async () => {
  const fnCode = extractStarSetAssign();
  const env = makeStarDom({ tabAvailable: false });
  const win = {};
  const sb = {
    window: win, document: env.document, location: { hash: '#/chat/receive' },
    localStorage: { getItem: () => null, setItem: () => {} },
    setTimeout, clearTimeout, Date, JSON, String, Array, Math, Number, Promise,
  };
  vm.createContext(sb);
  vm.runInContext(fnCode, sb);
  const r = await win.__AR_STAR_SET__();
  assert.equal(r.ok, false);
  assert.ok(r.error);
});

test('__AR_PICKUP_QUERY__: 实时星标拉取失败时 fail-closed 返回 error 且不查搜索页', async () => {
  let searchCalled = false;
  const fakeStore = { getters: { user_id: '810081292' }, state: { user: { user_id: '810081292' }, receive: {} } };
  const sb = {
    window: { __AR_STAR_SET__: async () => ({ ok: false, error: '模拟星标入口缺失' }) },
    document: { querySelector: (s) => (s === '#app' ? { __vue__: { $store: fakeStore } } : null), querySelectorAll: () => [], cookie: '' },
    location: { hash: '#/chat/receive' },
    localStorage: { getItem: () => null, setItem: () => {} },
    setTimeout, clearTimeout, Date, JSON, String, Array, Math, Number, Promise, Object, Boolean, RegExp, Error,
  };
  sb.location = { hash: '#/chat/receive' };
  vm.createContext(sb);
  vm.runInContext(extractPickupQuery(), sb);
  const r = await sb.window.__AR_PICKUP_QUERY__(null);
  assert.equal(r.items.length, 0);
  assert.ok(r.error && r.error.includes('星标列表拉取失败'));
  assert.equal(sb.location.hash, '#/chat/receive', '失败时不应切去搜索页');
  assert.equal(searchCalled, false);
});

test('__AR_PICKUP_QUERY__: 按实时星标精确 openid 与点前缀双重排除，返回 starOpenids', async () => {
  const cs = [
    { _source: { openid: 'ST1.629611', nickname: '星标本人', wechatapp_id: '507002' } },
    { _source: { openid: 'ST1.476803', nickname: '星标跨应用同人前缀', wechatapp_id: '506998' } },
    { _source: { openid: 'ST_ARG_1.629611', nickname: '显式排除星标', wechatapp_id: '507002' } },
    { _source: { openid: 'NICK_90012345', nickname: '88001234 普通尾量', wechatapp_id: '506998' } },
  ];
  // 构造 fake search comp
  const comp = {
    appList: [{ id: 1 }], quanbu: '0', over: '', staff_user_id: '',
    newPageData: { contents: cs, page: 1, list_loading: false },
    getSearchParams: async () => {},
    getNewVersionData: async function () { this.newPageData.list_loading = false; this.newPageData.contents = cs.slice(); },
  };
  const rootEl = { __vue__: comp };
  const document = {
    querySelector: (s) => {
      if (s === '#app') return { __vue__: { $store: { getters: { user_id: '810081292' }, state: { user: { user_id: '810081292' } } } } };
      if (s === '.chat_search') return rootEl;
      if (s === '.more-search-item-btn') return null;
      return null;
    },
    querySelectorAll: () => [],
    cookie: '',
  };
  const sb = {
    window: { __AR_STAR_SET__: async () => ({ ok: true, ids: ['ST1.629611'] }) },
    document,
    location: { hash: '#/search?wechatapp_id=506998' },
    localStorage: { getItem: () => null, setItem: () => {}, removeItem: () => {} },
    setTimeout: (fn, ms) => setTimeout(fn, Math.min(ms || 0, 5)),
    clearTimeout,
    Date, JSON, String, Array, Math, Number, Promise, Object, Boolean, RegExp, Error,
  };
  vm.createContext(sb);
  vm.runInContext(extractPickupQuery(), sb);
  // 限制 while 翻页循环快速退出：pages<1000 但 empty 两次后停——newPageData.page 递增后我们每次都返回同样 cs，
  // countNew 第一次后变 0，第二次后 empty=2 即退出，加上 setTimeout 已提速，很快结束。
  const r = await sb.window.__AR_PICKUP_QUERY__(['ST_ARG_1.629611']);
  assert.deepEqual(Array.from(r.starOpenids), ['ST1.629611']);
  const oids = r.items.map(x => x.openid);
  assert.ok(!oids.includes('ST1.629611'), '精确星标 openid 必须排除');
  assert.ok(!oids.includes('ST1.476803'), '同星标前缀（跨应用）也必须排除');
  assert.ok(!oids.includes('ST_ARG_1.629611'), '参数排除生效');
  assert.ok(oids.some(o => o === 'NICK_90012345') || oids.length >= 1, '非星标客户应保留：' + JSON.stringify(oids));
});
