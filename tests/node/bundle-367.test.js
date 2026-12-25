'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('fs');
const vm = require('vm');

const BUNDLE = process.env.KFP_BUNDLE_367 || 'D:/upgrade_343/asar_new/modules/automation.bundle.js';
const src = fs.readFileSync(BUNDLE, 'utf8');

function sliceBetween(a, b) {
  const i = src.indexOf(a);
  assert.ok(i >= 0, 'start missing ' + a);
  const j = src.indexOf(b, i + a.length);
  assert.ok(j > i, 'end missing ' + b);
  return src.slice(i, j);
}
const block = sliceBetween('function __findChatContent(){', 'async function __weLegacy(e){');

function makeEnv({ list = [], openOk = true, loadDelay = 60 } = {}) {
  const state = {
    history: { list: [] },
    chat: { friend: { openid: 'PREV.1' }, messages: [{ MsgId: 'old1' }] },
  };
  const openedItems = [];
  const subs = [];
  const store = {
    state,
    subscribe(fn) { subs.push(fn); return () => { const i = subs.indexOf(fn); if (i >= 0) subs.splice(i, 1); }; },
    commitHistoryList(payload) { for (const f of subs.slice()) f({ type: 'SET_HISTORYLIST', payload }); state.history.list = payload; },
  };
  const cc = {
    $data: { isLoad: false },
    isLoad: false,
    info: '',
    searchType: 1,
    handleSearch() {
      cc.isLoad = true;
      store.commitHistoryList([]); // 第 1 次：预清空
      setTimeout(() => {
        cc.isLoad = false;
        store.commitHistoryList(list.slice()); // 第 2 次：本次搜索结果
        // 第 3 次：模拟后台刷新在 30ms 后覆盖共享 history.list
        setTimeout(() => {
          store.commitHistoryList(Array.from({ length: 30 }, (_, i) => ({ openid: 'BG_' + i, name: 'bg' })));
        }, 30);
      }, loadDelay);
    },
    getHistoryList() {},
    openChat(item) {
      openedItems.push(item);
      setTimeout(() => {
        if (openOk) {
          state.chat.friend = { openid: item.openid, name: item.name, wechatapp_id: item.wechatapp_id };
          state.chat.messages = [{ MsgId: 'm_' + item.openid }, { MsgId: 'm2_' + item.openid }];
        }
      }, loadDelay);
    },
  };
  const root = { $children: [cc], $store: store };
  const sb = {
    console, setTimeout, clearTimeout, Date, String, Array, Number, Math, Boolean, Promise, Object, JSON,
    document: {
      querySelector: (s) => (s === '#app' ? { __vue__: root } : null),
      querySelectorAll: (s) => (s === '[msg-id]' ? [{}, {}] : (s === 'div.name' ? [] : [])),
    },
    location: { hash: '#/chat/history?wechatapp_id=506998' },
    __weLegacy: async () => ({ ok: true, mode: 'LEGACY_WE', rows: [{ index: 0, name: 'legacy' }] }),
    __geLegacy: () => ({ ok: true, friend_openid: 'LEGACY_GE' }),
    __arStore: () => store,
  };
  sb.window = sb;
  vm.createContext(sb);
  vm.runInContext(block + '\nthis.__we = we; this.__ge = ge;', sb);
  return { sb, state, cc, openedItems };
}

test('367 we: 走组件原生 handleSearch，按 history.list 生成带 openid 与 index 的 rows', async () => {
  const list = [
    { openid: 'OID1.629611', name: '9580578610', wechatapp_id: '507002' },
    { openid: 'OID2.476803', name: '9580578610', wechatapp_id: '506998' },
  ];
  const { sb } = makeEnv({ list });
  const r = await sb.__we('9580578610');
  assert.equal(r.ok, true);
  assert.equal(r.rows.length, 2);
  assert.equal(r.rows[0].openid, 'OID1.629611');
  assert.equal(r.rows[1].openid, 'OID2.476803');
  assert.equal(sb.__arSearchSnapshot.length, 2);
});

test('367 we: 搜不到 0 结果时随 isLoad=false 立即返回（不等 8 秒、不误用旧 DOM）', async () => {
  const { sb } = makeEnv({ list: [], loadDelay: 50 });
  const t0 = Date.now();
  const r = await sb.__we('NOT_EXIST_999');
  const cost = Date.now() - t0;
  assert.equal(r.ok, true);
  assert.equal(r.rows.length, 0);
  assert.ok(cost < 800, '0 结果应立即返回，实际耗时 ' + cost + 'ms');
});

test('367 ge: 重名 + candidates 重排下按未使用项顺序匹配并直接 openChat 对应对象', async () => {
  const list = [
    { openid: 'A.629611', name: 'dup', wechatapp_id: '507002' },
    { openid: 'B.476803', name: 'dup', wechatapp_id: '506998' },
  ];
  const { sb, openedItems } = makeEnv({ list });
  await sb.__we('dup');
  // pyrt 若下发 ge(0, 'dup')（如 0 or index 退化成 0），第一次仍应打开第一个未使用的重名项 A
  const r1 = await sb.__ge(0, 'dup');
  assert.equal(r1.ok, true, JSON.stringify(r1));
  assert.equal(r1.friend_openid, 'A.629611');
  const r2 = await sb.__ge(0, 'dup');
  assert.equal(r2.ok, true, JSON.stringify(r2));
  assert.equal(r2.friend_openid, 'B.476803', '第二次重名应推进到 B，不得重复开 A');
  assert.equal(openedItems.length, 2);
});

test('367 ge: 打开后 friend.openid 与目标不一致时 fail-closed 返回 ok=false', async () => {
  const list = [{ openid: 'EXPECT.629611', name: 'a', wechatapp_id: '507002' }];
  const { sb, state } = makeEnv({ list, openOk: false });
  // 会话被别的内容占据
  state.chat.friend = { openid: 'WRONG.629611', name: 'x' };
  await sb.__we('a');
  state.chat.friend = { openid: 'WRONG.629611', name: 'x' };
  const r = await sb.__ge(0, 'a');
  assert.equal(r.ok, false);
  assert.equal(r.friend_openid, 'WRONG.629611');
  assert.ok(r.error.includes('点了行但会话没就绪'));
});

test('367: 无 chat-content 组件时回退 legacy we/ge 不报错', async () => {
  const { sb } = makeEnv({ list: [] });
  // 将 #app 替换为无组件根
  sb.document.querySelector = () => ({ __vue__: { $children: [] } });
  // __ensureChatContent 会等最多 6s（30*200ms）后返回 null -> 回退 legacy
  const t0 = Date.now();
  const r = await sb.__we('12345678');
  assert.equal(r.mode, 'LEGACY_WE');
  assert.ok(Date.now() - t0 >= 5000 && Date.now() - t0 < 9000);
});
