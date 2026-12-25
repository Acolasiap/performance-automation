'use strict';
// 1.1.363 oe() 锚点定位离线单测（vm 沙箱，模拟滚动翻历史使锚点出现）
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('fs');
const vm = require('vm');

const BUNDLE = process.env.KFP_BUNDLE_363 || 'D:/upgrade_343/asar_new/modules/automation.bundle.js';
const src = fs.readFileSync(BUNDLE, 'utf8');

function extractFn(src, marker, endMarker) {
  const a = src.indexOf(marker);
  const b = src.indexOf(endMarker, a);
  if (a < 0 || b < 0) throw new Error('marker missing ' + marker);
  return src.slice(a, b);
}

function makeEnv(opts) {
  const ANCHOR = 'ANCHOR_MSG_ID_001';
  let dom = opts.initialDom || ['m1', 'm2']; // DOM 当前渲染的 msg-id 列表
  const scroller = { _st: 999, getBoundingClientRect: () => ({ top: 0, bottom: 600 }), clientHeight: 600, get scrollHeight() { return dom.length * 100 + 1000; } };
  const ne = (id) => (dom.includes(String(id)) ? { getBoundingClientRect: () => ({ top: 100, bottom: 140 }), getAttribute: (k) => (k === 'msg-id' ? String(id) : null), innerText: '引导语' } : null);
  // querySelectorAll('[msg-id]') 返回与 dom 同步的假元素
  const mkEls = () => dom.map(id => ({ getAttribute: () => id, innerText: '' }));

  const sleep = (ms) => new Promise(r => setTimeout(r, ms));
  const sb = {
    document: {
      querySelectorAll: (sel) => (sel === '[msg-id]' ? mkEls() : [scroller]),
    },
    ne,
    b: () => scroller,
    d: (ms) => sleep(Math.min(ms, 10)),
    l: async (fn, timeout, step) => {
      const end = Date.now() + Math.min(timeout, 80);
      for (;;) {
        if (fn()) return true;
        if (Date.now() >= end) return false;
        await sleep(10);
      }
    },
    re: async () => ({ ok: true, stage: '', error: '', card_expanded: true }),
    window: {},
    Date, Math, Array, String, Number, JSON, Promise, setTimeout,
  };
  // 每次 scroller.scrollTop 被置 0 时触发一次“加载上一页”回调
  let scrollCalls = 0;
  Object.defineProperty(scroller, 'scrollTop', {
    get() { return this._st || 0; },
    set(v) {
      this._st = v;
      if (v === 0) {
        scrollCalls += 1;
        if (opts.onScrollTop) opts.onScrollTop(scrollCalls, setDom);
      }
    },
  });
  function setDom(next) { dom = next; }

  vm.createContext(sb);
  const fnSrc = extractFn(src, 'async function oe(e,t,r){', 'var ie=`iframe');
  vm.runInContext(fnSrc + '\n;globalThis.__oe=oe;', sb);
  return { sb, getDom: () => dom };
}

test('oe: 初始 DOM 无锚点，滚动翻页后出现锚点 -> found/visible 通过（ok:true）', async () => {
  const env = makeEnv({
    initialDom: ['new1', 'new2'],
    onScrollTop: (n, setDom) => {
      if (n === 1) setTimeout(() => setDom(['ANCHOR_MSG_ID_001', 'm1', 'new1', 'new2']), 20);
    },
  });
  const r = await env.sb.__oe('20261201000001', 'DEV123', 'ANCHOR_MSG_ID_001');
  assert.equal(r.ok, true);
  assert.equal(r.anchor_found, true);
  assert.equal(r.card_expanded, true);
});

test('oe: 原逻辑缺陷回归——最后一轮等待超时但 scrollTop=0 刚把锚点带进 DOM 仍能命中', async () => {
  // 前 2 轮 DOM 无变化 -> 第三轮超时边界才出现锚点
  let calls = 0;
  const env = makeEnv({
    initialDom: ['a', 'b'],
    onScrollTop: (n, setDom) => {
      calls++;
      if (calls === 2) setTimeout(() => setDom(['ANCHOR_MSG_ID_001', 'a', 'b']), 85); // 超过沙箱 80ms 上限后仍复查 ne()
    },
  });
  const r = await env.sb.__oe('20261201000001', 'DEV123', 'ANCHOR_MSG_ID_001');
  assert.equal(r.ok, true);
});

test('oe: 始终无锚点且连续两轮 DOM 无变化 -> fail-closed ok:false stage:anchor（不死等）', async () => {
  const env = makeEnv({ initialDom: ['a', 'b'] });
  const t0 = Date.now();
  const r = await env.sb.__oe('20261201000001', 'DEV123', 'ANCHOR_MSG_ID_001');
  assert.equal(r.ok, false);
  assert.equal(r.stage, 'anchor');
  assert.equal(r.anchor_found, false);
  assert.ok(Date.now() - t0 < 2000);
});
