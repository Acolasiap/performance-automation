// 1.1.376 开始捡漏前端交互与自动兜底调度 · 真实产出 plugin-376.js 源码段 VM 测试
const fs = require('fs');
const vm = require('vm');
const assert = require('assert');

const SRC = process.argv[2] || 'D:/upgrade_343/out/plugin-376.js';
const full = fs.readFileSync(SRC, 'utf8');
const m = full.match(/\/\* __AR_LEAK_376_START__ \*\/[\s\S]*?\/\* __AR_LEAK_376_END__ \*\//);
assert(m, 'marked 376 block not found in plugin-376.js');
const snippet = m[0];

function createSandbox(fetchImpl, lsInit, btnOpt) {
  let fakeNow = 1798318800000;
  const timers = [];
  const allElements = [];
  let timerSeq = 1;

  class FakeDate extends Date { static now() { return fakeNow; } }

  const doc = { _byId: Object.create(null), body: null };
  function purge(el) {
    el._removed = true;
    if (el.id && doc._byId[el.id] === el) delete doc._byId[el.id];
    for (const c of (el.children || [])) purge(c);
  }
  function makeEl(tag) {
    const el = {
      tagName: String(tag || 'div').toUpperCase(), id: '', children: [], parentNode: null,
      _removed: false, _attrs: {}, _html: '', _text: '', disabled: false, onclick: null,
      style: { cssText: '', opacity: '' },
      setAttribute(k, v) { this._attrs[k] = String(v); if (k === 'id') { this.id = String(v); doc._byId[this.id] = this; } },
      getAttribute(k) { return this._attrs[k] !== undefined ? this._attrs[k] : null; },
      appendChild(child) { child.parentNode = this; this.children.push(child); if (child.id) doc._byId[child.id] = child; return child; },
      removeChild(child) { this.children = this.children.filter(c => c !== child); child.parentNode = null; purge(child); return child; },
      set textContent(v) { this._text = String(v); this._html = ''; },
      get textContent() { return this._text; },
      set innerHTML(val) {
        this._html = String(val);
        this._text = String(val).replace(/<[^>]+>/g, '');
        for (const c of this.children.slice()) purge(c);
        this.children = [];
        const re = /id="([^"]+)"/g;
        let mm;
        while ((mm = re.exec(this._html))) {
          const cid = mm[1];
          const sub = makeEl('div');
          sub.id = cid; sub._attrs.id = cid; sub.parentNode = this;
          doc._byId[cid] = sub; this.children.push(sub);
        }
      },
      get innerHTML() { return this._html; },
    };
    allElements.push(el);
    return el;
  }
  doc.body = makeEl('body');
  doc.createElement = (tag) => makeEl(tag);
  doc.getElementById = (id) => { const e = doc._byId[id]; return e && !e._removed ? e : null; };

  function isUnder(e, root) { let cur = e; while (cur) { if (cur === root) return true; cur = cur.parentNode; } return false; }
  function findModalButton(label) {
    const modal = doc.getElementById('ar-leak-progress-modal');
    if (!modal) return null;
    for (const e of allElements) {
      if (!e._removed && e.tagName === 'BUTTON' && e._text === label && isUnder(e, modal)) return e;
    }
    return null;
  }

  const sidebarBtn = makeEl('button');
  sidebarBtn.id = (btnOpt && btnOpt.id) || 'ar-claim-auto-leak';
  doc._byId[sidebarBtn.id] = sidebarBtn;
  sidebarBtn.parentNode = doc.body;
  doc.body.children.push(sidebarBtn);
  sidebarBtn.textContent = (btnOpt && btnOpt.text) || '开始捡漏';

  const lsMap = Object.assign({}, lsInit || {});
  const localStorage = {
    getItem(k) { return Object.prototype.hasOwnProperty.call(lsMap, k) ? lsMap[k] : null; },
    setItem(k, v) { lsMap[k] = String(v); },
    removeItem(k) { delete lsMap[k]; },
  };
  const windowObj = { AR_localToken: 'tok_test', localStorage };
  const toasts = [];
  windowObj.AR_toast = (msg, type) => toasts.push({ msg, type });

  function setTimeoutFn(fn, ms) { const id = timerSeq++; timers.push({ id, at: fakeNow + Math.max(0, Number(ms) || 0), fn, interval: null }); return id; }
  function setIntervalFn(fn, ms) { const id = timerSeq++; timers.push({ id, at: fakeNow + Math.max(1, Number(ms) || 1), fn, interval: Math.max(1, Number(ms) || 1) }); return id; }
  function clearTimerFn(id) { const i = timers.findIndex(t => t.id === id); if (i >= 0) timers.splice(i, 1); }

  const ctx = {
    window: windowObj, document: doc, localStorage, Date: FakeDate,
    Promise, JSON, Math, String, Number, Object, Array, Boolean,
    setTimeout: setTimeoutFn, setInterval: setIntervalFn, clearTimeout: clearTimerFn, clearInterval: clearTimerFn,
    fetch: (...args) => Promise.resolve(fetchImpl(...args)),
  };
  vm.createContext(ctx);
  vm.runInContext(`var g = window;\n${snippet}`, ctx);

  async function flushMicro() { for (let i = 0; i < 10; i++) await new Promise(r => setImmediate(r)); }
  async function pump(maxMs) {
    const target = fakeNow + (maxMs || 60000);
    let guard = 0;
    while (fakeNow < target && guard++ < 5000) {
      await flushMicro();
      const pending = timers.filter(t => t.at <= target).sort((a, b) => a.at - b.at);
      if (!pending.length) { fakeNow = target; await flushMicro(); break; }
      const next = pending[0];
      fakeNow = Math.max(fakeNow, next.at);
      timers.splice(timers.indexOf(next), 1);
      if (next.interval) { next.at = fakeNow + next.interval; timers.push(next); }
      next.fn();
      await flushMicro();
    }
    await flushMicro();
  }

  return { doc, windowObj, localStorage, lsMap, toasts, findModalButton, pump, flushMicro, advanceNow: ms => { fakeNow += ms; } };
}

async function main() {
  // S1: normal manual run
  {
    let statusPolls = 0;
    const env = createSandbox((url, opts) => {
      if (url.includes('/window')) return { json: async () => ({ ok: true }) };
      if (url.endsWith('/leak')) {
        assert.strictEqual(JSON.parse(opts.body).force_failed, false);
        return { json: async () => ({ ok: true, run_id: 'run_L1', run: { status: 'running', stats: {} } }) };
      }
      if (url.includes('/index?view=commission')) {
        return { json: async () => ({ ok: true, total: 859, counts: { registered: 320, failed: 20 }, cooldown: { not_found_total: 15, not_found_cooling: 10, not_found_next_at: 1798400000, transient_total: 5, transient_cooling: 5, transient_next_at: 1798320000, due_auto_count: 0 } }) };
      }
      if (url.includes('/status')) {
        statusPolls++;
        const done = statusPolls >= 2;
        return { json: async () => ({ ok: true, run: { run_id: 'run_L1', status: done ? 'completed' : 'running', stats: done ? { hit: 5, registered: 2, invalid: 2, skipped: 1, failed: 0, evidence: 2 } : { hit: 1 } } }) };
      }
      throw new Error('unexpected url ' + url);
    });
    env.windowObj.AR_showClaimAutoLeak('commission');
    assert(env.doc.getElementById('ar-leak-progress-modal'), 'modal must appear immediately');
    assert.strictEqual(env.doc.getElementById('ar-claim-auto-leak').disabled, true);
    await env.pump(20000);
    const bodyNow = env.doc.getElementById('ar-leak-card-body').innerHTML;
    assert(bodyNow.includes('本轮处理统计') && bodyNow.includes('24 小时'), 'summary + cooldown shown: ' + bodyNow.slice(0, 200));
    assert.strictEqual(env.doc.getElementById('ar-claim-auto-leak').disabled, false);
    assert.strictEqual(env.doc.getElementById('ar-claim-auto-leak').textContent, '开始捡漏');
    console.log('[PASS] S1 手动捡漏：点击立即弹进度卡 -> 实时轮询 -> 完成摘要 + 冷却说明，按钮恢复可用');
  }

  // S2: 0 candidates reason + force rescan button
  {
    const leakBodies = [];
    let leakN = 0;
    const env = createSandbox((url, opts) => {
      if (url.includes('/window')) return { json: async () => ({ ok: true }) };
      if (url.endsWith('/leak')) { leakBodies.push(JSON.parse(opts.body)); leakN++; return { json: async () => ({ ok: true, run_id: 'run_Z' + leakN, run: { status: 'running', stats: {} } }) }; }
      if (url.includes('/index?view=commission')) {
        return { json: async () => ({
          ok: true, total: 859,
          counts: { registered: 320, invalid: 150, excluded: 214, failed: 138, pending: 0, skipped: 14 },
          cooldown: { not_found_total: 133, not_found_due: 0, not_found_cooling: 133, not_found_next_at: 1798351440, transient_total: 5, transient_due: 0, transient_cooling: 5, transient_next_at: 1798322000, due_auto_count: 0 },
        }) };
      }
      if (url.includes('/status')) return { json: async () => ({ ok: true, run: { run_id: 'run_Z' + leakN, status: 'completed', stats: { hit: 0, registered: 0, invalid: 0, skipped: 0, failed: 0 } } }) };
      throw new Error('unexpected ' + url);
    }, { __arAutoState: 'working' });
    env.windowObj.AR_showClaimAutoLeak('commission');
    await env.pump(30000);
    const body = env.doc.getElementById('ar-leak-card-body').innerHTML;
    assert(body.includes('本轮没有可捡的待办单'), '0-candidate explanation missing');
    assert(body.includes('133') && body.includes('24 小时') && body.includes('30 分钟'), 'cooldown breakdown missing');
    assert(env.doc.getElementById('ar-leak-card-title').textContent.includes('0 待办'));
    const forceBtn = env.findModalButton('强制重扫全部失败单');
    assert(forceBtn, 'force button missing');
    forceBtn.onclick();
    await env.pump(40000);
    assert.strictEqual(leakBodies.length, 2);
    assert.strictEqual(leakBodies[1].force_failed, true);
    console.log('[PASS] S2 0 待办明确显示原因与 24h/30min 冷却下次时间 + 强制重扫按钮发送 force_failed=true');
  }

  // S3: 409 busy -> stop & immediately leak
  {
    let leakAttempts = 0, stopCalls = 0;
    const env = createSandbox((url, opts) => {
      if (url.includes('/window')) return { json: async () => ({ ok: true }) };
      if (url.endsWith('/leak')) {
        leakAttempts++;
        if (leakAttempts === 1) return { status: 409, json: async () => ({ ok: false, error: '已有运行在进行中' }) };
        return { json: async () => ({ ok: true, run_id: 'run_after_stop', run: { status: 'running', stats: {} } }) };
      }
      if (url.endsWith('/stop')) { stopCalls++; return { json: async () => ({ ok: true }) }; }
      if (url.includes('/index?view=commission')) return { json: async () => ({ ok: true, counts: {}, cooldown: {}, total: 0 }) };
      if (url.includes('/status')) return { json: async () => ({ ok: true, run: { run_id: 'run_after_stop', status: 'completed', stats: { hit: 2, registered: 1 } } }) };
      throw new Error('unexpected ' + url);
    });
    env.windowObj.AR_showClaimAutoLeak('commission');
    await env.pump(10000);
    assert(env.doc.getElementById('ar-leak-card-title').textContent.includes('正在运行'), '409 modal title expected');
    const stopGo = env.findModalButton('暂停当前运行并立即捡漏');
    assert(stopGo, 'stop_and_go button missing');
    stopGo.onclick();
    await env.pump(45000);
    assert.strictEqual(stopCalls, 1);
    assert.strictEqual(leakAttempts, 2);
    console.log('[PASS] S3 409 主轮占用时展示明确拦截原因并提供一键「暂停当前运行并立即捡漏」');
  }

  // S4: non-409 failure surfaced
  {
    const env = createSandbox((url, opts) => {
      if (url.includes('/window')) return { json: async () => ({ ok: true }) };
      if (url.endsWith('/leak')) return { status: 403, json: async () => ({ ok: false, error: '捡漏实时验权未通过（未开通）' }) };
      throw new Error('unexpected ' + url);
    });
    env.windowObj.AR_showClaimAutoLeak('commission');
    await env.pump(15000);
    assert.strictEqual(env.doc.getElementById('ar-leak-card-title').textContent, '捡漏启动失败');
    assert(env.doc.getElementById('ar-leak-card-body').innerHTML.includes('实时验权未通过'));
    assert.strictEqual(env.doc.getElementById('ar-claim-auto-leak').disabled, false);
    console.log('[PASS] S4 非 409 启动失败（权限/参数等）完整展示错误原因，不再静默');
  }

  // S5: auto sweep gating
  {
    const leakBodies = [];
    const env = createSandbox((url, opts) => {
      if (url.endsWith('/leak')) { leakBodies.push(JSON.parse(opts.body)); return { json: async () => ({ ok: true, run_id: 'auto_leak_1', run: { status: 'running' } }) }; }
      if (url.includes('/index?view=commission')) return { json: async () => ({ ok: true, counts: { pending: envState.pending || 0 }, cooldown: { due_auto_count: envState.due } }) };
      if (url.includes('/status')) return { json: async () => ({ ok: true, run: { status: envState.runStatus } }) };
      return { json: async () => ({ ok: true }) };
    }, { __arAutoState: 'working' });
    const envState = { due: 3, pending: 0, runStatus: 'completed' };
    await env.pump(95000);
    assert.strictEqual(leakBodies.length, 1, 'auto sweep should trigger once');
    assert.strictEqual(env.doc.getElementById('ar-leak-progress-modal'), null, 'auto sweep must not pop modal');

    env.advanceNow(5 * 60 * 1000);
    await env.pump(65000);
    assert.strictEqual(leakBodies.length, 1, '30min spacing enforced');

    envState.due = 0;
    env.advanceNow(31 * 60 * 1000);
    await env.pump(65000);
    assert.strictEqual(leakBodies.length, 1, 'no auto sweep when 0 due');

    envState.due = 5;
    env.lsMap['__arAutoState'] = 'paused';
    env.advanceNow(31 * 60 * 1000);
    await env.pump(65000);
    assert.strictEqual(leakBodies.length, 1, 'no auto sweep when paused');

    env.lsMap['__arAutoState'] = 'working';
    envState.runStatus = 'running';
    env.advanceNow(31 * 60 * 1000);
    await env.pump(65000);
    assert.strictEqual(leakBodies.length, 1, 'no auto sweep when engine busy');
    console.log('[PASS] S5 自动兜底只在 working+空闲+有到期单 时触发（不弹窗打扰、30min 间隔、0 待办不空跑、paused 不触发）');
  }

  // S6: custom source compatibility
  {
    const env = createSandbox((url, opts) => {
      if (url.includes('/window')) return { json: async () => ({ ok: true }) };
      if (url.endsWith('/leak')) {
        assert.strictEqual(JSON.parse(opts.body).source, 'custom');
        return { json: async () => ({ ok: true, run_id: 'run_C', run: { status: 'running' } }) };
      }
      if (url.includes('/status')) return { json: async () => ({ ok: true, run: { run_id: 'run_C', status: 'completed', stats: { hit: 1, registered: 1 } } }) };
      throw new Error('custom flow must not query commission ledger: ' + url);
    }, {}, { id: 'ar-claim-custom', text: '自定义订单' });
    env.windowObj.AR_showClaimAutoLeak('custom');
    await env.pump(30000);
    assert.strictEqual(env.doc.getElementById('ar-claim-custom').disabled, false);
    assert(env.doc.getElementById('ar-leak-card-body').innerHTML.includes('本轮处理统计'));
    console.log('[PASS] S6 自定义订单按钮复用 AR_showClaimAutoLeak("custom") 完全兼容');
  }

  console.log('\nALL 6 NODE LEAK FEEDBACK 376 SCENARIOS PASSED');
}

main().catch(e => { console.error(e); process.exit(1); });
