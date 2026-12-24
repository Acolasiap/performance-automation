#!/usr/bin/env python
"""业绩证据自动截图 + 全自动提交（复用客服小助手已登录会话，不二次登录）。

流程（对每个 eligible 候选）：
  1. 通过 9222 CDP 在客服小助手同会话内开【后台页卡】，主界面照常回复客户
  2. 进入客服系统「搜索聊天记录」，用 Vuex 组件方式按设备短号/openid 精确搜索
  3. 命中后加载完整会话消息，按业绩时间窗/归属规则判定
  4. CDP 截取搜索结果面板作为证据图，挂到候选（label=聊天记录）
  5. 自动预演；无阻断则全自动提交真实业绩登记
  6. 成功后取消星标欠账自动入队（走既有 unstar 闭环）

关键实现（2026-11-28 实测）：
  - 旧版 DOM 选择器 input.search-input/div.customer-name 已失效；
    当前客服页左侧「搜 索」菜单进入 #/search，搜索页组件暴露
    newPageData.searchType(1内容/2昵称/3openid) + getNewVersionData()。
  - 必须等 newPageData.list_loading === false 且 appList 就绪后再搜，
    否则请求会带空 content/wechatapp_id，返回默认全量列表。
  - onSearchByChatSession(hit) 会把命中会话的完整消息加载进组件 chat[]。
  - zhima_local 补齐的 openid 存在 evidence.zhima_identity，不在 facts。

安全：
  - 默认 dry-run=False 会真实提交；--dry-run 只截图+预演不提交
  - 每次提交写审计，幂等键 candidate_id:order_no，已有成功登记会跳过
  - 归属判定无效时保留截图证据但不提交，不伪造业绩

用法：
  .venv/Scripts/python.exe python/scripts/run_evidence_auto.py --attach --dry-run --limit 3
  .venv/Scripts/python.exe python/scripts/run_evidence_auto.py --attach --limit 3
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.request
import zlib
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import cdp, db, settings  # noqa: E402

# worker 隐藏窗口导航到聊天页后 URL 不再带标记，靠 targetId 跨轮复用；
# targetId 放独立文件，避免污染 auto_settings 的固定字段。
WORKER_TARGETS_PATH = db.DATA_DIR / "worker_targets.json"


def _load_worker_target(index: int) -> str:
    try:
        data = json.loads(WORKER_TARGETS_PATH.read_text(encoding="utf-8"))
        return str((data or {}).get(str(index)) or "")
    except Exception:
        return ""


def _save_worker_target(index: int, target_id: str) -> None:
    if not target_id:
        return
    try:
        data = {}
        try:
            data = json.loads(WORKER_TARGETS_PATH.read_text(encoding="utf-8")) or {}
        except Exception:
            data = {}
        data[str(index)] = target_id
        WORKER_TARGETS_PATH.parent.mkdir(parents=True, exist_ok=True)
        WORKER_TARGETS_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2),
                                       encoding="utf-8")
    except Exception:
        pass

from app.claim import attribution, registration, screenshots  # noqa: E402
from app.connectors import AftersalesConnector, ZhimaLocalConnector, load_connector_config  # noqa: E402

LOGIN_URL = "https://im.xiaokefu.com.cn/message/chat/#/chat/receive?wechatapp_id=506998&type=2"
DEFAULT_PROFILE = r"C:\Users\Administrator\AppData\Local\Temp\wb-im-login-pcqlvmk1"
TENANT = "t-demo"
ACTOR = "auto-evidence"
# 闲置星标清理：售后查不到可用单、且最后一条消息早于这个小时数，就把星标取消掉，
# 避免下一圈继续白查（每查一次要占 5 秒的售后限速名额）。
# 用户 2026-12-01 确认：客户续费时客服会重新星标，所以取消旧的不影响后续抓单。
IDLE_UNSTAR_HOURS = float(os.environ.get("WORKBENCH_IDLE_UNSTAR_HOURS", "48"))
# 两个 worker 共用一个售后账号：查询必须串行且保持 5 秒间隔。
# 这里用 threading.Lock 而不是 asyncio.Lock：每轮 asyncio.run 都会新建 event loop，
# 模块级的 asyncio.Lock 会绑死在第一个 loop 上，第二轮直接抛
# 「is bound to a different event loop」导致客户被跳过。
AFTER_QUERY_INTERVAL = 5.0
_AFTER_QUERY_LOCK = threading.Lock()
_LAST_AFTER_QUERY = 0.0


async def _acquire_after_query_slot() -> None:
    """抢到一个售后查询名额，保证两次查询间隔 >= AFTER_QUERY_INTERVAL 秒。"""
    global _LAST_AFTER_QUERY
    while True:
        with _AFTER_QUERY_LOCK:
            wait = AFTER_QUERY_INTERVAL - (time.time() - _LAST_AFTER_QUERY)
            if wait <= 0:
                _LAST_AFTER_QUERY = time.time()
                return
        await asyncio.sleep(min(max(wait, 0.05), 0.5))


# ── 查单数据源统一：9900 本机接口（快、无限频）优先，售后原站兜底 ──
# 售后系统 v11.84 起订单字段改为 orderNumber/payStatusStr/isFirstRechargeStr 等，
# 老代码用的 orderNo/orderStatus/rechargeType 全部失效。这里统一规范化成老字段名，
# 下游（usable 判定、facts 落库、时间窗过滤）无需改动。
def _normalize_order(row: dict, claimed: set[str] | None = None) -> dict:
    out = dict(row)
    # 订单号：新字段 orderNumber，老字段 orderNo
    if not out.get("orderNo"):
        out["orderNo"] = str(out.get("orderNumber") or "")
    # 支付状态：payStatusStr=已支付 → orderStatus=已支付
    if not out.get("orderStatus"):
        ps = str(out.get("payStatusStr") or "")
        out["orderStatus"] = "已支付" if ps == "已支付" else ps
    # 续费判定：isFirstRechargeStr=续费充值 → rechargeType=续费
    if not out.get("rechargeType"):
        fr = str(out.get("isFirstRechargeStr") or "")
        out["rechargeType"] = "续费" if fr == "续费充值" else fr
    # 支付方式：payMethodStr（文字，如「米花微信支付」）→ payMethod
    if not out.get("payMethodStr"):
        out["payMethodStr"] = str(out.get("payMethod") or "")
    if not out.get("payMethod"):
        out["payMethod"] = str(out.get("payMethodStr") or "")
    # 支付时间：createTime（9900/售后新字段）→ paidAt
    if not out.get("paidAt"):
        out["paidAt"] = str(out.get("createTime") or out.get("paidAt") or "")
    # 金额：orderActualPayMoney → orderAmount
    if out.get("orderAmount") is None:
        out["orderAmount"] = out.get("orderActualPayMoney")
    # 套餐名：mealName（内部名）→ productName（展示名），截图展示用后者
    if not out.get("productName"):
        out["productName"] = str(out.get("mealName") or "")
    # 设备号：vcode → deviceNo
    if not out.get("deviceNo"):
        out["deviceNo"] = str(out.get("vcode") or "")
    # 已申请标记：本地 SQLite 查重（claimFlags 在新接口里不存在）
    flags = dict(out.get("claimFlags") or {})
    if claimed is not None and str(out.get("orderNo") or "") in claimed:
        flags["hasApprovedClaim"] = True
    out["claimFlags"] = flags
    return out


_CLAIMED_CACHE: set[str] | None = None
_CLAIMED_CACHE_AT = 0.0


def _claimed_order_numbers() -> set[str]:
    """本地已成功提交的订单号，用于替代售后 claimFlags 查重。缓存 60 秒。"""
    global _CLAIMED_CACHE, _CLAIMED_CACHE_AT
    if _CLAIMED_CACHE is not None and time.time() - _CLAIMED_CACHE_AT < 60:
        return _CLAIMED_CACHE
    try:
        from app import db as _db

        conn = _db.connect()
        rows = conn.execute(
            "SELECT c.order_no FROM claim_candidates c "
            "JOIN claim_registrations r ON r.candidate_id=c.id "
            "WHERE r.status='success' AND r.target_system='aftersales'"
        ).fetchall()
        conn.close()
        _CLAIMED_CACHE = {str(r[0]) for r in rows if r[0]}
    except Exception:
        _CLAIMED_CACHE = set()
    _CLAIMED_CACHE_AT = time.time()
    return _CLAIMED_CACHE


def build_browser(port: int, profile: str) -> None:
    exe = Path(os.environ.get("PROGRAMFILES(X86)", "C:/Program Files (x86)")) / "Microsoft" / "Edge" / "Application" / "msedge.exe"
    if not exe.exists():
        exe = Path(os.environ.get("LOCALAPPDATA", "")) / "Google" / "Chrome" / "Application" / "chrome.exe"
    if not exe.exists():
        raise RuntimeError("未找到 Edge/Chrome")
    if not Path(profile).exists():
        print(f"[警告] profile 不存在，首次需人工登录：{profile}", file=sys.stderr)
    print(f"启动独立调试浏览器（端口 {port}），不影响主界面…")
    subprocess.Popen(
        [str(exe), f"--remote-debugging-port={port}", f"--user-data-dir={profile}",
         "--no-first-run", "--no-default-browser-check", LOGIN_URL],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )


# 搜索页助手：进入「搜 索」，用页面组件 API 精确搜索并加载命中会话的完整消息。
JS_SEARCH_OPEN = r"""
(async () => {
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  const q = s => document.querySelector(s);
  const qa = s => Array.from(document.querySelectorAll(s));
  const findComp = () => {
    const root = q('.chat_search');
    if (!root) return null;
    if (root.__vue__) return root.__vue__;
    for (const e of qa('*')) { if (root.contains(e) && e.__vue__) return e.__vue__; }
    return null;
  };
  const mapMsg = s => ({
    MsgId: String(s.msg_id || s.MsgId || ''),
    FromUserName: String(s.fromUserName || s.FromUserName || s.from || ''),
    MsgType: String(s.msg_type || s.MsgType || ''),
    create_time_msec: Number(s.create_time_msec || 0) || (Number(s.create_time || 0) * 1000),
    content: String(s.Content || s.content || ''),
    is_customer: String(s.is_customer || ''),
    kefu_name: String(s.kefu_name || ''),
    chat_session_id: String(s.chat_session_id || ''),
    mine: String(s.is_customer || '') === '0'
  });
  const keyword = /*KEYWORD*/;
  const searchType = /*TYPE*/;
  if (!q('#app')) return JSON.stringify({ok:false, error:'页面未就绪'});
  if (!location.hash.includes('/search')) {
    const menu = q('li.search-menu');
    if (menu) menu.click();
  }
  let comp = null;
  // 2026-12-09 提速：轮询间隔 300ms→150ms，最大轮数保持80（不牺牲慢页面的等待上限）
  for (let i = 0; i < 80; i++) {
    comp = findComp();
    if (comp && comp.appList && comp.appList.length > 2 &&
        comp.newPageData && comp.newPageData.list_loading === false) break;
    await sleep(150);
  }
  if (!comp) return JSON.stringify({ok:false, error:'搜索页组件未就绪'});
  comp.newPageData.contents = [];
  comp.newPageData.searchType = searchType;
  comp.newPageData.searchValue = keyword;
  if (typeof comp.searchTypeChange === 'function') comp.searchTypeChange(searchType);
  try { await comp.getNewVersionData(); }
  catch (e) { return JSON.stringify({ok:false, error:'查询失败:' + String(e).slice(0,150)}); }
  for (let i = 0; i < 60; i++) {
    if (!comp.newPageData.list_loading) break;
    await sleep(100);
  }
  await sleep(400);
  let hits = comp.newPageData.contents || [];
  // 2026-12-09 防误判：hits 空时重试2次（重新查询+等待），只有连续3次都空才判无命中。
  // 这样缩短轮询间隔不会把「慢加载」误判成「无命中」。
  for (let retry = 0; retry < 2 && !hits.length; retry++) {
    await sleep(500);
    try { await comp.getNewVersionData(); } catch (e) {}
    for (let i = 0; i < 60; i++) {
      if (!comp.newPageData.list_loading) break;
      await sleep(100);
    }
    hits = comp.newPageData.contents || [];
  }
  if (!hits.length) return JSON.stringify({ok:false, error:'无命中', keyword, searchType});
  // 按内容命中后，再用命中客户的 openid 搜一次，补齐付款前的其他会话
  let allHits = hits.slice();
  const oid = String((hits[0]._source || {}).openid || '');
  if (oid && searchType !== '3') {
    try {
      comp.newPageData.contents = [];
      comp.newPageData.searchType = '3';
      comp.newPageData.searchValue = oid;
      comp.searchTypeChange('3');
      await comp.getNewVersionData();
      for (let i = 0; i < 60; i++) { if (!comp.newPageData.list_loading) break; await sleep(100); }
      allHits = allHits.concat(comp.newPageData.contents || []);
    } catch (e) {}
  }
  const seenHit = new Set();
  allHits = allHits.filter(h => {
    const id = String((h._source || {}).msg_id || '');
    if (seenHit.has(id)) return false;
    seenHit.add(id); return true;
  });
  let messages = [];
  for (const h of allHits.slice(0, 6)) {
    try {
      const sid = String((h._source || {}).chat_session_id || '');
      await comp.onSearchByChatSession(h);
      // 2026-12-09：等消息加载改成轮询（最多900ms，加载好就立即继续）
      for (let w = 0; w < 9; w++) {
        if ((comp.chat || []).length > 0) break;
        await sleep(100);
      }
      let sessionMsgs = (comp.chat || []).map(mapMsg);
      // 后台页卡 socket 会把实时会话消息混进 comp.chat，必须按会话 ID 过滤
      if (sid) sessionMsgs = sessionMsgs.filter(m => m.chat_session_id === sid);
      messages = messages.concat(sessionMsgs);
    } catch (e) {}
  }
  const seenMsg = new Set();
  messages = messages.filter(m => {
    if (seenMsg.has(m.MsgId)) return false;
    seenMsg.add(m.MsgId); return true;
  });
  if (!messages.length) messages = allHits.slice(0, 50).map(h => mapMsg(h._source || {}));
  const s = hits[0]._source || {};
  return JSON.stringify({
    ok: true, keyword, searchType, hits: allHits.length,
    openid: String(s.openid || ''), real_open_id: String(s.real_open_id || ''),
    name: String(s.nickname || ''), wechatapp_id: String(s.wechatapp_id || ''),
    // 完整命中对象：可直接作为 friend 传给 switchFriend，绕过会话列表翻页限制
    hitSource: s,
    messages: messages,
    staff_id: (() => { try { const st = q('#app').__vue__.$store.state.chat;
      return String(st.staffId || st.currentStaffId || st.user?.id || ''); } catch (e) { return ''; } })()
  });
})()
"""

JS_LOGIN_STAFF = r"""
(() => {
  const app = document.querySelector('#app');
  const s = app && app.__vue__ && app.__vue__.$store;
  if (!s || !s.getters) return JSON.stringify({ok: false, id: '', name: ''});
  return JSON.stringify({ok: true, id: String(s.getters.user_id || ''), name: String(s.getters.user_name || '')});
})()"""


def js_login_staff() -> str:
    return JS_LOGIN_STAFF


# 2026-12-06：统一的登录账号解析——多层兜底，确保「读不到当前账号」不发生。
# 来源优先级：调用方传入 → getters.user_id → state.user.user_id → 搜索返回 staff_id。
# 全部读不到才返回空（调用方 fail-closed）。
JS_STAFF_ID_ALL = r"""(async () => {
  const app = document.querySelector('#app');
  const s = app && app.__vue__ && app.__vue__.$store;
  if (!s) return JSON.stringify({id: '', source: ''});
  const g = s.getters || {}, st = s.state || {}, u = st.user || {}, chat = st.chat || {};
  const candidates = [
    [g.user_id, 'getters.user_id'],
    [u.user_id, 'state.user.user_id'],
    [u.id, 'state.user.id'],
    [chat.staffId, 'chat.staffId'],
    [chat.currentStaffId, 'chat.currentStaffId'],
  ];
  for (const [v, src] of candidates) {
    const id = String(v || '').trim();
    if (id && id !== 'undefined' && id !== 'null') return JSON.stringify({id, source: src});
  }
  return JSON.stringify({id: '', source: ''});
})()"""


async def resolve_staff_id(client, hint: str = "") -> tuple[str, str]:
    """解析当前登录客服账号，返回 (staff_id, source)。多层兜底，尽量不返回空。"""
    hint = str(hint or "").strip()
    if hint and hint not in ("undefined", "null"):
        return hint, "hint"
    import asyncio as _aio
    for attempt in range(3):
        try:
            raw = await client.evaluate(JS_STAFF_ID_ALL)
            obj = json.loads(raw) if isinstance(raw, str) else (raw or {})
            sid = str(obj.get("id") or "").strip()
            if sid and sid not in ("undefined", "null"):
                return sid, str(obj.get("source") or "store")
        except Exception:
            pass
        if attempt < 2:
            await _aio.sleep(0.5)  # 页面可能还没登录完成，等一拍重试
    return "", ""


# 2026-12-06：客服系统 getOfflineMessage 只取 page=0，引导话术常在更早分页。
# 带 Token header 直接调 /message/historyMsg 循环翻页，拿全部历史消息。
# 返回规范化消息：content/create_time_msec/MsgId/FromUserName/is_customer/mine/display_name。
JS_HISTORY_MSG_PAGED = r"""(async () => {
  const openid = /*OPENID*/, appid = /*APPID*/;
  const st = document.querySelector('#app') && document.querySelector('#app').__vue__.$store;
  if (!st) return JSON.stringify({messages: [], pages: 0, error: 'no-store'});
  const u = st.state.user || {};
  const token = u.weixin_shop_query_token || '';
  const domains = ((u.rand_domain_info || {}).rand_domain_list) || ['https://imapi2.xiaokefu.com.cn'];
  const domain = domains[Math.floor(Math.random() * domains.length)] || domains[0];
  function xhr(body) {
    return new Promise(res => {
      const x = new XMLHttpRequest();
      x.open('POST', domain + '/message/historyMsg?log_time=' + Date.now(), true);
      x.setRequestHeader('Content-Type', 'application/x-www-form-urlencoded');
      x.setRequestHeader('X-Requested-With', 'XMLHttpRequest');
      if (token) x.setRequestHeader('Token', token);
      x.onload = () => { try { res(JSON.parse(x.responseText)); } catch (e) { res([]); } };
      x.onerror = () => res([]);
      x.send(body);
    });
  }
  const all = [], rawAll = []; let pages = 0;
  for (let page = 0; page < 8; page++) {
    const body = 'current_page=' + page + '&last_time=-1&openid=' + encodeURIComponent(openid) +
                 '&wechatapp_id=' + encodeURIComponent(appid);
    const j = await xhr(body);
    const list = Array.isArray(j) ? j : (j.data || []);
    if (!list.length) break;
    pages = page + 1;
    list.forEach(m => {
      rawAll.push(m);
      const ct = Number(m.create_time || 0);
      all.push({
        MsgId: String(m.MsgId || ''),
        FromUserName: String(m.FromUserName || ''),
        MsgType: String(m.MsgType || ''),
        create_time_msec: Number(m.create_time_msec || 0) || ct * 1000,
        create_time: String(m.create_time || ''),
        content: String(typeof m.content === 'string' ? m.content : (m.Content || '')),
        is_customer: String(m.is_customer || (m.FromUserName === openid ? 1 : 0)),
        display_name: String(m.name || ''),
        // 客服系统里界面标「我」的客服消息：name='我' 或 is_customer=0 且非自动回复
        mine: String(m.name || '') === '我' || (String(m.is_customer || '') === '0' && String(m.name || '') !== '自动回复')
      });
    });
  }
  // 2026-12-06：把历史消息注入 store，Vue 会为它们生成 DOM 节点（message-id-*），
  // 否则截图环节 js_scroll_to_payment 在 DOM 里找不到引导气泡，判「无可见消息」。
  // 必须 push 原始 API 消息（保留 name/Content/is_customer 等渲染字段），按 MsgId 去重。
  let injected = 0;
  // 防串台：当前打开的会话必须就是目标 openid，否则不注入（否则会把 A 的历史塞进 B 的会话）
  const curOpenid = String((st.state.chat.friend || {}).openid || '');
  if (curOpenid && curOpenid !== openid) {
    return JSON.stringify({messages: all, pages: pages, injected: 0,
                           error: '会话串台：当前=' + curOpenid.slice(0,16) + ' 目标=' + openid.slice(0,16)});
  }
  try {
    const curMsgs = st.state.chat.messages || [];
    const have = new Set(curMsgs.map(m => String(m.MsgId || '')));
    for (const m of rawAll) {
      const mid = String(m.MsgId || '');
      if (!mid || have.has(mid)) continue;
      have.add(mid);
      // 补齐前端渲染必需的派生字段（复用页面 getOfflineMessage 的规范化逻辑）
      m.MsgId = m.MsgId || String(Math.random().toString(16).slice(2, 18));
      m.content = m.Content = String(typeof m.content === 'string' ? m.content : (m.Content || ''));
      m.is_customer = String(m.is_customer || (m.FromUserName === openid ? 1 : 0));
      m.system = /接待|结束|转入|转出/.test(m.content) && m.MsgType === 'text';
      curMsgs.push(m);
      injected++;
    }
  } catch (e) {}
  return JSON.stringify({messages: all, pages: pages, injected: injected});
})()"""


JS_CURRENT_CHAT = r"""
(() => {
  const app = document.querySelector('#app');
  const s = app && app.__vue__ && app.__vue__.$store;
  if (!s) return JSON.stringify({ok: false, openid: '', name: ''});
  const c = (s.state && s.state.chat) || {};
  const cur = c.current || c.friend || {};
  const openid = String(c.openid || cur.openid || cur.real_open_id || '');
  const name = String(c.name || cur.name || cur.nickname || '');
  return JSON.stringify({ok: !!openid, openid: openid, name: name});
})()"""


JS_READ_CHAT_DOM = r"""
(() => {
  const TIME = /((?:\d{4}[\/-])?\d{1,2}[\/-]\d{1,2}\s+\d{1,2}:\d{2}:\d{2})/;
  const SENDER = /^(\S{1,12}?)\s+(?:\d{4}[\/-])?\d{1,2}[\/-]\d{1,2}\s+\d{1,2}:\d{2}:\d{2}/;
  const nodes = [...document.querySelectorAll('.item, [class*="message-id-"]')];
  const out = [];
  const seen = new Set();
  for (const el of nodes) {
    const text = (el.innerText || '').replace(/\s+/g, ' ').trim();
    if (!text || text.length < 4) continue;
    if (seen.has(text)) continue;
    seen.add(text);
    const m = text.match(TIME);
    const snd = text.match(SENDER);
    out.push({
      text: text.slice(0, 400),
      ts: m ? m[1] : '',
      sender: snd ? snd[1] : '',
      mineByClass: /\bmine\b/.test((el.className || '').toString())
    });
  }
  return JSON.stringify({ok: out.length > 0, count: out.length, items: out});
})()"""




JS_CLICK_CUSTOMER_PANEL = r"""
(async () => {
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  const els = [...document.querySelectorAll('*')].filter(e => {
    const t = (e.innerText || '').trim();
    const r = e.getBoundingClientRect();
    return t === '客服面板' && r.left > 600 && r.width > 16 && r.width < 200 && r.height > 8 && r.height < 60;
  });
  if (!els.length) return JSON.stringify({ok: false, error: '没有客服面板标签'});
  els.sort((a, b) => a.getBoundingClientRect().width - b.getBoundingClientRect().width)[0].click();
  await sleep(1800);
  return JSON.stringify({ok: true});
})()"""


def js_click_customer_panel() -> str:
    return JS_CLICK_CUSTOMER_PANEL


JS_OPEN_PROFILE_TAB = r"""
(async () => {
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  const findTab = () => [...document.querySelectorAll('*')].filter(e => {
    const t = (e.innerText || '').trim();
    const r = e.getBoundingClientRect();
    return t === '资料' && r.left > 600 && r.width > 16 && r.width < 160 && r.height > 8 && r.height < 60;
  }).sort((a, b) => a.getBoundingClientRect().width - b.getBoundingClientRect().width)[0];
  const tab = findTab();
  if (!tab) return JSON.stringify({ok: false, error: '右侧没有「资料」标签'});
  tab.click();
  await sleep(1800);
  return JSON.stringify({ok: true});
})()"""


def js_open_profile_tab() -> str:
    return JS_OPEN_PROFILE_TAB


JS_OPEN_ORDER_PANEL = r"""
(async () => {
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  const orderNo = /*ORDERNO*/;
  const amount = /*AMOUNT*/;
  const steps = [];
  const clickText = (names, leftMin, topMin = 0) => {
    const els = [...document.querySelectorAll('*')].filter(e => {
      const t = (e.innerText || '').trim();
      const r = e.getBoundingClientRect();
      // 「设备操作\n充值订单\n套餐信息」这种合并文本也要命中
      const hit = names.some(n => t === n || (t.includes(n) && t.length <= n.length + 8));
      return hit && r.left > leftMin && r.top > topMin
        && r.width > 12 && r.width < 260 && r.height > 6 && r.height < 60;
    });
    if (!els.length) return null;
    const el = els.sort((a, b) => a.getBoundingClientRect().width - b.getBoundingClientRect().width)[0];
    el.click();
    return el.innerText.trim();
  };
  // 1) 右侧主 tab：客服面板
  steps.push(clickText(['客服面板'], 600));
  await sleep(1300);
  // 2) 面板内的子 tab：充值订单（在主 tab 下方，位置更靠下）
  steps.push(clickText(['充值订单'], 600, 120));
  await sleep(1600);
  // 3) 展开与本单匹配的订单卡片
  const hitRow = () => {
    const all = [...document.querySelectorAll('*')].filter(e => {
      const r = e.getBoundingClientRect();
      if (r.left < 600 || r.width < 100 || r.height < 16 || r.height > 300) return false;
      const t = (e.innerText || '').replace(/\s+/g, ' ');
      return (orderNo && t.includes(orderNo)) || (amount && t.includes(String(amount)));
    });
    return all.length ? all.sort((a, b) => a.getBoundingClientRect().height - b.getBoundingClientRect().height)[0] : null;
  };
  let row = hitRow();
  for (let i = 0; i < 8 && !row; i++) { await sleep(600); row = hitRow(); }
  if (row) { row.click(); await sleep(1200); }
  const text = document.body.innerText || '';
  return JSON.stringify({ok: !!steps.filter(Boolean).length, steps: steps.filter(Boolean),
    clicked: !!row,
    hasBalance: /已使用充值/.test(text), hasOrderTime: /充值时间|订单时间/.test(text),
    hasStatus: /充值成功|已支付|订单状态/.test(text)});
})()"""


def js_open_order_panel(order_no: str = "", amount: Any = "") -> str:
    return (JS_OPEN_ORDER_PANEL
            .replace("/*ORDERNO*/", json.dumps(str(order_no or ""), ensure_ascii=False))
            .replace("/*AMOUNT*/", json.dumps(str(amount or ""), ensure_ascii=False)))


JS_LAST_MSG_IS_MINE = r"""
(() => {
  const isReal = (e) => {
    const t = (e.innerText || '').trim();
    if (t.length < 4) return false;
    if (/^\d{1,2}:\d{2}(:\d{2})?$/.test(t)) return false;
    return e.getBoundingClientRect().height > 20;
  };
  const items = [...document.querySelectorAll('.item')].filter(isReal);
  if (!items.length) return JSON.stringify({ok: false, error: '聊天区没有消息'});
  const last = items[items.length - 1];
  const mine = /\bmine\b/.test((last.className || '').toString());
  return JSON.stringify({ok: mine, mine: mine,
    text: (last.innerText || '').replace(/\s+/g, ' ').slice(0, 60)});
})()"""


JS_CLIP = r"""(() => {
  // 只截左侧菜单 + 搜索框 + 结果列表 + 会话日期，排除右侧实时会话面板
  // （后台页卡的 socket 会不断把右侧面板切成别的客户，污染证据）
  return {
    x: 0, y: 0,
    width: Math.min(440, innerWidth),
    height: innerHeight
  };
})()"""

# 自定义收款单证据渲染（按支付时间戳定位）：
# 售后订单有精确 paidAt，聊天里支付卡片时间与它接近。
# 用 switchFriend + getOfflineMessage 拿到该客户完整真实消息，
# 按「支付时间窗口 + 订单号/金额/支付关键词」定位支付卡片，渲染成聊天气泡视图。
JS_RENDER_PAYMENT_EVIDENCE = r"""(async () => {
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  const amount = /*AMOUNT*/;
  const orderNo = /*ORDERNO*/;
  const paidAt = /*PAIDAT*/;
  const openid = /*OPENID*/;
  const name = /*NAME*/;
  const appId = /*APPID*/;
  const store = document.querySelector('#app')?.__vue__?.$store;
  if (!store) return JSON.stringify({ok:false, error:'no store'});
  // 1) 切到目标客户并拉取完整真实消息（含支付卡片）
  const friend = {openid, name, wechatapp_id: appId, real_open_id: ''};
  try { await store.dispatch('switchFriend', friend); } catch (e) {}
  await sleep(800);
  let msgs = [];
  try {
    const r = await store.dispatch('getOfflineMessage', {openid, wechatapp_id: appId});
    msgs = (r && r.data) || [];
  } catch (e) { return JSON.stringify({ok:false, error:'拉取消息失败:'+String(e).slice(0,100)}); }
  const norm = m => ({
    id: String(m.MsgId || m.msg_id || ''),
    time: (Number(m.create_time_msec || 0) || (Number(m.create_time || 0) * 1000)),
    text: String(m.content || m.Content || ''),
    mine: String(m.is_customer || '') === '0' || !!m.mine
  });
  const all = msgs.map(norm).filter(m => m.text);
  if (!all.length) return JSON.stringify({ok:false, error:'该客户无聊天消息', total: msgs.length});
  // 2) 按支付时间戳 + 订单号/金额/支付关键词定位支付卡片
  const payMs = new Date(String(paidAt).replace(/-/g, '/')).getTime() || 0;
  const amountText = String(amount || '').replace(/\.0+$/, '');
  const score = m => {
    let s = 0;
    if (orderNo && m.text.includes(String(orderNo))) s += 12;
    if (/补差升级|订单编号|支付链接|支付了以下|已支付|支付成功/.test(m.text)) s += 6;
    if (amountText && m.text.includes(amountText)) s += 4;
    if (payMs) s += Math.max(0, 4 - Math.abs(m.time - payMs) / 60000);
    return s;
  };
  const scored = all.map((m, i) => ({...m, i, s: score(m)}));
  const best = scored.reduce((a, b) => (!a || b.s > a.s) ? b : a, null);
  if (!best || best.s < 4) return JSON.stringify({ok:false, error:'未找到支付消息', best: best ? best.s : 0,
    sample: all.slice(-5).map(m => m.text.slice(0, 60))});
  const lo = Math.max(0, best.i - 4), hi = Math.min(scored.length, best.i + 3);
  const shown = scored.slice(lo, hi);
  // 3) 原生截图：只把支付消息滚到可视区中间，不改任何样式（用户要求用芝麻原界面）
  await sleep(600);
  const needle = String(orderNo || '').trim();
  const findPayNode = () => {
    const nodes = [...document.querySelectorAll('div,span,p,pre,li')];
    for (let k = nodes.length - 1; k >= 0; k--) {
      const n = nodes[k];
      if (n.children.length) continue;
      const t = (n.textContent || '').trim();
      if (!t) continue;
      if (needle && t.includes(needle)) return n;
      if (!needle && amountText && t.includes(amountText) && /支付|款项|补差|订单/.test(t)) return n;
    }
    return null;
  };
  let node = findPayNode();
  if (!node) {
    await sleep(1500);
    node = findPayNode();
  }
  if (!node) return JSON.stringify({ok:false, error:'聊天界面未渲染出支付消息', total: all.length,
    best: best.s, bestText: best.text.slice(0, 120)});
  try { node.scrollIntoView({block:'center'}); } catch (e) {}
  await sleep(600);
  return JSON.stringify({ok:true, total: all.length, best: best.s,
    bestText: best.text.slice(0, 150), native: true});
})()"""


def js_render_payment_evidence(amount: Any, order_no: str, paid_at: str,
                               openid: str, name: str, app_id: str = "507002") -> str:
    return (JS_RENDER_PAYMENT_EVIDENCE
            .replace("/*AMOUNT*/", json.dumps(str(amount or ""), ensure_ascii=False))
            .replace("/*ORDERNO*/", json.dumps(str(order_no or ""), ensure_ascii=False))
            .replace("/*PAIDAT*/", json.dumps(str(paid_at or ""), ensure_ascii=False))
            .replace("/*OPENID*/", json.dumps(str(openid or ""), ensure_ascii=False))
            .replace("/*NAME*/", json.dumps(str(name or ""), ensure_ascii=False))
            .replace("/*APPID*/", json.dumps(str(app_id or "507002"), ensure_ascii=False)))



JS_HISTORY_OPEN = r"""
(async () => {
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  const openid = /*OPENID*/;
  const device = /*DEVICE*/;
  const findInput = () => [...document.querySelectorAll('input')].find(i => (i.placeholder||'').includes('输入客户名'));
  const findRow = (kw) => {
    // 2026-12-10 用户规则：会话行按「搜索关键词」匹配，不强制要求设备号文本。
    // 搜 openid 后列表行显示的是客户昵称，用 openid 自己匹配不到，所以：
    // 先精确匹配 kw（设备号场景），再退而取搜索结果里唯一的客户行（openid场景）。
    const isInList = e => { const r = e.getBoundingClientRect(); return r.left < 420 && r.width > 30 && r.height > 10 && r.top > 30; };
    // 2026-12-13：客户名常是复合格式（"M81538891 9883481576"、"9530177213 83983820"），
    // 精确 === kw 匹配不到→误判"客户不存在"。改用客户名行的包含匹配。
    const nameBoxes = [...document.querySelectorAll('.customer-name-box,.customer-name')].filter(isInList);
    let nodes = nameBoxes.filter(e => (e.innerText||'').trim().includes(kw));
    if (!nodes.length) {
      // 兜底：全元素精确/包含匹配（兼容旧DOM结构）
      nodes = [...document.querySelectorAll('*')].filter(e => {
        const t=(e.innerText||'').trim();
        return isInList(e) && (t === kw || (t.includes(kw) && t.length < 60));
      });
    }
    if (!nodes.length && String(/*OPENID*/||'') === String(kw)) {
      // openid 搜索：结果列表应只有1个客户行。仅当恰好1行时才取（多行说明歧义，跳过防截错）
      const _cand = nameBoxes.filter(e => (e.innerText||'').trim().length > 0 && (e.innerText||'').trim().length < 120);
      if (_cand.length === 1) nodes = _cand;
    }
    const el = nodes.find(isInList);
    if (!el) return null;
    const r = el.getBoundingClientRect();
    return {x: Math.round(r.left + 20), y: Math.round(r.top + r.height/2)};
  };
  const waitRow = async (kw, tries) => {
    for (let i = 0; i < tries; i++) {
      const hit = findRow(kw);
      if (hit) return hit;
      await sleep(800);
    }
    return null;
  };
  const search = async (kw) => {
    const inp = findInput();
    if (!inp) return false;
    inp.focus();
    inp.value = kw;
    inp.dispatchEvent(new Event('input', {bubbles: true}));
    await sleep(300);
    inp.dispatchEvent(new KeyboardEvent('keydown', {key: 'Enter', code: 'Enter', keyCode: 13, which: 13, bubbles: true}));
    await sleep(2600);
    return true;
  };
  // 已接待列表默认就是历史会话，能搜到已结束的客户
  const appid = /*APPID*/ || '506998';
  const wantHash = '#/chat/history?wechatapp_id=' + appid;
  if (!location.hash.includes('/chat/history') || !location.hash.includes('wechatapp_id=' + appid)) {
    location.hash = wantHash;
    await sleep(2000);
  }
  // 2026-12-11：冷启动/SPA重载时搜索框渲染慢，2秒常不够→假"未就绪"→客户被误判找不到。
  // 轮询等待搜索框最多8秒。
  for (let _w=0; _w<16 && !findInput(); _w++) await sleep(500);
  if (!findInput()) return JSON.stringify({ok: false, error: '已接待搜索框未就绪'});
  for (const kw of [openid, device]) {
    if (!kw) continue;
    await search(kw);
    const hit = await waitRow(kw, 6);
    if (hit) return JSON.stringify({ok: true, x: hit.x, y: hit.y, via: kw === openid ? 'openid' : 'device'});
  }
  // 已接待里没有：客户可能还在「消息」列表（未结束会话）
  const menu = [...document.querySelectorAll('*')].find(e => (e.innerText||'').trim() === '消息' &&
    e.getBoundingClientRect().left < 90 && e.getBoundingClientRect().width < 110);
  if (menu) {
    menu.click();
    await sleep(2200);
    for (const kw of [openid, device]) {
      if (!kw) continue;
      await search(kw);
      const hit = await waitRow(kw, 6);
      if (hit) return JSON.stringify({ok: true, x: hit.x, y: hit.y, via: 'receive:' + (kw === openid ? 'openid' : 'device')});
    }
  }
  return JSON.stringify({ok: false, error: '已接待/消息列表均未找到该客户'});
})()"""


JS_SCROLL_PAY = r"""
(async () => {
  const orderNo = /*ORDERNO*/;
  const extra = /*SHIFT*/;                 // 额外保底下移（px）：测量补位之上再加，正常为 0
  const TIME_RE = /\d{1,2}:\d{2}:\d{2}/;
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  const normNo = s => String(s || '').replace(/[^A-Za-z0-9]/g, '').toLowerCase();
  const noPlain = normNo(orderNo);
  const nodes = [...document.querySelectorAll('*')];
  // 2026-12-06：同一客户可能有多条「款项说明」支付消息（多笔订单）。
  // 必须先按目标订单号精确选中那张卡片，否则 hits[hits.length-1] 会选错单，
  // 导致 hasOrder 用错卡片判定失败（6800468946 两笔单就是这种）。
  let hits = nodes.filter(e => {
    const t = normNo(e.textContent || '');
    return noPlain && (t.includes(noPlain) || (noPlain.length >= 14 && t.includes(noPlain.slice(-14))));
  });
  let pay = hits.length ? hits[hits.length - 1] : null;
  if (!pay) {
    // 兜底：订单号没精确命中（可能渲染差异），退回款项说明卡片
    hits = nodes.filter(e => /款项说明/.test(e.textContent || ''));
    pay = hits.length ? hits[hits.length - 1] : null;
  }
  if (!pay) return JSON.stringify({ok: false, error: '会话里找不到支付消息'});

  // 1) 这条消息的整块（含发送者+时间头）：优先 .item，其次向上找第一个带时间的容器
  let item = null;
  for (let n = pay; n && n !== document.body; n = n.parentElement) {
    const cls = (n.className || '').toString();
    const r = n.getBoundingClientRect();
    if (r.height > 24 && /(^|\s)item(\s|$)/.test(cls)) { item = n; break; }
  }
  if (!item) {
    for (let n = pay; n && n !== document.body; n = n.parentElement) {
      const cls = (n.className || '').toString();
      const r = n.getBoundingClientRect();
      if (/scroll|__panel|__view/.test(cls)) break;
      if (r.height > 24 && r.height < 760 && TIME_RE.test(n.innerText || '')) { item = n; break; }
    }
  }
  const block = item || pay;

  // 2) 头部时间行（「我 2026/12/03 23:35:41」/「黄天胜 12/01 02:56:00」）
  let header = null;
  for (const e of [block, ...block.querySelectorAll('*')]) {
    const t = (e.innerText || '').trim();
    const r = e.getBoundingClientRect();
    if (r.height > 0 && r.height <= 40 && t.length > 0 && t.length <= 46 && TIME_RE.test(t)) { header = e; break; }
  }
  // 有些布局把时间做成气泡外的独立一行：取紧贴气泡上方（120px 内）最近的一条
  if (!header) {
    let best = null, bestD = 1e9;
    const bt = block.getBoundingClientRect().top;
    for (const e of nodes) {
      if (block.contains(e)) continue;
      const t = (e.innerText || '').trim();
      if (!t || t.length > 46 || !TIME_RE.test(t)) continue;
      const r = e.getBoundingClientRect();
      if (r.height <= 0 || r.height > 40) continue;
      const d = bt - r.bottom;
      if (d >= -4 && d < 120 && d < bestD) { best = e; bestD = d; }
    }
    header = best;
  }

  // 3) 可视裁剪盒（消息区）：从整块往上第一个「裁切 + 高度受限」的祖先
  //    搜索页是 better-scroll（transform 位移，没有 scrollTop）；已接待页是原生 scroller
  let clip = null, scroller = null;
  for (let n = block.parentElement; n && n !== document.body; n = n.parentElement) {
    const cs = getComputedStyle(n);
    const r = n.getBoundingClientRect();
    const clipY = /(hidden|auto|scroll)/.test(cs.overflowY);
    if (clipY && r.height > 120 && r.height < innerHeight - 20) {
      if (!clip) clip = n;
      if (/(auto|scroll)/.test(cs.overflowY) && n.scrollHeight > n.clientHeight + 40) { scroller = n; break; }
    }
  }
  if (!clip) clip = document.body;
  const clipBox = () => clip.getBoundingClientRect();
  const visTop = () => clipBox().top + 6;
  const visBottom = () => clipBox().bottom - 2;
  const padHost = scroller || clip;

  // 4) 原生滚动：让整块落在可视区上 1/5（分两拍，压住会话页的「自动贴底」）
  if (scroller) {
    const aim = () => clipBox().top + Math.min(280, Math.max(130, clipBox().height * 0.22));
    for (let p = 0; p < 2; p++) {
      const cur = block.getBoundingClientRect().top;
      const want = aim();
      if (Math.abs(cur - want) > 20) scroller.scrollTop += (cur - want);
      await sleep(150);
    }
  }

  // 5) transform 位移通道（better-scroll）：整块被裁掉较多时先平移内容层
  if (!scroller && header) {
    const need0 = visTop() - header.getBoundingClientRect().top;
    if (need0 > 24) {
      let tEl = null;
      for (let n = block.parentElement; n && n !== clip; n = n.parentElement) {
        const tr = getComputedStyle(n).transform;
        if (tr && tr !== 'none') { tEl = n; break; }
      }
      if (tEl) {
        try {
          const m = new DOMMatrixReadOnly(getComputedStyle(tEl).transform);
          const delta = Math.min(700, Math.ceil(need0) + 6);
          tEl.dataset.wbShift = '1';
          tEl.dataset.wbTr = getComputedStyle(tEl).transform;
          tEl.style.transform = 'translate3d(' + m.m41 + 'px, ' + (m.m42 + delta) + 'px, 0)';
          await sleep(160);
        } catch (e) {}
      }
    }
  }

  // 6) 测量补位：时间行仍被裁掉时，用 paddingTop 把内容整体下推（不写死像素）
  let pad = Math.max(0, Number(extra) || 0);
  const applyPad = (v) => {
    try {
      padHost.style.paddingTop = v ? v + 'px' : '';
      padHost.dataset.wbShift = '1';
    } catch (e) {}
  };
  if (pad) applyPad(pad);
  for (let k = 0; k < 3; k++) {
    const need = header ? (visTop() - header.getBoundingClientRect().top) : 0;
    if (need <= 0) break;
    pad = Math.min(320, pad + Math.ceil(need) + 4);
    applyPad(pad);
    await sleep(120);
  }

  const pr = block.getBoundingClientRect();
  const hr = header ? header.getBoundingClientRect() : null;
  const txt = pay.innerText || '';
  const linkOk = !!(pay.querySelector && [...pay.querySelectorAll('a')].some(a => (a.href || '').includes(orderNo) || (a.textContent || '').includes(orderNo)));
  // 2026-12-06：订单号大小写/换行兼容（normNo/noPlain 在上方已定义）
  const txtPlain = normNo(txt);
  const orderHit = !!noPlain && (txtPlain.includes(noPlain) ||
    (noPlain.length >= 14 && txtPlain.includes(noPlain.slice(-14))));
  // 硬性条件：这条支付卡片必须是「当前登录账号」发出的
  let node = pay, mine = null;
  for (let i = 0; i < 10 && node.parentElement; i++) {
    node = node.parentElement;
    const cls = (node.className || '').toString();
    if (/\bitem\b/.test(cls)) { mine = /\bmine\b/.test(cls); break; }
  }
  if (mine === null) {
    const head = (pay.innerText || '').trim().slice(0, 12);
    if (/^我\s/.test(head)) mine = true;
  }
  const timeVisible = header
    ? (TIME_RE.test(header.innerText || '') && hr.top >= visTop() - 2 && hr.bottom <= visBottom())
    : null;
  return JSON.stringify({
    ok: true,
    mine: mine,
    hasOrder: orderHit || linkOk,
    hasTime: timeVisible,
    timeText: header ? (header.innerText || '').replace(/\s+/g, ' ').slice(0, 30) : '',
    pad: pad,
    via: scroller ? 'scrollTop' : 'transform',
    clipCls: (clip.className || '').toString().slice(0, 28),
    itemTop: Math.round(pr.top),
    headerTop: hr ? Math.round(hr.top) : null,
    visTop: Math.round(visTop()),
    text: txt.replace(/\s+/g, ' ').slice(0, 110)
  });
})()
"""


JS_CLICK_SEARCH_RESULT = r"""
(() => {
  const device = /*DEVICE*/;
  // 搜索结果行结构：.list-box > .list > (.mess / .user-name / .customer-name)
  // 必须点整行（.list-box/.list），点文字不会打开会话。
  const rows = [...document.querySelectorAll('.list-box, .list, li')].filter(e => {
    const r = e.getBoundingClientRect();
    const t = (e.innerText || '').trim();
    return t.includes(device) && r.left < 320 && r.width > 100 && r.height > 30 && r.height < 260 && r.top > 60;
  });
  if (rows.length) {
    const el = rows.sort((a, b) => a.getBoundingClientRect().height - b.getBoundingClientRect().height)[0];
    const r = el.getBoundingClientRect();
    // 点行内偏左（头像/名称区），避开右侧消息片段
    return JSON.stringify({ok: true, x: Math.round(r.left + 12), y: Math.round(r.top + r.height / 2),
      via: 'row', h: Math.round(r.height)});
  }
  // 兜底：任意含设备号的最小块
  const all = [...document.querySelectorAll('*')].filter(e => {
    const r = e.getBoundingClientRect();
    const t = (e.innerText || '').trim();
    return t.includes(device) && r.left < 320 && r.width > 40 && r.height > 14 && r.height < 260 && r.top > 60;
  });
  if (!all.length) return JSON.stringify({ok: false, error: '搜索结果里没有该客户'});
  const el = all.sort((a, b) => a.getBoundingClientRect().height - b.getBoundingClientRect().height)[0];
  const r = el.getBoundingClientRect();
  return JSON.stringify({ok: true, x: Math.round(r.left + 30), y: Math.round(r.top + r.height / 2), via: 'fallback'});
})()"""


def js_click_search_result(device: str) -> str:
    return JS_CLICK_SEARCH_RESULT.replace("/*DEVICE*/", json.dumps(str(device or ""), ensure_ascii=False))


def js_search_session_open(device: str, keyword: str = "") -> str:
    return (JS_SEARCH_SESSION_OPEN
            .replace("/*DEVICE*/", json.dumps(str(device or ""), ensure_ascii=False))
            .replace("/*KEYWORD*/", json.dumps(str(keyword or device or ""), ensure_ascii=False)))


def js_history_open(openid: str, device: str, appid: str = "") -> str:
    return (JS_HISTORY_OPEN
            .replace("/*OPENID*/", json.dumps(str(openid or ""), ensure_ascii=False))
            .replace("/*DEVICE*/", json.dumps(str(device or ""), ensure_ascii=False))
            .replace("/*APPID*/", json.dumps(str(appid or "506998"), ensure_ascii=False)))


def js_scroll_pay(order_no: str, shift: int = 0) -> str:
    return (JS_SCROLL_PAY
            .replace("/*ORDERNO*/", json.dumps(str(order_no or ""), ensure_ascii=False))
            .replace("/*SHIFT*/", str(int(shift or 0))))


def js_search_open(keyword: str, search_type: str = "1", shots_only: bool = False) -> str:
    js = (JS_SEARCH_OPEN
          .replace("/*KEYWORD*/", json.dumps(keyword, ensure_ascii=False))
          .replace("/*TYPE*/", json.dumps(search_type)))
    if shots_only:
        # 2026-12-09 补图快速模式：只打开第1个命中会话（目标客户），
        # 跳过 openid 补搜和最多6个会话的消息遍历——补图不需要读全部消息做归属判定。
        js = js.replace("if (oid && searchType !== '3') {", "if (false && oid && searchType !== '3') {")
        js = js.replace("for (const h of allHits.slice(0, 6)) {", "for (const h of allHits.slice(0, 1)) {")
    return js


def _staff_messages(messages: list[dict]) -> list[dict]:
    """只保留人工客服消息（is_customer != 1），客户提问不计入人工响应。"""
    return [m for m in messages if str(m.get("is_customer") or "") != "1"]


def _mark_blocked(cid: str, code: str, reason: str) -> None:
    """2026-12-14：拦截时回写 evidence.block_reason，弹窗据此排除死单。

    重新判定通过时必须清除该标记（由归属判定段的 evidence 覆盖写促成）。
    code 用英文短码，reason 用中文，便于排查。
    """
    try:
        from app import db as _db
        cand = _db.get_claim_candidate(TENANT, cid) or {}
        ev = dict(cand.get("evidence") or {})
        ev["block_reason"] = {"code": code, "reason": str(reason)[:120]}
        _db.update_claim_candidate_evidence(TENANT, cid, ev)
    except Exception:
        pass

# 用户 2026-11-30：截图最后一句必须是「引导续费」，纯答疑（如"最多支持8台设备"）不算。
RENEW_GUIDANCE_KEYWORDS = (
    "续费", "续订", "续期", "重新订购", "重新购买", "订购套餐", "购买套餐",
    "套餐到期", "到期了", "充值", "缴费", "下单", "重新验证", "订购", "购买",
)



# 普通订单的引导判定：实际话术多为「建议您尽快更换套餐」「建议直接下单购买」
# 「找到 XX 的套餐，建议下单」，原有关键词表覆盖不到，这里按动作词判定。
GUIDE_ACTION_WORDS = (
    "购买", "订购", "下单", "续费", "续订", "续期", "升级", "更换", "办理",
    "开通", "缴费", "充值", "补差", "换套餐", "选购", "拍下",
    # 实际话术写法更口语：重新订、订个、再订、订套餐、续上、补个差价
    "重新订", "再订", "订个", "订套", "续上", "续个", "补个", "补差价",
    "换新", "换个", "改套餐", "转套餐", "加套餐", "订一", "订购套餐",
)

# 2026-12-14：否定/解释语境含动作词不算引导（与 attribution.py 同步）
NEGATION_CONTEXT_WORDS = ("不能", "无法", "不支持", "没办法", "不行", "不可以", "解除")
POSITIVE_GUIDE_OVERRIDE = (
    "可以帮您", "可以帮你", "帮您办理", "帮你办理", "帮您登记", "帮您续",
    "请下单", "请购买", "去下单", "去购买", "给您办理", "给您登记",
)


def is_guide_loose(message: dict) -> bool:
    text = str(message.get("content") or message.get("Content") or "")
    if not text:
        return False
    if not any(w in text for w in GUIDE_ACTION_WORDS):
        return False
    # 否定/解释语境不算引导（除非有明确正向引导词覆盖）
    if any(n in text for n in NEGATION_CONTEXT_WORDS) and not any(p in text for p in POSITIVE_GUIDE_OVERRIDE):
        return False
    return True


def is_renew_guidance(message: dict) -> bool:
    text = str(message.get("content") or message.get("Content") or "")
    return any(k in text for k in RENEW_GUIDANCE_KEYWORDS)


JS_STAR_LIST = r"""(() => {
  const q = s => document.querySelector(s);
  const st = q('#app')?.__vue__?.$store?.state?.receive || {};
  const list = st.list || [];
  return JSON.stringify({
    ok: true,
    items: list.filter(f => String(f.is_star) === '1').slice(0, 200).map(f => ({
      openid: String(f.openid || ''),
      name: String(f.name || ''),
      nickName: String(f.nickName || ''),
      wechatapp_id: String(f.wechatapp_id || ''),
      real_open_id: String(f.real_open_id || ''),
      color: String(f.color || f.star_color || ''),
      lastChatTime: Number(f.last_chat_time || 0),
      unread: Number(f.unread || 0),
      lastMessage: String(f.last_chat_message || '').slice(0, 40)
    }))
  });
})()"""


# 会话列表是「滚动懒加载」：store.list 只含已加载的一页（约 29 条），
# 必须把 .__panel 翻到底才能拿到后面的客户。实测 29 → 58 → 82（服务端总数一致）。
JS_LIST_RAW = r"""(() => {
  const store = document.querySelector('#app') && document.querySelector('#app').__vue__.$store;
  const st = (store && store.state.receive) || {};
  const list = st.list || [];
  return JSON.stringify({
    ok: true,
    lable: st.lable || '',
    total: Number(st.all_totals || 0) || 0,
    items: list.map(f => ({
      openid: String(f.openid || ''),
      name: String(f.name || ''),
      nickName: String(f.nickName || ''),
      wechatapp_id: String(f.wechatapp_id || ''),
      real_open_id: String(f.real_open_id || ''),
      color: String(f.color || f.star_color || ''),
      is_star: String(f.is_star || ''),
      lastChatTime: Number(f.last_chat_time || 0),
      unread: Number(f.unread || 0),
      lastMessage: String(f.last_chat_message || '').slice(0, 40)
    }))
  });
})()"""

_SNAP: dict[str, dict] = {}   # 本轮星标的完整标量快照（Python 侧），页面重载也不丢

JS_DUMP_STARS = r"""(() => {
  const m = window.__wbStarMap || {};
  const out = {};
  Object.keys(m).forEach(k => {
    const f = m[k] || {};
    const o = {};
    Object.keys(f).forEach(kk => {
      const v = f[kk];
      if (v === null || ['string', 'number', 'boolean'].includes(typeof v)) o[kk] = v;
    });
    out[k] = o;
  });
  return JSON.stringify(out);
})()"""

JS_STASH_STARS = r"""(() => {
  const list = (document.querySelector('#app')?.__vue__?.$store?.state?.receive?.list) || [];
  const map = {};
  list.forEach(f => {
    if (String(f.is_star) === '1' && f.openid) map[String(f.openid)] = f;
  });
  window.__wbStarMap = map;
  return Object.keys(map).length;
})()"""

JS_CLICK_STAR_TAB = r"""(() => {
  // 这个标签是「切换」语义：再点一次已激活的「星标」会退回「全部」，
  // 导致扫到 0 个星标。用户 2026-11-30 也确认要「全部 → 星标」两次点击强制刷新。
  const tabs = Array.from(document.querySelectorAll('.list-filter-tab'));
  const all = tabs.find(e => (e.textContent || '').trim() === '全部');
  const star = tabs.find(e => (e.textContent || '').trim().startsWith('星标'));
  if (!star) return 0;
  if (all && all.classList.contains('active')) all.click();
  star.click();
  return 1;
})()"""

JS_ACTIVE_TAB = r"""(() => {
  const e = Array.from(document.querySelectorAll('.list-filter-tab.active'))[0];
  return e ? (e.textContent || '').trim() : '';
})()"""

# 只用 store.dispatch('switchFriend') 打开会话时，聊天视图和右侧「客户资料」iframe
# 都不会挂载（实测 iframe 数量恒为 0）。必须像人工一样点击左侧列表项，
# 组件才会真正渲染。这里按客户名在列表里滚动定位并点击。
JS_CLICK_STAR_ITEM = r"""(async () => {
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  const want = /*NAME*/;
  const openid = /*OPENID*/;
  const panel = document.querySelector('.__panel');
  if (!panel) return JSON.stringify({ok:false, reason:'no-panel'});
  const store = document.querySelector('#app')?.__vue__?.$store;
  // 左侧会话项是 div.list-item，客户名在 .customer-name 里（不是 li）
  const items = () => Array.from(panel.querySelectorAll('.list-item'));
  const nameOf = el => {
    const n = el.querySelector('.customer-name');
    return ((n ? n.textContent : el.textContent) || '').trim();
  };
  const hit = () => items().find(el => nameOf(el) === want)
                 || items().find(el => nameOf(el).includes(want)) || null;
  panel.scrollTop = 0;
  await sleep(400);
  let el = hit();
  for (let i = 0; !el && i < 80; i++) {
    const before = panel.scrollTop;
    if (before + panel.clientHeight >= panel.scrollHeight - 4) break;
    panel.scrollTop = Math.min(before + Math.round(panel.clientHeight * 0.8), panel.scrollHeight);
    panel.dispatchEvent(new Event('scroll', {bubbles: true}));
    await sleep(650);
    el = hit();
  }
  if (!el) return JSON.stringify({ok:false, reason:'会话不在左侧列表', total: items().length});
  el.click();
  for (let i = 0; i < 40; i++) {
    const f = (store?.state?.chat?.friend) || {};
    if (!openid || String(f.openid || '') === openid) return JSON.stringify({ok:true, name:String(f.name||'')});
    await sleep(150);
  }
  const f = (store?.state?.chat?.friend) || {};
  return JSON.stringify({ok:false, reason:'点击后会话未切换', current:String(f.openid||''), want:openid});
})()"""

JS_READ_CHAT = r"""(() => {
  const store = document.querySelector('#app')?.__vue__?.$store;
  if (!store) return JSON.stringify({ok:false, error:'no-store'});
  const chatNow = store.state.chat || {};
  const f = chatNow.friend || {};
  const messages = (chatNow.messages || []).map(m => ({
    MsgId: String(m.MsgId || ''),
    FromUserName: String(m.FromUserName || ''),
    ToUserName: String(m.ToUserName || ''),
    MsgType: String(m.MsgType || ''),
    create_time_msec: Number(m.create_time_msec || 0) || (Number(m.create_time || 0) * 1000),
    content: String(typeof m.content === 'string' ? m.content : (m.Content || '')),
    is_customer: String(m.is_customer || (m.FromUserName === f.openid ? 1 : 0)),
    mine: !!m.mine,
    kefu_name: String(m.kefu_name || ''),
    display_name: String(m.name || '')
  }));
  const loginUser = store.state.user || {};
  return JSON.stringify({
    ok: true, openid: String(f.openid || ''), name: String(f.name || ''), messages,
    staff_id: String(chatNow.staffId || chatNow.currentStaffId || loginUser.user_id || ''),
    login_staff_id: String(loginUser.user_id || ''),
    login_staff_name: String(loginUser.user_name || loginUser.name || '')
  });
})()"""

JS_SCROLL_TOP = r"""(() => {
  const p = document.querySelector('.__panel');
  if (!p) return 'no-panel';
  p.scrollTop = 0;
  return 'ok';
})()"""

JS_SCROLL_STEP = r"""(() => {
  const p = document.querySelector('.__panel');
  if (!p) return JSON.stringify({ok: false});
  const before = p.scrollTop;
  p.scrollTop = Math.min(before + Math.round(p.clientHeight * 0.8), p.scrollHeight);
  p.dispatchEvent(new Event('scroll', {bubbles: true}));
  return JSON.stringify({ok: true, moved: p.scrollTop > before});
})()"""

JS_SCROLL_BOTTOM = r"""(() => {
  const p = document.querySelector('.__panel');
  if (!p) return JSON.stringify({ok: false, reason: 'no-panel'});
  const before = p.scrollTop;
  p.scrollTop = p.scrollHeight;
  p.dispatchEvent(new Event('scroll', {bubbles: true}));
  return JSON.stringify({ok: true, moved: p.scrollTop > before,
                         top: Math.round(p.scrollTop), height: p.scrollHeight});
})()"""


JS_OPEN_STAR = r"""(async () => {
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  const q = s => document.querySelector(s);
  const openid = /*OPENID*/;
  const snapshot = /*SNAPSHOT*/;
  const store = q('#app')?.__vue__?.$store;
  const list = store?.state?.receive?.list || [];
  let f = list.find(x => String(x.openid) === openid);
  if (!f) {
    // 列表会被重置（切换客户后回到第一页）：先用页面快照，再用 Python 侧注入的快照
    const snap = (window.__wbStarMap || {})[openid];
    if (snap) f = snap;
  }
  if (!f && snapshot) f = snapshot;
  if (!f) return JSON.stringify({ok:false, error:'星标会话未找到'});
  const chat = () => (store.state.chat || {});
  const belongs = m => {
    const from = String(m.FromUserName || ''), to = String(m.ToUserName || '');
    return from === openid || to === openid;
  };
  try { await store.dispatch('switchFriend', f); }
  catch (e) { return JSON.stringify({ok:false, error:'切换会话失败:'+String(e).slice(0,150)}); }

  // 1) 等 store 当前会话真的切过去（不整页重载，单客户耗时从 ~55s 降到几秒）
  let matched = false;
  for (let i = 0; i < 40; i++) {
    const cur = chat().friend || {};
    if (String(cur.openid || '') === openid) { matched = true; break; }
    await sleep(150);
  }
  if (!matched) return JSON.stringify({ok:false, stale:true, error:'会话未切换'});

  // 2) 等消息归属本会话且长度稳定（长度不再增长才算加载完，避免读到半截消息导致归属判错）
  let lastLen = -1, stable = 0;
  for (let i = 0; i < 60; i++) {
    const ms = chat().messages || [];
    if (ms.length && ms.some(belongs)) {
      stable = ms.length === lastLen ? stable + 1 : 0;
      lastLen = ms.length;
      if (stable >= 3) break;          // 连续 3 次（约 600ms）长度不变
    } else if (!ms.length && i > 4) {
      break;                            // 空会话：等 0.6s 仍空，按无消息处理
    }
    await sleep(200);
  }
  let msgs = chat().messages || [];
  if (msgs.length && !msgs.some(belongs)) {
    return JSON.stringify({ok:false, stale:true, error:'会话内容未刷新'});
  }

  // 3) 星标客户常是已结束会话：没有消息时拉离线历史（最多等 3s，拿不到就下一轮再试）
  if (!msgs.length) {
    try { await store.dispatch('getOfflineMessage',
      {openid: f.openid, wechatapp_id: f.wechatapp_id}); } catch (e) {}
    let prev = -1;
    for (let i = 0; i < 20; i++) {
      const n = (chat().messages || []).length;
      if (n && n === prev) break;
      prev = n;
      await sleep(200);
    }
    msgs = chat().messages || [];
  }
  await sleep(300);
  const chatNow = chat();
  const messages = (chatNow.messages || []).map(m => ({
    MsgId: String(m.MsgId || ''),
    FromUserName: String(m.FromUserName || ''),
    ToUserName: String(m.ToUserName || ''),
    MsgType: String(m.MsgType || ''),
    create_time_msec: Number(m.create_time_msec || 0) || (Number(m.create_time || 0) * 1000),
    content: String(typeof m.content === 'string' ? m.content : (m.Content || '')),
    is_customer: String(m.is_customer || (m.FromUserName === openid ? 1 : 0)),
    mine: !!m.mine,
    kefu_name: String(m.kefu_name || ''),
    display_name: String(m.name || '')
  }));
  const loginUser = store?.state?.user || {};
  return JSON.stringify({
    ok: true, openid, name: String(f.name || ''), messages,
    staff_id: String(chatNow.staffId || chatNow.currentStaffId || loginUser.user_id || ''),
    login_staff_id: String(loginUser.user_id || ''),
    login_staff_name: String(loginUser.user_name || loginUser.name || '')
  });
})()"""


def _open_star_js(openid: str, snapshot: dict | None = None) -> str:
    js = JS_OPEN_STAR.replace("/*OPENID*/", json.dumps(openid, ensure_ascii=False))
    return js.replace("/*SNAPSHOT*/", json.dumps(snapshot, ensure_ascii=False) if snapshot else "null")


def _device_tokens(messages: list[dict]) -> list[str]:
    """从聊天消息中提取设备号/手机号候选（长号优先）。"""
    import re
    tokens: list[str] = []
    for m in messages:
        text = str(m.get("content") or "")
        tokens.extend(re.findall(r"\d{6,20}", text))
    return sorted(dict.fromkeys(tokens), key=len, reverse=True)


def _name_tokens(name: str) -> list[str]:
    """星标名拆成可查售后的号码：空格、斜杠、逗号、分号都可能分隔多个号码。"""
    import re
    raw = re.split(r"[\s,，;；/、]+", str(name or ""))
    out: list[str] = []
    for part in raw:
        token = part.strip()
        if len(token) < 5 or not any(ch.isdigit() for ch in token):
            continue
        if token not in out:
            out.append(token)
    return out or [str(name or "").strip()]


def _zhima_identity(device: str, order_no: str = "") -> dict:
    """用芝麻桌面端只读订单把设备号映射为 starFix 需要的 o-format openid/app_id。

    星标列表里的 openid 是 wmBa…/wmLB… 形态，取消星标接口要用 o… 形态，
    这里只读查询、不写外部系统。
    """
    device = str(device or "").strip()
    if not device:
        return {}
    try:
        zl = ZhimaLocalConnector(load_connector_config().get("zhima_local"))
        if not zl.authenticate().get("ok"):
            return {}
        r = zl.lookup_order_identity(device, order_no)
    except Exception:
        return {}
    if r.get("ok") and r.get("openid"):
        return {"openid": str(r["openid"]), "app_id": str(r.get("app_id") or ""),
                "card_id": str(r.get("card_id") or ""), "source": "zhima_local"}
    return {}


def _match_candidate(tokens: list[str], rows: list[dict]) -> dict | None:
    """用聊天里的设备号匹配本地候选（短号需精确，长号可包含）。"""
    for tok in tokens:
        for row in rows:
            facts = row.get("facts") or {}
            vals = [str(row.get("device_no") or "")]
            vals += [str(facts.get(k) or "") for k in
                     ("order_vcode", "card_vcode", "order_iccid", "order_phone", "card_phone")]
            for v in vals:
                if not v:
                    continue
                if tok == v or (len(tok) >= 8 and (tok in v or v in tok)):
                    return row
    return None


# 阻断实时会话推送：后台页卡的 socket 会不断把当前会话切成别的客户，
# 导致 switchFriend 后立刻被覆盖、截图错人。加载前禁用 WebSocket 即可稳定停留目标客户。
DISABLE_WS_JS = r"""Object.defineProperty(window,'WebSocket',{
  value: class { constructor(){} send(){} close(){} addEventListener(){} removeEventListener(){} },
  writable:false
});'ok'"""


READY_JS = ("(()=>{const st=document.querySelector('#app')?.__vue__?.$store?.state?.receive;"
            "return !!document.querySelector('.list-filter-tab') && ((st?.list||[]).length>0)})()")


async def _wait_chat_ready(client: cdp.CDP, timeout: int = 40) -> bool:
    # 导航/刷新过程中 evaluate 会阻塞到 CDP 默认 60s 超时，必须单独限时，
    # 否则一次「等就绪」能耗掉几分钟。
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            if await asyncio.wait_for(client.evaluate(READY_JS), timeout=6) is True:
                return True
        except Exception:
            pass
        await asyncio.sleep(1)
    return False


async def _new_star_tab(port: int, chat_url: str, no_realtime: bool = False) -> tuple[cdp.CDP, str]:
    """开一个同会话后台页卡并等会话列表就绪。no_realtime 时禁用 WebSocket 防会话串台。"""
    ws_url, target_id = await cdp.create_background_tab(port, chat_url)
    client = cdp.CDP(ws_url)
    if no_realtime:
        await client._call("Page.addScriptToEvaluateOnNewDocument", {"source": DISABLE_WS_JS})
        await client._call("Page.reload", {"ignoreCache": False})
        await asyncio.sleep(5)
    # 关键：Electron 后台页卡默认视口很小，聊天区会被挤成客户资料面板，截图不奏效。
    await client.maximize()
    await _wait_chat_ready(client)
    return client, target_id


async def _ensure_star_tab(client: cdp.CDP, *, min_items: int = 10, timeout: float = 40) -> bool:
    """确认左侧筛选停在「星标」且列表已回满。

    整页刷新后筛选会重置回「全部」，此时列表里没有星标客户，
    后续按 openid 打开会话必然失败（聊天区和资料面板都不会渲染）。
    """
    try:
        cur = str(await client.evaluate(JS_ACTIVE_TAB) or "")
    except Exception:
        cur = ""
    if not cur.startswith("星标"):
        await client.evaluate(JS_CLICK_STAR_TAB)
    probe = JS_LIST_RAW
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            raw = await client.evaluate(probe)
            data = json.loads(raw) if isinstance(raw, str) else (raw or {})
            if len(data.get("items") or []) >= min_items:
                return True
        except Exception:
            pass
        await asyncio.sleep(0.5)
    return False


async def _reload_star_tab(client: cdp.CDP) -> None:
    """复用同一个后台页卡切客户：只刷新重置，绝不新开窗口。"""
    await client._call("Page.reload", {"ignoreCache": False})
    await asyncio.sleep(4)
    await client.maximize()
    await _wait_chat_ready(client)
    # 刷新会把筛选重置为「全部」，必须重新点回「星标」，否则列表里没有目标客户
    await _ensure_star_tab(client)


async def _open_star_dom(client: cdp.CDP, openid: str, name: str = "") -> dict:
    """像人工一样点击左侧列表项打开会话（只有这样才能挂载客户资料 iframe）。"""
    if not name:
        name = str((_SNAP.get(openid) or {}).get("name") or "")
    if not name:
        return {"ok": False, "reason": "缺客户名，无法定位列表项"}
    await _ensure_star_tab(client)
    js = (JS_CLICK_STAR_ITEM
          .replace("/*NAME*/", json.dumps(name, ensure_ascii=False))
          .replace("/*OPENID*/", json.dumps(openid, ensure_ascii=False)))
    raw = await client.evaluate(js)
    try:
        return json.loads(raw) if isinstance(raw, str) else (raw or {})
    except Exception:
        return {"ok": False, "reason": str(raw)[:200]}


async def _open_list_item_dom(client: cdp.CDP, openid: str, name: str) -> dict:
    """在当前会话列表（不切 tab）按客户名 DOM 点击打开会话。

    导入客户常不在星标列表，_open_star_dom 会强制切回星标导致找不到；
    列表懒加载只认真实滚轮事件（scrollTop 赋值不触发），所以用 CDP mouseWheel
    边滚边找，找到后像人工一样点击列表项。
    """
    if not name:
        return {"ok": False, "reason": "缺客户名"}
    # 只查当前已加载的列表项并点击（不内部滚动，滚动由 Python 侧滚轮控制，
    # 否则 scrollTop 赋值会把列表滚到底却不触发懒加载）
    js_find = """(async () => {
      const want = /*NAME*/, openid = /*OPENID*/;
      const store = document.querySelector('#app')?.__vue__?.$store;
      const items = () => Array.from(document.querySelectorAll('.list-item'));
      const nameOf = el => {
        const n = el.querySelector('.customer-name');
        return ((n ? n.textContent : el.textContent) || '').trim();
      };
      const el = items().find(e => nameOf(e) === want)
              || items().find(e => nameOf(e).includes(want)) || null;
      if (!el) return JSON.stringify({ok:false, reason:'会话不在已加载列表',
        sampleNames: items().slice(0,12).map(nameOf)});
      el.click();
      for (let i = 0; i < 40; i++) {
        const f = (store?.state?.chat?.friend) || {};
        if (!openid || String(f.openid || '') === openid) return JSON.stringify({ok:true});
        await new Promise(r => setTimeout(r, 150));
      }
      return JSON.stringify({ok:false, reason:'点击后会话未切换'});
    })()"""
    js_find = (js_find
               .replace("/*NAME*/", json.dumps(name, ensure_ascii=False))
               .replace("/*OPENID*/", json.dumps(openid, ensure_ascii=False)))
    raw = await client.evaluate(js_find)
    try:
        result = json.loads(raw) if isinstance(raw, str) else (raw or {})
    except Exception:
        return {"ok": False, "reason": str(raw)[:200]}
    if result.get("ok"):
        return result
    # 列表懒加载：用真实滚轮翻页，每翻一页找一次
    rect_raw = await client.evaluate(
        "(()=>{const p=document.querySelector('.__panel');if(!p)return '';"
        "const r=p.getBoundingClientRect();"
        "return JSON.stringify({x:Math.round(r.x+r.width/2),y:Math.round(r.y+r.height/2)})})()")
    try:
        rect = json.loads(rect_raw) if isinstance(rect_raw, str) and rect_raw else {}
    except Exception:
        rect = {}
    wx, wy = int(rect.get("x") or 300), int(rect.get("y") or 500)
    print(f"[_open_list_item_dom] 滚轮坐标 wx={wx} wy={wy} rect={rect}", file=sys.stderr, flush=True)
    sample = []
    for _page in range(20):
        for _w in range(2):
            await client._call("Input.dispatchMouseEvent", {
                "type": "mouseWheel", "x": wx, "y": wy,
                "deltaX": 0, "deltaY": 900, "modifiers": 0})
            await asyncio.sleep(0.25)
        await asyncio.sleep(0.4)
        raw = await client.evaluate(js_find)
        try:
            result = json.loads(raw) if isinstance(raw, str) else (raw or {})
        except Exception:
            continue
        if result.get("ok"):
            print(f"[_open_list_item_dom] 滚轮第 {_page + 1} 页找到客户", file=sys.stderr, flush=True)
            return result
        if not sample:
            sample = result.get("sampleNames") or []
    result["sampleNames"] = sample
    return result


async def _read_chat(client: cdp.CDP) -> dict:
    """读当前会话（不切会话、不触发重载），供点击打开后取消息用。"""
    raw = await client.evaluate(JS_READ_CHAT)
    try:
        return json.loads(raw) if isinstance(raw, str) else (raw or {})
    except Exception:
        return {"ok": False, "error": str(raw)[:200]}


async def _pin_viewport(client: cdp.CDP, width: int = 1920, height: int = 996) -> tuple[int, int]:
    """把视口钉回设计尺寸；Electron 刷新后 DPR 覆盖会丢，尺寸漂了截图版式就变。

    外部浏览器被缩放（devicePixelRatio ≠ 1）时不能改视口：CDP 的
    setDeviceMetricsOverride 与浏览器 zoom 叠加后 captureScreenshot 直接抓不到帧。
    这种情况保持原视口，靠截图后裁白（trim_blank）保证凭证观感。
    """
    try:
        dpr = await client.evaluate("window.devicePixelRatio || 1")
    except Exception:
        dpr = 1
    if isinstance(dpr, (int, float)) and dpr > 0 and abs(dpr - 1) > 0.02:
        return width, height
    try:
        raw = await client.evaluate("JSON.stringify([innerWidth,innerHeight])")
        cur = json.loads(raw) if isinstance(raw, str) else (raw or [])
    except Exception:
        cur = []
    if len(cur) == 2 and int(cur[0]) == width and int(cur[1]) == height:
        return int(cur[0]), int(cur[1])
    await client.maximize(width, height)
    await asyncio.sleep(0.6)
    try:
        raw = await client.evaluate("JSON.stringify([innerWidth,innerHeight])")
        cur = json.loads(raw) if isinstance(raw, str) else (raw or [])
    except Exception:
        cur = []
    if len(cur) == 2:
        return int(cur[0]), int(cur[1])
    return 0, 0


class _FrameCtx:
    """iframe 没出现在 /json target 列表时的兜底：在指定 frame 里执行 JS。"""

    def __init__(self, client: cdp.CDP, frame_id: str, context_id: int):
        self._client = client
        self._frame_id = frame_id
        self._ctx = context_id

    async def evaluate(self, expr: str):
        res = await self._client._call("Runtime.evaluate", {
            "expression": expr, "contextId": self._ctx,
            "awaitPromise": True, "returnByValue": True})
        if "exceptionDetails" in res:
            return {"error": str(res["exceptionDetails"])[:300]}
        return (res.get("result") or {}).get("value")


def _walk_frames(node: dict):
    fr = (node or {}).get("frame") or {}
    yield fr
    for child in (node or {}).get("childFrames") or []:
        yield from _walk_frames(child)


async def _find_iframe(port: int, openid_base: str, timeout: float = 12,
                       page: cdp.CDP | None = None):
    """找目标客户资料 iframe（URL openid 是去掉 .channel 后缀的）。

    两条路：优先 /json 里的 iframe target；拿不到时（Electron 有时不暴露）
    退回 Page.getFrameTree，在 frame 的独立世界里执行，后续调用方式一致。
    """
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            targets = json.loads(opener.open(f"http://127.0.0.1:{port}/json", timeout=2).read().decode())
            for t in targets:
                # 2026-12-12：资料面板可能是 login.html（未登录客户，如9570437371），
                # 必须一并接受，否则永远找不到iframe→跳过有业绩的客户。
                _u = t.get("url", "")
                if (t.get("type") == "iframe"
                        and ("xiaokefu/index.html" in _u or "xiaokefu/login.html" in _u)
                        and openid_base in _u and t.get("webSocketDebuggerUrl")):
                    return cdp.CDP(t["webSocketDebuggerUrl"])
        except Exception:
            pass
        if page is not None:
            try:
                tree = await page._call("Page.getFrameTree", timeout=8, retries=1)
                for fr in _walk_frames(tree.get("frameTree") or {}):
                    url = str(fr.get("url") or "")
                    if ("xiaokefu/index.html" not in url and "xiaokefu/login.html" not in url) or openid_base not in url:
                        continue
                    world = await page._call("Page.createIsolatedWorld", {
                        "frameId": fr.get("id"), "worldName": "wb-order-panel",
                        "grantUniveralAccess": True}, timeout=8, retries=1)
                    ctx = world.get("executionContextId")
                    if ctx:
                        return _FrameCtx(page, str(fr.get("id") or ""), int(ctx))
            except Exception:
                pass
        await asyncio.sleep(0.5)
    return None


JS_RECHARGE_ORDER = r"""(async () => {
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  const qa = () => Array.from(document.querySelectorAll('*'));
  const amount = /*AMOUNT*/;
  const paidAt = /*PAIDAT*/;
  const orderNo = /*ORDERNO*/;
  // 1) 点「充值订单」tab（不限定 DIV：可能是 SPAN/LI/带子元素的容器）
  const tab = qa().find(e => {
    const t = (e.textContent||'').trim();
    if (t !== '充值订单') return false;
    const r = e.getBoundingClientRect();
    return r.width > 0 && r.width < 200 && r.height > 8 && r.height < 60;
  });
  if (!tab) return JSON.stringify({ok:false, error:'找不到充值订单 tab'});
  tab.click();
  await sleep(1500);
  // 验证 tab 真的切过去了：页面上要出现订单行 <li class=recordText/recordList>
  const tabCheck = qa().filter(e => e.tagName === 'LI' && e.querySelector('.recordText') && e.querySelector('.recordList'));
  if (!tabCheck.length) return JSON.stringify({ok:false, error:'点了充值订单tab但没出现订单行（tab未激活或面板未加载）'});
  // 2) 定位订单行：<li> 内含 .recordText(金额) 与 .recordList(订单号/充值时间)
  const lis = qa().filter(e => e.tagName === 'LI' && e.querySelector('.recordText') && e.querySelector('.recordList'));
  let li = null;
  const datePart = String(paidAt || '').slice(0, 10);
  // 优先按订单号精确匹配（同金额同日期多单时唯一区分）——审核要求点开的是「本单」
  if (orderNo) {
    li = lis.find(e => (e.textContent||'').includes(String(orderNo))) || null;
    // 2026-12-10：删掉 loose 模糊兜底——它会匹配到页面任意含订单号的元素（如聊天记录），
    // 点开错误会话/订单。只认真实订单行 <li class=recordText/recordList>。
  }
  if (!li) {
    for (const item of lis) {
      const text = item.textContent || '';
      const amountOk = text.includes(String(amount));
      const timeOk = !datePart || text.includes(datePart) || text.includes(datePart.slice(5));
      if (amountOk && timeOk) { li = item; break; }
    }
  }
  if (!li) {
    li = lis.find(e => (e.textContent||'').includes(String(amount))) || null;
  }
  // 2026-12-10：删掉金额 loose 兜底——「79.9」会匹配客户资料里其他数字导致点错单。
  if (!li) return JSON.stringify({ok:false, error:'找不到金额+付款时间匹配的订单行', amount, paidAt, orderNo, rows: lis.length});
  // 3) 点 recordListText 展开详情（里面有订单号、充值时间）
  const expander = li.querySelector('.recordListText')
    || [...li.querySelectorAll('*')].find(e => /展开|详情|查看/.test((e.textContent||'').trim()) && (e.textContent||'').trim().length < 8)
    || li;
  expander.click();
  await sleep(900);
  const detail = li.querySelector('.recordList');
  if (detail) { detail.style.display = 'block'; }
  // 滚动面板让展开的订单详情（订单号/充值时间）完整可见
  try {
    const box = document.querySelector('.rechargeBox') || document.querySelector('.menuContent');
    if (box) { box.scrollTop = box.scrollHeight; }
  } catch (e) {}
  await sleep(500);
  const detailText = (detail?.textContent || '').replace(/\s+/g, ' ').trim();
  const rowText = (li.querySelector('.recordText')?.textContent||'').trim();
  const txt = document.body.innerText || '';
  const rowFull = (li.textContent||'').replace(/\s+/g,' ').trim();
  // 2026-12-08：订单号体系不同（售后 MH... vs 客服面板 TGYMT.../9900号），
  // 只靠订单号匹配会永远 false。改用「订单号 或 (金额+日期都在该行)」双通道匹配：
  // 金额与付款日期同时命中才认，避免双设备号客户截到另一个号的旧单。
  const amountHit = String(amount) && (rowFull.includes(String(amount)) || detailText.includes(String(amount)));
  const datePart2 = String(paidAt || '').slice(0, 10);
  const dateHit = datePart2 && (rowFull.includes(datePart2) || detailText.includes(datePart2)
                 || rowFull.includes(datePart2.slice(5)) || detailText.includes(datePart2.slice(5)));
  const orderHit = !!orderNo && (detailText.includes(String(orderNo)) || rowFull.includes(String(orderNo)));
  // 2026-12-10 严格化：必须点开「本单」。优先订单号命中展开详情；
  // 无订单号时才退到金额+日期（且必须在订单行内，不能是页面任意位置）。
  const matched = orderHit || (!orderNo && !!amountHit && !!dateHit);
  return JSON.stringify({
    ok: true, amount, paidAt, orderNo,
    rowText: rowText.slice(0,120),
    detail: detailText.slice(0,400),
    hasOrderNo: /MH\d{15,}/.test(detailText),
    amountHit: !!amountHit, dateHit: !!dateHit, orderHit: !!orderHit,
    matched: matched,
    tail: txt.slice(-600)
  });
})()"""


# 把聊天记录滚到「付款前最后一条客服消息」——用户要求截图里最后一句时间早于支付时间
# 关键：界面上的消息时间文案是「09/28 17:48:52」（无年份），靠文本正则永远匹配不到完整时间，
# 会把有聊天记录的会话误判成「付款前没有可见消息」。所以优先用 store 的 MsgId→毫秒映射取时间，
# DOM 的 class 正好是 message-id-<MsgId>，一一对应。
JS_SCROLL_TO_PAYMENT = r"""(async () => {
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  const paidAt = /*PAIDAT*/;
  const msgTime = /*MSGTIME*/ || {};
  const msgFrom = /*MSGFROM*/ || {};
  const loginId = /*LOGINID*/ || '';       // 当前登录的芝麻客服 user_id
  const customerId = /*CUSTOMERID*/ || ''; // 客户 openid
  const guidanceIds = /*GUIDANCE*/ || {};   // 登录账号的引导续费消息 MsgId
  const guideTexts = /*GUIDETEXTS*/ || [];   // 引导话术文本（翻页消息 MsgId 映射失效时兜底）
  const qa = () => Array.from(document.querySelectorAll('*'));
  // 真正的滚动容器是 .__panel（.scroll-view-content 是内容容器，不滚动）
  const box = document.querySelector('.__panel') || document.querySelector('.scroll-view-content');
  if (!box) return JSON.stringify({ok:false, error:'找不到聊天滚动容器'});
  const payMs = new Date(String(paidAt).replace(/-/g,'/')).getTime() || 0;
  const payYear = String(paidAt).slice(0,4) || String(new Date().getFullYear());
  const norm = s => String(s||'').replace(/[-/]/g,'-').slice(0,19);
  const pay = norm(paidAt);
  // 元素时间：MsgId 映射优先，其次文本（兼容带年份与「MM/DD HH:MM:SS」两种写法）
  const timeOf = el => {
    const cls = String(el.className || '');
    const m = cls.match(/message-id-(\S+)/);
    if (m && msgTime[m[1]]) return Number(msgTime[m[1]]);
    const txt = el.textContent || '';
    const t1 = txt.match(/(20\d{2})[-/](\d{2})[-/](\d{2})\s+(\d{2}:\d{2}:\d{2})/);
    if (t1) return new Date(t1[1] + '/' + t1[2] + '/' + t1[3] + ' ' + t1[4]).getTime();
    const t2 = txt.match(/(\d{2})\/(\d{2})\s+(\d{2}:\d{2}:\d{2})/);
    if (t2) return new Date(payYear + '/' + t2[1] + '/' + t2[2] + ' ' + t2[3]).getTime();
    return 0;
  };
  const nodes = () => qa().filter(e => String(e.className).includes('message-id-'));
  // 2026-12-06：每次运行前先重置所有节点 display。
  // 否则重试/多轮累积的 display:none 会把本该显示的引导消息也藏掉，
  // 导致 findLast 只能选到「麻烦了哈」这类非引导消息。
  for (const el of nodes()) el.style.display = '';
  // 关键：隐藏付款时间之后的所有消息；并隐藏「不是当前登录账号」的客服消息。
  // 用户 2026-11-30：聊天记录只看登录账号的名称，别的客服名字（如 810182113/许雨欣）不算业绩证据。
  let hidden = 0, hiddenOtherStaff = 0;
  for (const el of nodes()) {
    const m = String(el.className || '').match(/message-id-(\S+)/);
    const from = m ? String(msgFrom[m[1]] || '') : '';
    const t = timeOf(el);
    if (t && payMs && t >= payMs) { el.style.display = 'none'; hidden++; continue; }
    if (from && from !== customerId && from !== loginId) {
      el.style.display = 'none'; hiddenOtherStaff++;
    }
  }
  const msgIdOf = el => {
    const m = String(el.className || '').match(/message-id-(\S+)/);
    return m ? m[1] : '';
  };
  const findLast = () => {
    let el = null, ms = 0, gEl = null, gMs = 0;
    const allNodes = nodes();
    for (let idx = 0; idx < allNodes.length; idx++) {
      const e = allNodes[idx];
      if (e.style.display === 'none') continue;
      const id = msgIdOf(e);
      // 2026-12-06：MsgId 映射对翻页历史消息常失效，改用话术文本匹配兜底。
      // 文本匹配命中即认定为引导（导语句子用户已确认）。
      // 消息正文常在子节点里，textContent 可能只有「我」，用 innerText + textContent 合并
      const etxt = ((e.innerText || '') + ' ' + (e.textContent || '')).replace(/\s+/g, '');
      const textHit = guideTexts.length > 0 && guideTexts.some(g => etxt.includes(g.replace(/\s+/g,'').slice(0,20)));
      const isGuide = !!guidanceIds[id] || textHit;
      let t = timeOf(e);
      if (!t && isGuide && msgTime[id]) t = Number(msgTime[id]);
      if (!t) {
        if (isGuide) t = idx + 1;   // 兜底伪时间：DOM 序号（越靠后越新）
        else continue;
      }
      if (payMs && t >= payMs && !isGuide) continue;
      if (t > ms) { el = e; ms = t; }
      // 用户 2026-11-30：截图最后一句必须是引导续费，不能只是答疑
      if (isGuide && t > gMs) { gEl = e; gMs = t; }
    }
    return gEl ? {el: gEl, ms: gMs} : {el, ms};
  };
  // 2026-12-06：虚拟滚动只渲染可视区节点。必须从顶到底逐段滚动，
  // 让所有历史消息（含注入的引导）都渲染过一遍，否则引导节点不在 DOM 里。
  // 记录滚动过程中见过的最大消息节点数，确保完整加载。
  const totalH = box.scrollHeight;
  for (let pos = 0; pos <= totalH; pos += 600) {
    box.scrollTop = pos;
    await sleep(120);
  }
  box.scrollTop = 0;
  await sleep(300);
  let {el: last, ms: lastMs} = findLast();
  // 2026-12-06：有引导话术但 DOM 里没匹配到引导节点时，反复滚顶找引导。
  // 绝不接受「非引导消息」作为定位结果——那会截出上月老消息的错误证据。
  const hasGuideText = guideTexts.length > 0;
  const guideVisible = () => nodes().some(e => {
    if (e.style.display === 'none') return false;
    const t = (e.innerText || '') + ' ' + (e.textContent || '');
    const tt = t.replace(/\s+/g, '');
    return guideTexts.some(g => tt.includes(g.replace(/\s+/g,'').slice(0,20)));
  });
  for (let i = 0; i < 8 && hasGuideText && !guideVisible(); i++) {
    box.scrollTop = 0;
    await sleep(500);
    ({el: last, ms: lastMs} = findLast());
  }
  // 仍找不到就再滚顶试几次（兼容渲染慢的情况）
  for (let i = 0; i < 5 && !last; i++) {
    box.scrollTop = 0;
    await sleep(500);
    ({el: last, ms: lastMs} = findLast());
  }
  if (!last) {
    return JSON.stringify({ok:false, error:'付款前没有可见消息（仅当前登录账号与客户）', pay,
      payMs, domNodes: nodes().length, mapped: Object.keys(msgTime).length, loginId});
  }
  // 让付款前最后一条消息落在可视区底部：先滚到底再 scrollIntoView 定位
  box.scrollTop = box.scrollHeight;
  await sleep(200);
  last.scrollIntoView({block:'end'});
  await sleep(300);
  // 微调（用户 2026-11-28 05:54 验收通过的版本）：向下 +45px
  box.scrollTop = box.scrollTop + 45;
  await sleep(250);
  // 校验：画面内的每条消息（客户+客服）时间都必须 < 付款时间；仍有付款后消息就继续上滚
  for (let i = 0; i < 12; i++) {
    const br = box.getBoundingClientRect();
    const bad = nodes().filter(e => {
      const r = e.getBoundingClientRect();
      return r.height > 0 && r.bottom > br.top && r.top < br.bottom;
    }).filter(e => {
      const t = timeOf(e);
      return t && payMs && t >= payMs;
    });
    if (!bad.length) break;
    box.scrollTop = Math.max(0, box.scrollTop - 60);
    await sleep(120);
  }
  const r = last.getBoundingClientRect(), br2 = box.getBoundingClientRect();
  const fmt = ms => {
    const d = new Date(ms);
    const p = n => String(n).padStart(2, '0');
    return d.getFullYear() + '-' + p(d.getMonth()+1) + '-' + p(d.getDate()) + ' '
      + p(d.getHours()) + ':' + p(d.getMinutes()) + ':' + p(d.getSeconds());
  };
  return JSON.stringify({ok:true, lastTime: fmt(lastMs), hiddenAfterPay:hidden, hiddenOtherStaff,
    text:(last.textContent||'').replace(/\s+/g,' ').trim().slice(0,80),
    scrollTop:Math.round(box.scrollTop),
    bottomGap:Math.round(r.bottom - br2.bottom),
    isLastVisible: r.bottom <= br2.bottom + 12 && r.bottom > br2.top});
})()"""



JS_SCROLL_TO_GUIDANCE = r"""
(async () => {
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  const guides = /*GUIDANCE*/ || {};
  const findBox = () => {
    const direct = document.querySelector('.__panel') || document.querySelector('.scroll-view-content');
    if (direct) return direct;
    // 全渠道模式：取「包含消息节点、且可滚动」的最近容器
    const msg = document.querySelector('[class*="message-id-"], .item');
    let node = msg;
    while (node && node !== document.body) {
      const cs = getComputedStyle(node);
      if (/(auto|scroll)/.test(cs.overflowY) && node.scrollHeight > node.clientHeight + 20) return node;
      node = node.parentElement;
    }
    return msg ? msg.parentElement : null;
  };
  const box = findBox();
  if (!box) return JSON.stringify({ok: false, error: '找不到聊天滚动容器'});
  const clsId = el => { const m = String(el.className || '').match(/message-id-(\S+)/); return m ? m[1] : ''; };
  const frags = /*FRAGS*/ || [];
  const pick = () => {
    if (frags.length) {
      const byText = [...document.querySelectorAll('.item, [class*="message-id-"]')]
        .filter(e => frags.some(f => (e.innerText || '').replace(/\s+/g, ' ').includes(f)));
      if (byText.length) return byText[byText.length - 1];
    }
    const els = [...document.querySelectorAll('[class*="message-id-"]')].filter(e => guides[clsId(e)]);
    return els.length ? els[els.length - 1] : null;
  };
  let el = pick();
  for (let i = 0; i < 6 && !el; i++) { box.scrollTop = 0; await sleep(400); el = pick(); }
  if (!el) return JSON.stringify({ok: false, error: '画面里没有本人引导消息'});
  el.scrollIntoView({block: 'center'});
  await sleep(500);
  return JSON.stringify({ok: true, text: (el.textContent || '').replace(/\s+/g, ' ').trim().slice(0, 120)});
})()"""


def js_scroll_to_guidance(guidance_ids: set | None, fragments: list | None = None,
                          msg_times: dict | None = None, msg_from: dict | None = None,
                          login_staff_id: str = "", customer_id: str = "", paid_at: str = "") -> str:
    guides = {str(k): 1 for k in (guidance_ids or set()) if k}
    frags = [str(f)[:28] for f in (fragments or []) if f]
    js = JS_SCROLL_TO_GUIDANCE.replace("/*GUIDANCE*/", json.dumps(guides, ensure_ascii=False))
    js = js.replace("/*FRAGS*/", json.dumps(frags, ensure_ascii=False))
    # 2026-12-10：必须传 loginId/msgFrom，否则JS无法隐藏别的客服消息，
    # 截图会把同事发的引导话术当本人证据（8314070613/9501011880 事故）。
    js = js.replace("/*MSGTIME*/", json.dumps(msg_times or {}, ensure_ascii=False))
    js = js.replace("/*MSGFROM*/", json.dumps(msg_from or {}, ensure_ascii=False))
    js = js.replace("/*LOGINID*/", json.dumps(str(login_staff_id or ""), ensure_ascii=False))
    js = js.replace("/*CUSTOMERID*/", json.dumps(str(customer_id or ""), ensure_ascii=False))
    js = js.replace("/*PAIDAT*/", json.dumps(str(paid_at or ""), ensure_ascii=False))
    return js


def js_scroll_to_payment(paid_at: str, msg_times: dict | None = None,
                         msg_from: dict | None = None, login_staff_id: str = "",
                         customer_openid: str = "", guidance_ids: set | None = None,
                         guide_texts: list | None = None) -> str:
    times = {str(k): int(v) for k, v in (msg_times or {}).items() if str(k) and v}
    froms = {str(k): str(v) for k, v in (msg_from or {}).items() if str(k) and v}
    guides = {str(k): 1 for k in (guidance_ids or set()) if k}
    # 2026-12-06：翻页历史消息的 MsgId 映射常失效，改传引导话术文本做 DOM 匹配兜底
    gtexts = [str(t)[:40] for t in (guide_texts or []) if t]
    return (JS_SCROLL_TO_PAYMENT
            .replace("/*PAIDAT*/", json.dumps(str(paid_at), ensure_ascii=False))
            .replace("/*MSGTIME*/", json.dumps(times, ensure_ascii=False))
            .replace("/*MSGFROM*/", json.dumps(froms, ensure_ascii=False))
            .replace("/*LOGINID*/", json.dumps(str(login_staff_id), ensure_ascii=False))
            .replace("/*CUSTOMERID*/", json.dumps(str(customer_openid), ensure_ascii=False))
            .replace("/*GUIDANCE*/", json.dumps(guides, ensure_ascii=False))
            .replace("/*GUIDETEXTS*/", json.dumps(gtexts, ensure_ascii=False)))

# 自定义收款：客户会在聊天里直接发「支付成功/订单信息」消息（订单号/金额/支付链接），
# 售后侧没有对应的支付账单面板。此时截图只需包含这条客户消息，不要求引导续费消息。
JS_SCROLL_TO_CUSTOM_PAYMENT = r"""(async () => {
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  const amount = /*AMOUNT*/;
  const orderNo = /*ORDERNO*/;
  const paidAt = /*PAIDAT*/;
  const msgTime = /*MSGTIME*/ || {};
  const msgFrom = /*MSGFROM*/ || {};
  const customerId = /*CUSTOMERID*/ || '';
  const box = document.querySelector('.__panel') || document.querySelector('.scroll-view-content');
  if (!box) return JSON.stringify({ok:false, error:'找不到聊天滚动容器'});
  const nodes = () => Array.from(document.querySelectorAll('[class*="message-id-"]'));
  const clsId = el => { const m = String(el.className||'').match(/message-id-(\S+)/); return m ? m[1] : ''; };
  const timeOf = el => { const id = clsId(el); return id && msgTime[id] ? Number(msgTime[id]) : 0; };
  const fromOf = el => { const id = clsId(el); return id && msgFrom[id] ? String(msgFrom[id]) : ''; };
  const payMs = new Date(String(paidAt).replace(/-/g,'/')).getTime() || 0;
  const kw = ['支付了以下商品', '原价', '已支付', '订单', '¥', '￥'];
  const amountText = String(amount || '').replace(/\.0+$/, '');
  const score = el => {
    const t = (el.textContent || '').replace(/\s+/g, ' ');
    if (!t) return -1;
    let s = 0;
    if (orderNo && t.includes(String(orderNo))) s += 6;
    if (amountText && t.includes(amountText)) s += 3;
    if (kw.some(k => t.includes(k))) s += 2;
    if (customerId && fromOf(el) === customerId) s += 2;
    const dt = timeOf(el);
    if (dt && payMs) s += Math.max(0, 2 - Math.abs(dt - payMs) / 60000);
    return s;
  };
  let best = null, bestScore = 0;
  for (let i = 0; i < 6; i++) {
    for (const el of nodes()) {
      const s = score(el);
      if (s > bestScore) { best = el; bestScore = s; }
    }
    if (best && bestScore >= 5) break;
    box.scrollTop = 0;
    await sleep(400);
  }
  if (!best || bestScore < 3) {
    return JSON.stringify({ok:false, error:'聊天里没找到客户支付消息', bestScore});
  }
  best.scrollIntoView({block:'center'});
  await sleep(400);
  return JSON.stringify({ok:true, score:bestScore,
    text:(best.textContent||'').replace(/\s+/g,' ').trim().slice(0,180)});
})()"""


def js_scroll_to_custom_payment(amount: Any, order_no: str, paid_at: str,
                                msg_times: dict | None = None,
                                msg_from: dict | None = None,
                                customer_openid: str = "") -> str:
    times = {str(k): int(v) for k, v in (msg_times or {}).items() if str(k) and v}
    froms = {str(k): str(v) for k, v in (msg_from or {}).items() if str(k) and v}
    return (JS_SCROLL_TO_CUSTOM_PAYMENT
            .replace("/*AMOUNT*/", json.dumps(str(amount or ""), ensure_ascii=False))
            .replace("/*ORDERNO*/", json.dumps(str(order_no or ""), ensure_ascii=False))
            .replace("/*PAIDAT*/", json.dumps(str(paid_at), ensure_ascii=False))
            .replace("/*MSGTIME*/", json.dumps(times, ensure_ascii=False))
            .replace("/*MSGFROM*/", json.dumps(froms, ensure_ascii=False))
            .replace("/*CUSTOMERID*/", json.dumps(str(customer_openid), ensure_ascii=False)))

# 客户资料面板内容高于视口：把资料 iframe 上移一段，让展开的充值订单详情
# （订单号→总计）完整落在截图内，和用户示例图一致。
JS_CLOSE_MODALS = r"""(() => {
  const closed = [];
  const all = Array.from(document.querySelectorAll(
    '.el-dialog__wrapper, .el-message-box__wrapper, .el-dialog, .el-message-box'
  ));
  const wrappers = all.filter(w => {
    const st = getComputedStyle(w);
    if (st.display === 'none' || st.visibility === 'hidden' || st.opacity === '0') return false;
    const r = w.getBoundingClientRect();
    if (r.width <= 50 || r.height <= 30) return false;
    // 只处理最外层，避免同一弹窗被计两次
    return !all.some(o => o !== w && o.contains(w));
  });
  const TEXTS = ['稍后再说', '稍后', '以后再说', '以后', '暂不修改', '取消', '关闭', '我知道了', '知道了', '跳过'];
  wrappers.forEach(w => {
    const title = ((w.querySelector('.el-dialog__title, .el-message-box__title') || {}).innerText || '').trim();
    const x = w.querySelector('.el-dialog__close, .el-message-box__close, .el-dialog__headerbtn');
    if (x) { x.click(); closed.push(title || 'x'); return; }
    const btn = Array.from(w.querySelectorAll('button, .el-button'))
      .find(e => TEXTS.includes((e.innerText || '').trim()));
    if (btn) { btn.click(); closed.push((title || '?') + ':' + (btn.innerText || '').trim()); }
  });
  return JSON.stringify({closed: closed});
})()"""


JS_COUNT_MODALS = r"""(() => {
  const vis = [];
  document.querySelectorAll(
    '.el-dialog__wrapper, .el-message-box__wrapper, .el-overlay, [class*="dialog-wrap"], [class*="dialog_wrap"], [class*="modal"]'
  ).forEach(w => {
    const st = getComputedStyle(w);
    if (st.display === 'none' || st.visibility === 'hidden' || Number(st.opacity) === 0) return;
    const r = w.getBoundingClientRect();
    if (r.width < 120 || r.height < 80) return;
    const title = ((w.querySelector('.el-dialog__title, .el-message-box__title') || {}).innerText || '').trim();
    vis.push(title || (w.className || '').toString().slice(0, 30));
  });
  return JSON.stringify({count: vis.length, titles: vis});
})()"""


async def _visible_modals(client) -> list[str]:
    try:
        raw = await client.evaluate(JS_COUNT_MODALS)
        data = json.loads(raw) if isinstance(raw, str) else (raw or {})
        return list((data or {}).get("titles") or [])
    except Exception:
        return []


async def _wait_message_dom(client, timeout: float = 10.0) -> int:
    """等聊天 DOM 渲染出消息节点（store 有消息但 DOM 还没画出来时，截图定位会误判为空）。"""
    probe = ("(()=>document.querySelectorAll('[class*=\"message-id-\"]').length)()")
    nudge = ("(()=>{const b=document.querySelector('.__panel');if(!b)return 0;"
             "b.scrollTop=0;b.scrollTop=b.scrollHeight;return 1})()")
    steps = int(timeout * 2)
    for i in range(steps):
        try:
            n = int(await client.evaluate(probe) or 0)
        except Exception:
            n = 0
        if n > 0:
            return n
        if i in (2, 6):          # 第 1.5s / 3.5s 各促发一次渲染
            try:
                await client.evaluate(nudge)
            except Exception:
                pass
        await asyncio.sleep(0.5)
    return 0


# 聊天时间显示校验：用户 2026-11-30 验收发现「今天 20:58 / 昨天 07:16」这类相对时间
# 会让证据失效。只接受「MM/DD HH:MM:SS」或「YYYY/MM/DD HH:MM:SS」；
# 出现相对时间时，按用户截图点击消息旁的日期（.date-trigger）→ 选「固定显示日期」。
JS_CHECK_TIME_DISPLAY = r"""(() => {
  const els = Array.from(document.querySelectorAll('.date-trigger'));
  const samples = els.slice(0, 60).map(e => String(e.textContent || '').trim()).filter(Boolean);
  const good = s => /^\d{4}[-/]\d{1,2}[-/]\d{1,2}\s+\d{1,2}:\d{2}(:\d{2})?$/.test(s)
                 || /^\d{1,2}[-/]\d{1,2}\s+\d{1,2}:\d{2}(:\d{2})?$/.test(s);
  const bad = samples.filter(s => !good(s));
  const mode = localStorage.getItem('chat_message_time_display_mode') || '';
  return JSON.stringify({
    // 相对模式下老消息碰巧显示「11/26 …」也会通过文本正则，但今天/昨天的消息会变成相对时间，
    // 所以必须同时处于 fixed 模式，才算证据时间格式合格。
    ok: mode === 'fixed' && samples.length > 0 && bad.length === 0,
    mode,
    samples: samples.slice(0, 6), bad: bad.slice(0, 6), badCount: bad.length,
    hasTrigger: els.length > 0
  });
})()"""

JS_FIXED_DATE_RECT = r"""(() => {
  // 聊天区顶部有 chat_bottom_zhezhao 覆盖层（吸顶 header），落在它下面的日期点
  // 收不到真实鼠标事件，hover 永远打不开 popover。这里用命中测试过滤，
  // 只返回真正点得到的候选坐标，按从上到下给几个备选。
  const pts = [];
  Array.from(document.querySelectorAll('.date-trigger')).forEach(e => {
    const r = e.getBoundingClientRect();
    if (!(r.width > 0 && r.top > 0 && r.top < innerHeight - 20)) return;
    const cx = Math.round(r.left + r.width / 2), cy = Math.round(r.top + r.height / 2);
    const hit = document.elementFromPoint(cx, cy);
    if (!hit || (hit !== e && !e.contains(hit))) return;
    pts.push({x: cx, y: cy});
  });
  if (!pts.length) return 'none';
  return JSON.stringify(pts.slice(0, 5));
})()"""

JS_CLICK_FIXED_DATE = r"""(() => {
  // Element UI 的 popover 在 body 下，aria-hidden=false 才是当前打开的那个
  const p = Array.from(document.querySelectorAll('.message-time-display-popover'))
    .find(x => x.getAttribute('aria-hidden') === 'false' && getComputedStyle(x).display !== 'none');
  if (!p) return 'no-popover';
  const lab = Array.from(p.querySelectorAll('label.el-radio')).find(l => {
    const i = l.querySelector('input[type=radio]');
    return i && i.value === 'fixed';
  });
  if (!lab) return 'no-fixed-option';
  lab.click();
  return 'ok';
})()"""

JS_POPOVER_OPEN = r"""(() => Array.from(document.querySelectorAll('.message-time-display-popover'))
  .filter(p => p.getAttribute('aria-hidden') === 'false' && getComputedStyle(p).display !== 'none').length)()"""


async def _ensure_fixed_date(client, where: str = "") -> tuple[bool, dict]:
    """截图前确认聊天时间是绝对日期；不是就点日期开关切「固定显示日期」并复验。"""
    def _check(raw):
        try:
            return json.loads(raw) if isinstance(raw, str) else (raw or {})
        except Exception:
            return {}

    info = _check(await client.evaluate(JS_CHECK_TIME_DISPLAY))
    if info.get("ok"):
        return True, info
    label = f"（{where}）" if where else ""
    print(f"聊天时间不是日期格式{label}：样例={info.get('samples')} 异常={info.get('bad')} "
          f"当前模式={info.get('mode')}，切「固定显示日期」…", file=sys.stderr, flush=True)
    for _ in range(3):
        try:
            raw_rect = await client.evaluate(JS_FIXED_DATE_RECT)
            points = json.loads(raw_rect) if isinstance(raw_rect, str) else (raw_rect or [])
        except Exception:
            points = []
        if not isinstance(points, list) or not points:
            print("  没有可悬停的日期点（可能全被吸顶遮罩挡住）", file=sys.stderr, flush=True)
            break
        for pt in points:
            if not isinstance(pt, dict) or "x" not in pt:
                continue
            try:
                # 这个 popover 是 hover 触发的，必须用真实鼠标事件（JS click 打不开）
                await client._call("Input.dispatchMouseEvent",
                                   {"type": "mouseMoved", "x": pt["x"], "y": pt["y"]})
                await asyncio.sleep(0.8)
                if int(await client.evaluate(JS_POPOVER_OPEN) or 0) <= 0:
                    continue          # 这个点被挡住/没反应，换下一个
                clicked = await client.evaluate(JS_CLICK_FIXED_DATE)
                await asyncio.sleep(0.8)
                # 鼠标移开，避免 popover 留在证据截图里
                await client._call("Input.dispatchMouseEvent",
                                   {"type": "mouseMoved", "x": 3, "y": 3})
                await asyncio.sleep(0.4)
                if clicked != "ok":
                    print(f"  点击固定显示日期失败：{clicked}", file=sys.stderr, flush=True)
            except Exception as exc:
                print(f"  切换时间显示异常：{type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
            info = _check(await client.evaluate(JS_CHECK_TIME_DISPLAY))
            if info.get("ok"):
                print(f"  已切换：样例={info.get('samples')}", file=sys.stderr, flush=True)
                return True, info
        info = _check(await client.evaluate(JS_CHECK_TIME_DISPLAY))
        if info.get("ok"):
            return True, info
    print(f"  切换后仍不合格：{info.get('bad')}，本单不截图不提交", file=sys.stderr, flush=True)
    return False, info


async def _close_modals(client, where: str = "") -> list[str]:
    """关掉阻塞弹窗（改密提醒/公告/二次确认等），返回关掉的标题列表。

    这类弹窗会盖住聊天区或资料面板，导致截图无效，所以每次取证前都清一次。
    """
    try:
        raw = await client.evaluate(JS_CLOSE_MODALS)
        data = json.loads(raw) if isinstance(raw, str) else (raw or {})
        closed = list((data or {}).get("closed") or [])
        if closed:
            print(f"关闭弹窗{('（' + where + '）') if where else ''}：{closed}",
                  file=sys.stderr, flush=True)
        return closed
    except Exception:
        return []


JS_SCROLL_ORDER_PANEL = r"""(() => {
  const i = document.querySelector('iframe[src*="xiaokefu/index.html"]');
  if (!i) return 'no iframe';
  // 加高 iframe 让展开的订单详情完整容纳，再上移让「订单号→总计」落在截图内
  i.style.height = '1500px';
  i.style.transform = 'translateY(-560px)';
  const box = document.querySelector('.friend-info-box');
  if (box) { box.style.height = '1500px'; box.style.overflow = 'visible'; }
  return 'heightened+shifted';
})()"""

# 2026-12-10：截图前最终复核——确认充值订单 tab 仍激活且展开详情含本单订单号。
# 防止订单展开后被 WebSocket/页面重渲染切回「设备信息」tab，截到错误证据。
JS_VERIFY_ORDER_SHOT = r"""(async () => {
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  const orderNo = /*ORDERNO*/;
  const qa = () => Array.from(document.querySelectorAll('*'));
  const getRows = () => qa().filter(e => e.tagName === 'LI' && e.querySelector('.recordText') && e.querySelector('.recordList')
                                     && e.getBoundingClientRect().width > 0);
  const hasOrder = () => (document.body.innerText || '').includes(String(orderNo || '__none__'));
  // 若订单号不在画面（tab被切走），立即重新点「充值订单」tab 并展开订单行
  if (!hasOrder()) {
    const tab = qa().find(e => {
      const t = (e.textContent||'').trim();
      if (t !== '充值订单') return false;
      const r = e.getBoundingClientRect();
      return r.width > 0 && r.width < 200 && r.height > 8 && r.height < 60;
    });
    if (!tab) return JSON.stringify({ok:false, error:'复核时找不到充值订单tab'});
    tab.click();
    await sleep(1200);
    const rows = getRows();
    if (orderNo) {
      const hit = rows.find(e => (e.textContent||'').includes(String(orderNo)));
      if (hit) {
        const exp = hit.querySelector('.recordList') || hit;
        exp.click(); await sleep(700);
        const d = hit.querySelector('.recordList');
        if (d) d.style.display = 'block';
      }
    } else if (rows.length) {
      const exp = rows[0].querySelector('.recordList') || rows[0];
      exp.click(); await sleep(700);
    }
  }
  const visible = getRows();
  const detailText = visible.map(e => (e.querySelector('.recordList')?.textContent||'')).join(' ').replace(/\s+/g,' ');
  const bodyText = document.body.innerText || '';
  const tabVisible = qa().some(e => (e.textContent||'').trim() === '充值订单' && e.getBoundingClientRect().width > 0);
  const ok = !!tabVisible && visible.length > 0 && (!orderNo || bodyText.includes(String(orderNo)) || detailText.includes(String(orderNo)));
  return JSON.stringify({ok: ok, tabVisible: !!tabVisible, orderRows: visible.length,
                         hasOrderNo: !orderNo || bodyText.includes(String(orderNo)), detail: detailText.slice(0,200)});
})()"""



# 2026-12-06：截图前复核引导气泡是否仍在可视区；不在则 scrollIntoView 拉回。
JS_VERIFY_GUIDE_VISIBLE = r"""(async () => {
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  const guideTexts = /*GUIDETEXTS*/ || [];
  if (!guideTexts.length) return JSON.stringify({visible: true, skip: true});
  const box = document.querySelector('.__panel') || document.querySelector('.scroll-view-content');
  if (!box) return JSON.stringify({visible: false, error: 'no-box'});
  const norm = s => String(s || '').replace(/\s+/g, '');
  const gtexts = guideTexts.map(norm);
  // 2026-12-06：按 guideTexts 顺序（用户确认的引导在前）找节点，不能按 DOM 顺序。
  // DOM 里 11-03 的老答疑也含"订购"关键词，按 DOM 顺序会先命中老消息，锁错位置。
  const findGuide = () => {
    const all = [].slice.call(document.querySelectorAll('[class*="message-id-"]'));
    for (const g of gtexts) {
      const hit = all.find(e => norm((e.innerText || '') + ' ' + (e.textContent || '')).includes(g.slice(0, 20)));
      if (hit) return hit;
    }
    return null;
  };
  // 2026-12-06：虚拟滚动会回收引导节点。截图前若不在 DOM，逐段滚动把它加载回来。
  if (!findGuide()) {
    const H = box.scrollHeight;
    for (let pos = 0; pos <= H; pos += 500) {
      box.scrollTop = pos;
      await sleep(100);
      if (findGuide()) break;
    }
    box.scrollTop = 0;
    await sleep(200);
  }
  const br = box.getBoundingClientRect();
  let hit = null;
  for (const e of document.querySelectorAll('[class*="message-id-"]')) {
    const txt = norm((e.innerText || '') + ' ' + (e.textContent || ''));
    if (!gtexts.some(g => txt.includes(g.slice(0, 20)))) continue;
    if (e.style.display === 'none') e.style.display = '';  // 引导节点强制显示
    const r = e.getBoundingClientRect();
    if (r.height > 0 && r.bottom > br.top && r.top < br.bottom) { hit = e; break; }
  }
  // 2026-12-06 关键：客服前端有定时器强制把聊天滚到底，单纯 scrollIntoView 会被滚回。
  // 找到引导节点后 scrollIntoView + 启动 30ms 定时器锁住 scrollTop，直到截图完成才释放。
  const lockToGuide = (e) => {
    e.scrollIntoView({block: 'end'});
    box.scrollTop = box.scrollTop + 45;
    window.__wbLockTop = box.scrollTop;
    if (window.__wbLockTimer) clearInterval(window.__wbLockTimer);
    window.__wbLockTimer = setInterval(() => {
      if (box.scrollTop !== window.__wbLockTop) box.scrollTop = window.__wbLockTop;
    }, 30);
    // 诊断：锁定后可视区最后一条消息
    const b2 = box.getBoundingClientRect();
    const vis = [].slice.call(document.querySelectorAll('[class*="message-id-"]')).filter(function(x){
      if (x.style.display === 'none') return false;
      const r = x.getBoundingClientRect();
      return r.height > 0 && r.bottom > b2.top && r.top < b2.bottom;
    });
    window.__wbVisLast = vis.length ? norm((vis[vis.length-1].innerText||'')+(vis[vis.length-1].textContent||'')).slice(0,90) : '';
  };
  if (hit) { lockToGuide(hit); return JSON.stringify({visible: true, locked: true, visLast: window.__wbVisLast, lockTop: window.__wbLockTop}); }
  // 不在可视区：找到引导节点并拉回 + 锁定
  const guideEl = findGuide();
  if (guideEl) {
    if (guideEl.style.display === 'none') guideEl.style.display = '';
    lockToGuide(guideEl);
    return JSON.stringify({visible: false, rescrolled: true, locked: true, visLast: window.__wbVisLast, lockTop: window.__wbLockTop});
  }
  return JSON.stringify({visible: false, error: 'guide-not-in-dom'});
})()"""


JS_MINIMIZE_FLOAT = r"""(() => {
  const p = document.querySelector('#ar-panel');
  const visible = p && p.getBoundingClientRect().width > 100;
  if (visible) {
    const b = document.querySelector('#ar-minimize');
    if (b) { b.click(); return 'minimized'; }
  }
  return 'already-minimized';
})()"""


def js_recharge_order(amount: str, paid_at: str, order_no: str = "") -> str:
    return (JS_RECHARGE_ORDER
            .replace("/*AMOUNT*/", json.dumps(str(amount), ensure_ascii=False))
            .replace("/*PAIDAT*/", json.dumps(str(paid_at), ensure_ascii=False))
            .replace("/*ORDERNO*/", json.dumps(str(order_no or ""), ensure_ascii=False)))


# 2026-12-08：双设备号客户——资料面板默认显示第一个号（旧单），
# 需要先点「卡号切换」→ 登录页输入目标设备号 → 登录，资料面板才会显示目标设备及其订单。
# 用户给的人工步骤：1)点基本信息区右上角「卡号切换」 2)登录页输入第二设备号 3)点登录
JS_SWITCH_DEVICE = r"""(async () => {
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  const qa = () => Array.from(document.querySelectorAll('*'));
  const target = String(/*TARGET*/ || '').trim();
  if (!target) return JSON.stringify({ok:false, error:'无目标设备号'});
  const btn = txt => qa().find(e => {
    const t = (e.textContent||'').trim();
    const r = e.getBoundingClientRect();
    return t === txt && r.width > 0 && r.width < 200 && r.height > 10 && r.height < 50;
  });
  // 读取「设备号：」字段值（基本信息面板顶部），精确判断当前登录的是哪个设备。
  // 不能用 body.includes(target)——聊天记录/ICCID 里也会含目标号，会误判「已切换」。
  const curDevice = () => {
    const b = document.body.innerText || '';
    const m = b.match(/设备号[：:]\s*\n?\s*(\d{6,20})/);
    return m ? m[1] : '';
  };
  const cur0 = curDevice();
  // 2026-12-09：只有「面板当前设备号 == 目标设备号」才跳过切换。
  // 大多数客户是单设备号，面板打开的就是目标号——直接跳过，不浪费时间在退出/登录上。
  // 只有提交业绩的订单在第二个设备号时（面板显示旧号≠目标）才走切换流程。
  // 2026-12-12：M前缀(M05202357)与纯数字(05202357)是同一设备，比较时都要归一化，
  // 否则误判为不同设备→触发切换→页面导航→CDP -32000。
  const norm = s => String(s || '').replace(/^[Mm]/, '').replace(/^0+/, '');
  if (cur0 && (norm(cur0) === norm(target))) {
    return JSON.stringify({ok:true, already:true, device:cur0, target:target});
  }
  // 1) 已登录别的设备时先「退出」，未登录时按钮是「卡号切换」
  let b = btn('退出');
  if (b) { b.click(); await sleep(1000); }
  b = btn('卡号切换');
  if (!b) {
    const b2 = btn('切换卡号') || btn('更换卡号') || btn('切换设备');
    b = b2;
  }
  // 2026-12-12：资料面板本身是 login.html（未登录客户）时没有「卡号切换/退出」按钮，
  // 但已有登录输入框——此时直接进登录流程，不因找不到切换按钮而放弃。
  if (b) { b.click(); await sleep(1000); }
  // 2) 登录页输入框：placeholder 含 网卡号/手机号/宽带账号
  const input = qa().find(e => {
    if (e.tagName !== 'INPUT' && e.tagName !== 'TEXTAREA') return false;
    return /网卡号|手机号|宽带账号|背面卡号|设备号|充值号/.test(e.placeholder||'') && e.getBoundingClientRect().width > 0;
  });
  if (!input) return JSON.stringify({ok:false, error:'登录页找不到设备号输入框', curDevice:cur0});
  const setter = Object.getOwnPropertyDescriptor(
    input.tagName === 'TEXTAREA' ? window.HTMLTextAreaElement.prototype : window.HTMLInputElement.prototype,
    'value').set;
  setter.call(input, target);
  input.dispatchEvent(new Event('input', {bubbles:true}));
  input.dispatchEvent(new Event('change', {bubbles:true}));
  await sleep(300);
  // 3) 点「登录」
  const login = qa().find(e => {
    const t = (e.textContent||'').trim();
    const r = e.getBoundingClientRect();
    return t === '登录' && r.width > 0 && r.width < 300 && r.height > 20;
  });
  if (!login) return JSON.stringify({ok:false, error:'找不到「登录」按钮', curDevice:cur0});
  login.click();
  await sleep(2500);
  // 4) 校验「设备号：」字段已切到目标
  const cur1 = curDevice();
  const switched = !!cur1 && norm(cur1) === norm(target);
  return JSON.stringify({ok:switched, switched:switched, curDevice:cur1, target:target,
                         error: switched ? '' : '登录后设备号仍是 '+cur1});
})()"""


def js_switch_device(target: str) -> str:
    return JS_SWITCH_DEVICE.replace("/*TARGET*/", json.dumps(str(target or ""), ensure_ascii=False))


# 星标颜色：颜色口径统一放在 app.star_colors，界面可选、脚本复用同一套判定。
try:
    from app.star_colors import family as _star_family
    from app.star_colors import is_want_star_color, label as star_color_label
    from app.star_colors import normalize as _norm_color
except ImportError:  # 直接跑脚本时把 python/ 加进路径再试
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from app.star_colors import family as _star_family
    from app.star_colors import is_want_star_color, label as star_color_label
    from app.star_colors import normalize as _norm_color


def _shard_slot(key: str, total: int) -> int:
    """按 openid 稳定分片：同一客户永远落同一片，跨轮、跨 worker 都一致。

    不用「列表前半/后半」是因为各 worker 懒加载进度可能不同（348 vs 340），
    按下标切会整体错位，导致同一客户被两个 worker 各做一次，或中间整段没人做。
    """
    if total <= 1 or not key:
        return 0
    return zlib.crc32(key.encode("utf-8")) % total


# 连续无单客户冷却：活跃但反复扫不出业绩的客户，暂缓 N 小时，把机会让给其他客户。
# 有新消息(lastChatTime推进)或提交成功会重置，不影响真实续费客户。
_COOLDOWN_FILE = Path(os.environ.get(
    "WORKBENCH_DATA_DIR", str(Path(__file__).resolve().parents[2] / "data"))) / "star_cooldown.json"
COOLDOWN_ROUNDS = int(os.environ.get("WORKBENCH_COOLDOWN_ROUNDS", "3"))
COOLDOWN_HOURS = float(os.environ.get("WORKBENCH_COOLDOWN_HOURS", "2"))


_COOLDOWN_LOCK = __import__("threading").Lock()
# 2026-12-11：客服系统多页卡同时搜索会互相干扰（全"未找到"）。
# 只把"搜索定位"这一步串行化，其余截图/判定仍并行。
_CDP_SEARCH_LOCK = threading.Lock()


def _load_cooldown() -> dict:
    try:
        return json.loads(_COOLDOWN_FILE.read_text(encoding="utf-8")) if _COOLDOWN_FILE.exists() else {}
    except Exception:
        return {}


def _save_cooldown(d: dict) -> None:
    try:
        _COOLDOWN_FILE.parent.mkdir(parents=True, exist_ok=True)
        _tmp = _COOLDOWN_FILE.with_suffix(".tmp")
        _tmp.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
        _tmp.replace(_COOLDOWN_FILE)
    except Exception:
        pass


def _cooldown_active(star: dict, cd: dict) -> bool:
    """客户是否在冷却中。有新消息则自动失效。"""
    key = str(star.get("openid") or star.get("name") or "")
    rec = cd.get(key)
    if not rec:
        return False
    # 客户发了新消息 → 解除冷却（可能要续费）
    last_chat = float(star.get("lastChatTime") or 0)
    if last_chat and last_chat > float(rec.get("seen_chat", 0)):
        return False
    return time.time() < float(rec.get("until", 0))


def _diag_log(msg: str) -> None:
    """补图定位诊断：落文件，避免core stdout不落盘看不到。"""
    try:
        from datetime import datetime as _dt
        f = Path(os.environ.get(
            "WORKBENCH_DATA_DIR", str(Path(__file__).resolve().parents[2] / "data"))) / "backfill_diag.log"
        with f.open("a", encoding="utf-8") as fh:
            fh.write(f"{_dt.now().isoformat(timespec='seconds')} {msg}\n")
    except Exception:
        pass


class TaskDispatcher:
    """动态任务分发器（监控器）：谁空闲谁领下一个客户，消除哈希分片的短板效应。

    - queue: 待处理客户（asyncio.Queue，同进程协程共享）
    - claimed: key -> worker_id，监控器可实时看到"哪个worker在处理哪个客户"
    - done: 已处理完的 key 集合
    - 领任务时按 key 去重，杜绝两个 worker 领到同一客户
    """
    def __init__(self) -> None:
        self.queue: asyncio.Queue = asyncio.Queue()
        self.claimed: dict[str, int] = {}
        self.done: set[str] = set()
        self.total = 0
        self._filled = asyncio.Event()
        self._lock = asyncio.Lock()

    async def fill(self, stars: list[dict], worker_id: int) -> None:
        """第一个到达的 worker 用自己已过滤的客户列表填充队列；其余等待。"""
        if self._filled.is_set():
            return
        async with self._lock:
            if self._filled.is_set():
                return
            for st in stars:
                self.queue.put_nowait(st)
            self.total = len(stars)
            self._filled.set()
            print(f"[监控器] 任务池已装载 {self.total} 个客户，动态分发给空闲 worker",
                  file=sys.stderr, flush=True)

    @staticmethod
    def key_of(star: dict) -> str:
        return str(star.get("openid") or star.get("name") or "")

    async def take(self, worker_id: int):
        """领一个任务；队列空返回 None。claimed 记录归属，供监控/日志核对。"""
        await self._filled.wait()
        try:
            star = self.queue.get_nowait()
        except asyncio.QueueEmpty:
            return None
        key = self.key_of(star)
        async with self._lock:
            self.claimed[key] = worker_id
            snap = {"claimed": dict(self.claimed), "pending": self.queue.qsize(),
                    "done": len(self.done), "total": self.total}
        print(f"[监控器] worker{worker_id} 领取 {key[:16]}；池内 claimed={len(snap['claimed'])} "
              f"pending={snap['pending']} done={snap['done']}/{snap['total']}", file=sys.stderr, flush=True)
        return star

    async def ack(self, star: dict) -> None:
        """处理完（含超时/异常）确认，移入 done。"""
        key = self.key_of(star)
        async with self._lock:
            self.claimed.pop(key, None)
            self.done.add(key)
        self.queue.task_done()

    def snapshot(self) -> dict:
        return {"total": self.total, "claimed": dict(self.claimed),
                "done_count": len(self.done), "pending": self.queue.qsize()}


def _parse_day(value: str) -> float | None:
    """把 YYYY-MM-DD / MM-DD 解析成当天 00:00 的本地时间戳；空串或非法返回 None。"""
    text = str(value or "").strip()
    if not text:
        return None
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%m-%d", "%m/%d"):
        try:
            dt = datetime.strptime(text, fmt)
        except ValueError:
            continue
        if fmt in ("%m-%d", "%m/%d"):
            dt = dt.replace(year=datetime.now().year)
        return dt.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    return None


def customer_window(args) -> tuple[float | None, float | None, str]:
    """抓取客户的时间窗（按会话最后消息时间）。

    优先用界面设置的范围 `--from-date` / `--to-date`；未设置时退回「当月」；
    两者都关掉（month_only=False）返回 (None, None, '不限')。
    """
    start_day = _parse_day(getattr(args, "from_date", ""))
    end_day = _parse_day(getattr(args, "to_date", ""))
    if start_day or end_day:
        if start_day and end_day and start_day > end_day:
            start_day, end_day = end_day, start_day  # 起止写反自动纠正，不阻断巡检
        end = (end_day + 86400 - 0.001) if end_day else None
        label = f"{datetime.fromtimestamp(start_day):%m-%d}" if start_day else "不限"
        label += f"~{datetime.fromtimestamp(end_day):%m-%d}" if end_day else "~至今"
        return start_day, end, label
    if not getattr(args, "month_only", True):
        return None, None, "不限"
    month_start = datetime.now().replace(day=1, hour=0, minute=0, second=0, microsecond=0).timestamp()
    now_end = datetime.now().replace(hour=23, minute=59, second=59, microsecond=999000).timestamp()
    return month_start, now_end, "当月"


async def _load_all_stars(client, *, since_ts: float | None = None,
                       max_pages: int = 80, quiet: float = 1.6) -> list[dict]:
    """切到「星标」并翻到底，拿到完整星标列表（会话列表懒加载，一页约 29 条）。

    注意：`all_totals` 不可信（实测比实际条数小，131 vs 175+），**不能**用它判断是否加载完。
    唯一可靠的结束条件是「滚不动了 + 连续两次条数不增长」。
    """
    await client.evaluate(JS_CLICK_STAR_TAB)
    # 隐藏窗口冷启动时容器还没渲染，没有 .__panel 就没法滚动，
    # 会只拿到首屏 29 条就以为「滚不动了」。
    for _ in range(30):
        try:
            if await asyncio.wait_for(
                    client.evaluate("!!document.querySelector('.__panel')"), timeout=5) is True:
                break
        except Exception:
            pass
        await asyncio.sleep(0.5)
    # 整页刷新后会话列表可能先回 1 条再慢慢补；等满一页（29 条）再翻，
    # 否则「已加载 0/1 条」就停，定向客户一个都命中不了。
    for _ in range(40):
        try:
            _raw0 = await client.evaluate(JS_LIST_RAW)
            _d0 = json.loads(_raw0) if isinstance(_raw0, str) else (_raw0 or {})
            if len(_d0.get("items") or []) >= 29:
                break
        except Exception:
            pass
        await asyncio.sleep(0.5)
    # 页面空白/未登录时列表恒为 0，再翻页也是干等 2 分钟，直接退出让上层报错
    try:
        _chk = json.loads(await client.evaluate(JS_LIST_RAW) or "{}")
    except Exception:
        _chk = {}
    if not (_chk.get("items") or []):
        print("会话列表为空（页面可能空白或未登录），停止翻页", file=sys.stderr, flush=True)
        return []
    await asyncio.sleep(1.5)
    await client.evaluate(JS_SCROLL_TOP)   # 已在底部时会误判没有更多
    await asyncio.sleep(0.8)
    # 列表懒加载**只认真实滚轮事件**：直接给 .__panel 赋 scrollTop 不会触发下一页，
    # 实测 scrollHeight 恒定在 3324、列表停在 29 条；用 CDP 派发 mouseWheel 才会
    # 29 → 58 → 59 地长出来。所以翻页统一走滚轮，坐标取列表面板中心。
    rect_raw = await client.evaluate(
        "(()=>{const p=document.querySelector('.__panel');if(!p)return '';"
        "const r=p.getBoundingClientRect();"
        "return JSON.stringify({x:Math.round(r.x+r.width/2),y:Math.round(r.y+r.height/2)})})()")
    try:
        _rect = json.loads(rect_raw) if isinstance(rect_raw, str) and rect_raw else {}
    except Exception:
        _rect = {}
    wheel_x = int(_rect.get("x") or 300)
    wheel_y = int(_rect.get("y") or 500)
    loaded = 0
    pages = 0
    idle = 0
    no_panel = 0
    for _ in range(max_pages):
        raw = await client.evaluate(JS_LIST_RAW)
        try:
            data = json.loads(raw) if isinstance(raw, str) else (raw or {})
        except Exception:
            data = {}
        items = data.get("items") or []
        if len(items) > loaded:
            loaded = len(items)
            idle = 0
        else:
            idle += 1
        if idle >= 3:
            break
        # 列表按最后消息倒序：已加载的最旧一条早于窗口起点，就说明窗口内已取全，不必再往下滚历史
        if since_ts:
            times = [float(x.get("lastChatTime") or 0) for x in items[-30:]]
            times = [v for v in times if v > 0]
            if times and min(times) < since_ts:
                break
        pages += 1
        # 一次翻页发两下滚轮：单单一次常常只挪动不触底，加载不出来
        for _w in range(2):
            await client._call("Input.dispatchMouseEvent", {
                "type": "mouseWheel", "x": wheel_x, "y": wheel_y,
                "deltaX": 0, "deltaY": 900, "modifiers": 0})
            await asyncio.sleep(0.25)
        await asyncio.sleep(quiet)
    raw = await client.evaluate(JS_LIST_RAW)
    try:
        data = json.loads(raw) if isinstance(raw, str) else (raw or {})
    except Exception:
        data = {}
    items = data.get("items") or []
    uniq: dict[str, dict] = {}
    for x in items:
        if str(x.get("is_star") or "") != "1":
            continue
        key = str(x.get("openid") or x.get("name") or "")
        if key and key not in uniq:
            uniq[key] = x
    stars = list(uniq.values())
    try:
        stashed = int(await client.evaluate(JS_STASH_STARS) or 0)
    except Exception:
        stashed = 0
    try:
        dumped = await client.evaluate(JS_DUMP_STARS)
        global _SNAP
        _SNAP = json.loads(dumped) if isinstance(dumped, str) else {}
    except Exception:
        pass
    if pages:
        print(f"星标列表翻页 {pages} 次，已加载 {len(items)} 条，去重星标 {len(stars)} 个"
              f"（快照 {stashed}）", file=sys.stderr, flush=True)
    return sorted(stars, key=lambda x: -float(x.get("lastChatTime") or 0))


async def _scroll_find_star(client, openid: str, *, steps: int = 14) -> bool:
    """列表会丢项：打开前若不在 store.list 里，就从头逐屏下划找到它。"""
    probe = ("(()=>{const l=(document.querySelector('#app').__vue__.$store.state.receive||{}).list||[];"
             "return l.some(x=>String(x.openid)===" + json.dumps(openid) + ")?1:0})()")
    await client.evaluate(JS_SCROLL_TOP)
    await asyncio.sleep(0.3)
    for _ in range(steps):
        try:
            if int(await client.evaluate(probe) or 0) == 1:
                return True
        except Exception:
            pass
        sc = await client.evaluate(JS_SCROLL_STEP)
        try:
            moved = bool((json.loads(sc) if isinstance(sc, str) else (sc or {})).get("moved"))
        except Exception:
            moved = False
        if not moved:
            return False
        await asyncio.sleep(1.4)
    return False


async def run_starred(args) -> dict:
    """星标列表模式：不搜索，直接遍历客服系统星标客户会话→截图→判定→提交。"""
    chat_url = cdp.find_page_url(args.port, "chat/receive") or LOGIN_URL
    print(f"星标模式，复用登录会话：{chat_url[:90]}", file=sys.stderr, flush=True)
    rows = db.list_claim_candidates(TENANT, "eligible", 500, include_duplicates=False)
    after = AftersalesConnector(load_connector_config().get("aftersales"))
    after_ok = bool(after.authenticate().get("ok"))
    report = {"time": datetime.now().isoformat(timespec="seconds"), "mode": "starred",
              "dry_run": args.dry_run, "candidates": len(rows), "starred": 0,
              "matched": 0, "screenshotted": 0, "submitted": 0, "skipped": [], "errors": []}
    report["aftersales_ok"] = after_ok

    # 内嵌客服窗口（9223）整机只有一个 BrowserWindow：
    # 直接接管这个页面，不用 Target.createTarget —— Electron 下它会另开窗口，
    # 而且落在默认 session（未登录），既多窗口又读不到星标。
    single_page = getattr(args, "single_page", None)
    if single_page is None:
        single_page = args.port == 9223

    # 复用上一次的后台页卡（守护进程跨轮共用同一个窗口），没有才新建。
    # 这样启动一次功能只弹一个客服窗口，后续每轮都在这个页卡里刷新。
    target_id = str(getattr(args, "target_id", "") or "")
    client = None
    worker_mode = bool(getattr(args, "worker_window", False))
    if worker_mode:
        # 同会话隐藏窗口：Electron 启动时创建 about:blank#wb-worker-N，
        # 这里注入禁用 WS 后导航到聊天页，主客服窗口保持不动。
        worker_index = max(1, int(getattr(args, "worker_index", 1) or 1))
        found = None
        # worker 的 URL 一旦导航到聊天页就不再带 wb-worker 标记，且 navigation 不改变
        # targetId。所以把 targetId 记到设置里跨轮复用；应用重启后 id 失效，
        # 再回落到 about:blank#wb-worker-N 的标记查找。
        saved_id = str(getattr(args, "target_id", "") or "")
        if not saved_id:
            saved_id = _load_worker_target(worker_index)
        if saved_id:
            _ws = cdp.find_target_ws(args.port, saved_id)
            if _ws:
                found = (saved_id, "", _ws)
        if not found:
            found = cdp.find_page_target(args.port, f"wb-worker-{worker_index}", timeout=8)
        if not found:
            report["errors"].append({"stage": "attach",
                                     "error": f"未找到隐藏工作窗口 wb-worker-{worker_index}"})
            print(f"工作窗口模式：未找到 wb-worker-{worker_index}，主客服窗口也没有",
                  file=sys.stderr, flush=True)
            return report
        target_id, _current_url, ws = found
        _save_worker_target(worker_index, target_id)
        client = cdp.CDP(ws)
        await client._call("Page.addScriptToEvaluateOnNewDocument", {"source": DISABLE_WS_JS})

        async def _page_ready() -> bool:
            try:
                return await asyncio.wait_for(client.evaluate(READY_JS), timeout=8) is True
            except Exception:
                return False

        # 隐藏窗口（show:false）首屏渲染极慢，实测冷启动 navigate 到渲染完成要 1 分钟以上；
        # 而页面一旦加载好，切换筛选就能拉到最新列表。所以：
        # 已就绪 → 只切「全部→星标」刷新列表（约 3 秒），不整页重载；
        # 未就绪（应用刚启动、about:blank）→ navigate 一次并给足 180 秒。
        # 2026-12-06：强制 worker 用 im.xiaokefu.com.cn 域名（与人工接待的客服小助手
        # 同数据源）。旧 worker 可能停在 kf.zhimakf.com，那里读不到付款前的引导消息。
        _cur_url = ""
        try:
            _cur_url = str(await client.evaluate("location.href") or "")
        except Exception:
            pass
        _need_im = "im.xiaokefu.com.cn" not in _cur_url
        if await _page_ready() and not _need_im:
            await client.maximize()
            await _ensure_star_tab(client)
            print(f"worker{worker_index} 复用已加载页面，仅刷新星标列表",
                  file=sys.stderr, flush=True)
        else:
            # im 域名需登录一次：未登录时会跳 kefuLogin 页，_wait_chat_ready 会超时，
            # 日志里会提示，用户在弹出的内嵌窗口登录即可。
            await client._call("Page.navigate", {"url": LOGIN_URL})
            ready = await _wait_chat_ready(client, timeout=180)
            if not ready:
                report["errors"].append({"stage": "attach",
                                         "error": f"worker{worker_index} 聊天页加载失败（空白或未登录）"})
                print(f"worker{worker_index} 聊天页加载失败，本轮跳过", file=sys.stderr, flush=True)
                return report
            await client.maximize()
            await _ensure_star_tab(client)
        report["worker_window"] = True
        single_page = True
    elif single_page:
        found = None
        if target_id:
            ws = cdp.find_target_ws(args.port, target_id)
            if ws:
                found = (target_id, "", ws)
        if not found:
            found = cdp.find_page_target(args.port, "im.xiaokefu.com.cn", timeout=15)
        if not found:
            report["errors"].append({"stage": "attach", "error": "未找到内嵌客服页面（窗口未创建或未登录）"})
            print("单页模式：未找到内嵌客服页面，本轮跳过", file=sys.stderr, flush=True)
            return report
        target_id, current_url, ws = found
        client = cdp.CDP(ws)
        print(f"单页模式：接管内嵌客服页 {target_id[:12]}…（不新建窗口）", file=sys.stderr, flush=True)
        if "chat/receive" not in (current_url or ""):
            await client._call("Page.navigate", {"url": chat_url})
            await asyncio.sleep(5)
        await client._call("Page.addScriptToEvaluateOnNewDocument", {"source": DISABLE_WS_JS})
        await _reload_star_tab(client)
        try:
            print("单页模式视口：", await client.evaluate("JSON.stringify([innerWidth,innerHeight])"),
                  file=sys.stderr, flush=True)
        except Exception:
            pass
    else:
        if target_id:
            ws = cdp.find_target_ws(args.port, target_id)
            if ws:
                client = cdp.CDP(ws)
                print(f"复用已有后台页卡 {target_id[:12]}…（不新建窗口）", file=sys.stderr, flush=True)
                await _reload_star_tab(client)
        if client is None:
            client, target_id = await _new_star_tab(args.port, chat_url)
            # 新页卡同样先注入禁用实时推送，再刷新一次做干净初始化
            await client._call("Page.addScriptToEvaluateOnNewDocument", {"source": DISABLE_WS_JS})
            await _reload_star_tab(client)
    await _close_modals(client, "轮次开始")
    # 星标会话懒加载（历史上千条）：先算时间窗，只滚到窗口起点为止。
    win_start_hint, _, _ = customer_window(args)
    # 多 worker 时只让一个进程真正去翻星标列表，其余进程读同一份快照。
    # 各进程自己翻的结果不可信：隐藏窗口的懒加载进度差别很大，实测同一时刻
    # 两个 worker 拿到 [145, 551]、甚至 [29, 0]，分片和游标会整体错乱。
    stars: list[dict] = []
    snapshot_in = str(getattr(args, "star_snapshot_in", "") or "")
    if snapshot_in:
        try:
            stars = json.loads(Path(snapshot_in).read_text(encoding="utf-8")) or []
            report["snapshot_used"] = True
            print(f"使用共享星标快照：{len(stars)} 个", file=sys.stderr, flush=True)
        except Exception as exc:  # noqa: BLE001
            print(f"快照不可用（{type(exc).__name__}），改为现场加载", file=sys.stderr, flush=True)
            stars = []
    if not stars:
        stars = await _load_all_stars(client, since_ts=win_start_hint)
        if not stars:
            raw = await client.evaluate(JS_STAR_LIST)
            try:
                stars = json.loads(raw).get("items", []) if isinstance(raw, str) else (raw or {}).get("items", [])
            except Exception:
                stars = []
    report["starred"] = len(stars)
    snapshot_out = str(getattr(args, "star_snapshot_out", "") or "")
    if snapshot_out and stars:
        try:
            Path(snapshot_out).parent.mkdir(parents=True, exist_ok=True)
            Path(snapshot_out).write_text(json.dumps(stars, ensure_ascii=False), encoding="utf-8")
            report["snapshot_out"] = snapshot_out
            print(f"星标快照已写入 {snapshot_out}（{len(stars)} 个）", file=sys.stderr, flush=True)
        except Exception as exc:  # noqa: BLE001
            print(f"写星标快照失败：{type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
    print(f"星标客户 {len(stars)} 个，本地候选 {len(rows)} 条", file=sys.stderr, flush=True)
    if getattr(args, "load_only", False):
        # 只负责产出快照，不处理任何客户
        report["load_only"] = True
        report["target_id"] = target_id
        return report

    if getattr(args, "star_name", ""):
        raw_names = str(args.star_name).replace("，", ",").replace(";", ",").replace("；", ",")
        names = {n.strip() for n in raw_names.split(",") if n.strip()}
        # 星标名可能写着多个号码（"8600796458 8503484209"），命中任意一个即算指定客户
        stars = [s for s in stars
                 if names & {t for t in str(s.get("name") or "").replace(",", " ").split()}]
        report["star_name_filter"] = sorted(names)
        print(f"定向客户 {sorted(names)}：命中星标 {len(stars)} 个", file=sys.stderr, flush=True)
        if not stars:
            print("定向客户一个都没命中（检查号码是否在星标列表里）", file=sys.stderr, flush=True)
    # 只看界面固定的星标颜色（默认黄星 #FF9900）：其他标记色不进本轮
    star_color = str(getattr(args, "star_color", "") or "").strip()
    if star_color:
        before = len(stars)
        stars = [s for s in stars if is_want_star_color(s.get("color"), star_color)]
        report["star_color"] = star_color
        report["star_color_filtered"] = len(stars)
        label = star_color_label(star_color)
        print(f"{label}：{len(stars)}/{before} 个", file=sys.stderr, flush=True)
    # 2026-12-11：独立闲置星标清理——扫全量星标，超48h无消息的直接入队取消。
    # 不依赖当月窗口/客户处理流程（老客户被时间窗过滤掉，永远走不到 idle_unstar_if_old）。
    # 只让 worker1 做，避免多worker重复入队。
    if (not getattr(args, "dry_run", False)
            and int(getattr(args, "worker_id", 0) or 0) <= 1):
        try:
            _cutoff = time.time() - IDLE_UNSTAR_HOURS * 3600
            _idle = [s for s in stars
                     if 0 < float(s.get("lastChatTime") or 0) < _cutoff]
            _queued = 0
            for s in _idle:
                _oid = str(s.get("openid") or "")
                if not _oid:
                    continue
                db.add_star_pending(TENANT, {
                    "candidate_id": f"idle-{_oid}",
                    "order_no": "",
                    "device_no": (_name_tokens(str(s.get("name") or "")) or [""])[0],
                    "openid": _oid,
                    "app_id": str(s.get("wechatapp_id") or ""),
                    "star_color": str(s.get("color") or ""),
                    "actor": ACTOR,
                })
                _queued += 1
            if _queued:
                report["idle_unstar_global"] = _queued
                print(f"[闲置清理] 全量扫描入队 {_queued}/{len(stars)} 个超 {int(IDLE_UNSTAR_HOURS)}h 无消息的星标",
                      file=sys.stderr, flush=True)
        except Exception as exc:
            print(f"[闲置清理] 异常：{type(exc).__name__}", file=sys.stderr, flush=True)
    # 抓取客户的时间窗：界面设置的范围优先，未设置则回退「当月」。
    win_start, win_end, win_label = customer_window(args)
    if win_start is not None or win_end is not None:
        before = len(stars)
        kept = []
        for s in stars:
            t = float(s.get("lastChatTime") or 0)
            if (win_start is None or t >= win_start) and (win_end is None or t <= win_end):
                kept.append(s)
        stars = kept
        report["window"] = {"label": win_label,
                            "from": str(getattr(args, "from_date", "") or ""),
                            "to": str(getattr(args, "to_date", "") or "")}
        report["customers_in_window"] = len(stars)
        print(f"客户时间范围 {win_label}：{len(stars)}/{before} 个",
              file=sys.stderr, flush=True)
    # 准实时：只处理最近 N 分钟有新消息的星标客户，其余跳过，单轮从 20+ 分钟降到 1-2 分钟
    recent_minutes = int(getattr(args, "recent_minutes", 0) or 0)
    if recent_minutes > 0:
        cutoff = time.time() - recent_minutes * 60
        before = len(stars)
        stars = [s for s in stars if float(s.get("lastChatTime") or 0) >= cutoff]
        print(f"仅处理最近 {recent_minutes} 分钟有消息的星标客户：{len(stars)}/{before} 个",
              file=sys.stderr, flush=True)
    # 2026-12-11：先剔除冷却客户再切片，避免窗口被冷却客户占满导致空转
    _cd_all = _load_cooldown()
    stars_active = [s for s in stars if not _cooldown_active(s, _cd_all)]
    if len(stars_active) != len(stars):
        print(f"[冷却] 全量剔除 {len(stars)-len(stars_active)}/{len(stars)} 个冷却客户后再按游标切片",
              file=sys.stderr, flush=True)
    # 每轮上限 + 游标轮转：基于活跃客户数（剔除冷却后）
    window_total = len(stars_active)
    report["customers_in_window"] = window_total
    skip = max(0, int(getattr(args, "skip", 0) or 0))
    if window_total and skip >= window_total:
        skip = 0  # 轮完一圈回到开头
    limit = max(1, int(getattr(args, "limit", 40) or 40))
    served_all = stars_active[skip: skip + limit]
    report["window_end"] = skip + len(served_all)
    # 多 worker：两个 worker 面对同一个游标窗口，按 openid 稳定哈希互斥取一半客户。
    # 用哈希而不是「前半/后半」是因为两个 worker 各自加载的列表条数可能不同
    # （懒加载进度差异），按下标切会错位，造成重复处理或整段漏掉。
    shard_total = max(1, int(getattr(args, "shard_total", 1) or 1))
    shard_index = min(shard_total, max(1, int(getattr(args, "shard_index", 1) or 1)))
    served = served_all
    if shard_total > 1:
        served = [s for s in served_all
                  if _shard_slot(str(s.get("openid") or s.get("name") or ""), shard_total)
                  == shard_index - 1]
        report["shard_total"] = shard_total
        report["shard_index"] = shard_index
        report["shard_count"] = len(served)
        # 记下本片要处理的客户键，合并时用来核对有没有重复（两个 worker 撞同一客户）
        report["shard_keys"] = [str(s.get("openid") or s.get("name") or "") for s in served]
        print(f"分片 {shard_index}/{shard_total}：本片 {len(served)}/{len(served_all)} 个",
              file=sys.stderr, flush=True)
    report["served_from"] = skip
    report["served_to"] = skip  # 每处理完一个再 +1，预算耗尽时游标只推进到已处理的位置
    if window_total:
        print(f"本轮处理第 {skip + 1}~{skip + len(served_all)} 个 / 窗口内共 {window_total} 个",
              file=sys.stderr, flush=True)
    handled: set[str] = set()
    async def _one(star: dict) -> None:
        global _LAST_AFTER_QUERY
        openid = str(star.get("openid") or "")
        if not openid:
            return
        via_dom = False

        def idle_unstar_if_old() -> None:
            """2026-12-07 用户规则：引导超 48 小时且本轮没登记成功 → 取消星标。

            理由：付款必须在引导次日 23:59 前才算业绩；引导已过 48 小时的客户，
            之后再订购也必然超期、不符合规则。留着星标只会每轮白查（占 5s 售后名额）。
            查询失败（限频/网络）导致的跳过不取消，避免误删还能跟进的客户。
            """
            last_chat = float(star.get("lastChatTime") or 0)
            if not last_chat or last_chat >= time.time() - IDLE_UNSTAR_HOURS * 3600:
                return
            if getattr(args, "dry_run", False):
                return
            try:
                db.add_star_pending(TENANT, {
                    "candidate_id": f"idle-{openid}",
                    "order_no": "",
                    "device_no": (_name_tokens(str(star.get("name") or "")) or [""])[0],
                    "openid": openid,
                    "app_id": str(star.get("wechatapp_id") or ""),
                    "star_color": str(star.get("color") or ""),
                    "actor": ACTOR,
                })
                report["idle_unstar"] = int(report.get("idle_unstar") or 0) + 1
            except Exception:
                pass

        async def _open_and_read() -> dict:
            """打开会话并读消息。

            优先「点列表项」：switchFriend 只改 store，聊天视图和右侧客户资料 iframe
            都不会挂载，导致后面拿不到充值订单证据；点击列表项等价人工操作，面板才会出现。
            """
            nonlocal via_dom
            dom = await _open_star_dom(client, openid, str(star.get("name") or ""))
            if dom.get("ok"):
                r = await _read_chat(client)
                if r.get("ok"):
                    via_dom = True
                    # 点开后消息是异步拉的，稍等再读，避免把加载慢当成「无消息」
                    for _ in range(12):
                        if r.get("messages"):
                            break
                        await asyncio.sleep(0.5)
                        r = await _read_chat(client)
                    return r
            else:
                print(f"[{star.get('name')}] 列表点击打开失败（{dom.get('reason')}），回退 switchFriend",
                      file=sys.stderr, flush=True)
            raw2 = await client.evaluate(_open_star_js(openid, _SNAP.get(openid)))
            return json.loads(raw2) if isinstance(raw2, str) else (raw2 or {})

        # ── 先查售后订单，再决定要不要打开会话 ──
        # 每轮 20 个客户里通常只有 2~6 个真有可提交的单，其余十几个如果先打开会话
        # 再查单，等于白等 2~3 秒/个的「打开 + 消息渲染」。售后查询本身就是串行限速的
        # 硬成本（5 秒/个），放在最前面做，后面的聊天读取才能真正变成按需执行。
        star_name = str(star.get("name") or "").strip()
        candidate_rows: list[dict] = []
        after_error = ""
        usable: list[dict] = []
        force_order = getattr(args, "force_order", "")
        if after_ok:
            # 星标名经常写多个号码（"8314077675 /39"、"5563495849 5563498446"），
            # 直接拿整串查售后会 0 结果；拆成单个号码逐个试，命中即停。
            tokens_for_query = _name_tokens(star_name)
            # 查单范围：默认 fallback=先查普通推广，找不到可登记单才查自定义收款。
            # 大部分客户有普通单，只查一次省 5s 限速；少数没有的才补查第二种。
            # normal=只查普通 / custom=只查自定义 / both=两种都查（旧行为）。
            query_scope = str(os.environ.get("WORKBENCH_STAR_QUERY_SCOPE", "fallback")).strip().lower()

            claimed = _claimed_order_numbers()
            zl = ZhimaLocalConnector(load_connector_config().get("zhima_local"))
            zl_ok = zl.authenticate().get("ok")

            async def _fetch_orders(token: str, custom: bool) -> tuple[list[dict], str]:
                """按一种订单类型查单，返回 (规范化订单列表, 错误信息)。

                普通推广订单：优先本机 9900（0.8s/单、无限频锁），失败/未授权再回落售后原站。
                自定义收款订单：9900 没有这类，只能走售后原站（5s 限速锁）。
                """
                rows: list[dict] = []
                err = ""
                if not custom and zl_ok:
                    try:
                        res = zl.query_orders(token)
                        if res.get("ok"):
                            rows = res.get("orders") or []
                        else:
                            err = str(res.get("error") or "")
                    except Exception as exc:  # noqa: BLE001
                        err = f"{type(exc).__name__}: {exc}"
                    if not rows:
                        print(f"[{star_name}] 9900 查单无结果({err[:60]})，回落售后原站",
                              file=sys.stderr, flush=True)
                if not rows:
                    fetch = after.query_custom_collection_orders if custom else after.query_promotion_orders
                    await _acquire_after_query_slot()
                    try:
                        res = fetch(token)
                        _LAST_AFTER_QUERY = time.time()
                        if not res.get("ok"):
                            return [], str(res.get("error") or "售后查询失败")
                        rows = res.get("orders") or res.get("items") or []
                    except Exception as exc:  # noqa: BLE001
                        _LAST_AFTER_QUERY = time.time()
                        return [], f"{type(exc).__name__}: {exc}"
                return [_normalize_order(r, claimed) for r in rows if isinstance(r, dict)], err

            def _usable_from(rows: list[dict]) -> list[dict]:
                if force_order:
                    return [o for o in rows if str(o.get("orderNo") or "") == force_order]
                # 用户 2026-12-05 确认：首充也算业绩（此前只认续费，导致星标列表里
                # 12-01~12-03 的首充单被跳过、进度卡住）。允许「续费 / 首次充值 / 首充」，
                # 其余条件不变：已支付、非余额支付、未申请。
                # 如需恢复只认续费，设 WORKBENCH_ALLOW_FIRST_RECHARGE=0。
                allow_first = os.environ.get("WORKBENCH_ALLOW_FIRST_RECHARGE", "1") != "0"
                allowed_types = {"续费", "首次充值", "首充"} if allow_first else {"续费"}
                return [o for o in rows
                        if str(o.get("rechargeType") or "") in allowed_types
                        and str(o.get("orderStatus") or "") == "已支付"
                        and str(o.get("payMethod") or "") != "余额支付"
                        and not (o.get("claimFlags") or {}).get("hasPendingClaim")
                        and not (o.get("claimFlags") or {}).get("hasApprovedClaim")]

            orders: list[dict] = []
            extra_orders: list[dict] = []  # fallback 时补查的自定义收款订单
            after_error = ""
            for token in tokens_for_query[:4]:
                # 售后原站查询有频率限制：整轮 20 个客户用 5s，两个 worker 共用全局锁串行。
                first_custom = query_scope == "custom"
                rows1, err1 = await _fetch_orders(token, first_custom)
                orders = rows1
                after_error = err1
                if orders:
                    # fallback 模式：普通单查到了但全被过滤掉（不可登记）→ 补查自定义
                    if query_scope == "fallback" and not first_custom and not _usable_from(orders):
                        rows2, err2 = await _fetch_orders(token, True)
                        extra_orders = rows2
                        if not after_error:
                            after_error = err2
                        print(f"[{star_name}] 普通单无可用项，补查自定义收款：{len(rows2)} 条",
                              file=sys.stderr, flush=True)
                    break
                # 该 token 查不到：fallback 模式补查自定义
                if query_scope == "fallback" and not first_custom:
                    rows2, err2 = await _fetch_orders(token, True)
                    extra_orders = rows2
                    if not after_error:
                        after_error = err2
                    if rows2:
                        print(f"[{star_name}] 普通单无结果，补查自定义收款：{len(rows2)} 条",
                              file=sys.stderr, flush=True)
                        break
                if query_scope == "both":
                    rows2, err2 = await _fetch_orders(token, True)
                    extra_orders = rows2
                    if not after_error:
                        after_error = err2
                    if rows2:
                        break
                if not first_custom and query_scope == "custom":
                    break
            # 用户 2026-12-05 确认：日期范围只以「星标列表里客户的消息时间」为准，
            # 客户在范围内即入选，其名下订单不再按付款日期二次过滤。
            # 归属判定（付款须在人工引导后、引导次日 23:59 前）保持不变，仍是提交闸门。
            # 如需恢复「订单付款时间也要在范围内」，设 WORKBENCH_ORDER_DATE_FILTER=1。
            def _in_window(o: dict) -> bool:
                if os.environ.get("WORKBENCH_ORDER_DATE_FILTER", "0") == "1":
                    paid_dt = attribution.parse_time(o.get("paidAt"))
                    if not paid_dt:
                        return False
                    paid_ts = paid_dt.timestamp()
                    if win_start is not None and paid_ts < win_start:
                        return False
                    if win_end is not None and paid_ts > win_end:
                        return False
                    if win_start is None and win_end is None and getattr(args, "month_only", True):
                        month_begin = datetime.now().replace(
                            day=1, hour=0, minute=0, second=0, microsecond=0)
                        if paid_dt < month_begin:
                            return False
                return True

            def _final_usable(rows: list[dict]) -> list[dict]:
                picked = _usable_from(rows)
                kept = [o for o in picked if _in_window(o)]
                if len(kept) != len(picked):
                    print(f"[{star_name}] 排除时间窗外订单 {len(picked) - len(kept)} 条",
                          file=sys.stderr, flush=True)
                return kept

            usable = _final_usable(orders)
            # fallback：普通单整体不可用（含时间窗外）→ 用补查的自定义收款订单
            if not usable and extra_orders:
                custom_usable = _final_usable(extra_orders)
                if custom_usable:
                    print(f"[{star_name}] 普通单无可用项，改用自定义收款 {len(custom_usable)} 条",
                          file=sys.stderr, flush=True)
                    usable = custom_usable
            if force_order and usable:
                print(f"[{star_name}] 指定订单 {force_order}：找到 {len(usable)} 条",
                      file=sys.stderr, flush=True)
        if not usable:
            if after_error:
                reason = f"售后查询失败：{after_error}"
            elif not after_ok:
                reason = "售后未登录，无法查单"
            elif not _name_tokens(star_name):
                reason = "星标名里没有可查的号码"
            else:
                reason = "无已支付且未申请的续费单（未打开会话）"
                idle_unstar_if_old()  # 引导/最后消息超 48h 且查无单 → 取消星标
            report["skipped"].append({"star": star_name, "reason": reason})
            return

        try:
            res = await _open_and_read()
            if not res.get("ok") and res.get("stale"):
                # 切会话没刷新干净：回退一次整页重载再打开（保证证据链正确）
                print(f"[{star.get('name')}] 会话残留，回退重载后重试", file=sys.stderr, flush=True)
                await _reload_star_tab(client)
                res = await _open_and_read()
            if not res.get("ok") and "未找到" in str(res.get("error") or ""):
                # 滚动加载后列表会丢项：先滚到它，再打开一次
                if await _scroll_find_star(client, openid):
                    res = await _open_and_read()
            if not res.get("ok"):
                report["skipped"].append({"star": star.get("name"), "reason": res.get("error", "打开会话失败")})
                return
            await _close_modals(client, star.get("name") or "")
            messages = res.get("messages") or []
            if not messages:
                # 会话常见于「已关闭」：先拉离线历史，再给足时间等它渲染出来
                # （之前只等约 4 秒就判定“无消息”，会误跳过加载慢的客户）
                try:
                    await client.evaluate(
                        "(()=>{const st=document.querySelector('#app').__vue__.$store;"
                        "st.dispatch('getOfflineMessage',{openid:%s,wechatapp_id:%s});return 1})()"
                        % (json.dumps(openid), json.dumps(str(star.get("wechatapp_id") or ""))))
                except Exception:
                    pass
                probe_msg = ("(()=>{const ms=(document.querySelector('#app').__vue__.$store.state.chat||{}).messages||[];"
                             "return ms.length})()")
                for _ in range(24):          # 最多再等 12 秒
                    await asyncio.sleep(0.5)
                    try:
                        if int(await client.evaluate(probe_msg) or 0) > 0:
                            break
                    except Exception:
                        pass
                raw2 = await client.evaluate(_open_star_js(openid, _SNAP.get(openid)))
                res = json.loads(raw2) if isinstance(raw2, str) else (raw2 or {})
                if via_dom and not (res.get("messages") or []):
                    # 走的是列表点击：再读一次 store 即可，别为了取消息再切一次会话
                    res = await _read_chat(client)
                messages = res.get("messages") or []
                if messages:
                    print(f"[{star.get('name')}] 离线历史拉取后拿到 {len(messages)} 条消息",
                          file=sys.stderr, flush=True)
            # 2026-12-06 卡单真正根因（已用 03141168 坐实）：
            # 客服系统的 getOfflineMessage action 写死 current_page=0，只拿最近 40 条
            # （付款后的答疑），引导话术在第 1 页（更早 20 条），永远读不到。
            # 修复：带 Token header 直接调 /message/historyMsg，循环翻页直到空，
            # 合并全部历史消息再判定。03141168 翻到 page=1 拿到 07:06:48/07:07:56 引导。
            # 2026-12-06：改为「有可用订单就翻页」。原来仅在「当前消息无引导」时才翻，
            # 但 2500860539 当前 40 条里有一句「订购的售后权益」（含"订购"）被误判为有引导，
            # 因而不翻页，漏掉更早分页里真正的引导「套餐到期重新订购」。
            if usable:
                try:
                    _hist_expr = JS_HISTORY_MSG_PAGED.replace(
                        "/*OPENID*/", json.dumps(openid)
                    ).replace("/*APPID*/", json.dumps(str(star.get("wechatapp_id") or "")))
                    _hist_raw = await client.evaluate(_hist_expr)
                    hist = json.loads(_hist_raw) if isinstance(_hist_raw, str) else (_hist_raw or {})
                    extra = hist.get("messages") or []
                    if extra:
                        # 规范化成和 _read_chat 一致的结构；按 MsgId 去重后合并
                        have = {str(m.get("MsgId") or "") for m in messages}
                        for m in extra:
                            mid = str(m.get("MsgId") or "")
                            if mid and mid in have:
                                continue
                            have.add(mid)
                            messages.append(m)
                        print(f"[{star.get('name')}] 翻页补拉历史 +{len(extra)} 条"
                              f"（共 {hist.get('pages')} 页，总 {len(messages)} 条）",
                              file=sys.stderr, flush=True)
                except Exception as exc:  # noqa: BLE001
                    print(f"[{star.get('name')}] 翻页补拉历史失败：{type(exc).__name__}: {exc}",
                          file=sys.stderr, flush=True)
            # 用户 2026-12-05：聊天记录按「界面显示的发送者名称」判本人——
            # 只有显示「我」或当前登录账号名（黄天胜）的客服消息才算本人业绩；
            # 协作号/同事即使 FromUserName 是数字 ID，只要显示名不是「我」/登录名就不算。
            # 拿不到登录账号就一律不提交（fail closed）。
            login_id = str(res.get("login_staff_id") or "")
            login_name = str(res.get("login_staff_name") or "")
            raw_messages = list(messages)
            report["login_staff"] = {"id": login_id, "name": login_name}
            if not login_id:
                report["skipped"].append({"star": star.get("name"),
                    "reason": "读不到当前登录芝麻账号，无法按登录账号判定，本轮不提交"})
                return
            # 用户 2026-12-05 确认：界面蓝色气泡标「我」= mine=true，
            # 即使底层 name 字段写的是协作同事名字（如张浩钊），界面也渲染成「我」。
            # 因此本人响应以 mine 标记为准（排除自动回复），不用 name/display_name 判断。
            def _is_mine_display(m: dict) -> bool:
                if str(m.get("is_customer") or "") == "1":
                    return False
                if not bool(m.get("mine")):
                    return False
                # 2026-12-10：mine 标志不可靠——同事消息（罗等/曾睿熙）在 store 里也被标 mine=true，
                # 但界面显示的是同事名，不是「我」/登录账号名。必须按显示名二次校验。
                # 规则(用户确认)：本人 = 界面显示「我」 或 登录账号名 或 空名(协作号无显示名)；
                # 其他具体人名（同事）一律不算，即使 mine=true。
                _dn = str(m.get("display_name") or m.get("kefu_name") or "").strip()
                if _dn == "自动回复":
                    return False
                if _dn and _dn != "我" and _dn != login_name:
                    return False
                return True
            # 2026-12-06：截图 JS 会把非 loginId 的客服消息当「别的客服」隐藏。
            # 但协作号发的消息界面也显示「我」（mine=true），按用户规则算本人证据。
            # 把这些消息的 FromUserName 统一成 login_id，避免被截图隐藏。
            def _msg_from(m: dict) -> str:
                fm = str(m.get("FromUserName") or "")
                # 2026-12-10：只用「显示名校验通过的本人消息」改写 FromUserName。
                # 同事消息(罗等/曾睿熙)虽 mine=true，但显示名不是我/登录名，
                # 保持原 FromUserName → 截图JS会把它们当别的客服隐藏。
                if _is_mine_display(m):
                    return login_id or fm
                return fm
            msg_from = {str(m.get("MsgId") or ""): _msg_from(m)
                        for m in raw_messages if m.get("MsgId")}
            messages = [m for m in raw_messages
                        if str(m.get("is_customer") or "") == "1"
                        or _is_mine_display(m)
                        or not str(m.get("FromUserName") or "")]
            print(f"[{star.get('name')}] 登录账号 {login_name}（{login_id}，按界面「我」标记判定）："
                  f"保留 {len(messages)}/{len(raw_messages)} 条消息", file=sys.stderr, flush=True)
            tokens = _device_tokens(messages)
            # MsgId -> 毫秒时间：界面上的时间文案没有年份（"09/28 17:48:52"），
            # 定位只能靠这张表，否则有聊天记录的会话会被误判成"付款前无消息"
            msg_times = {str(m.get("MsgId") or ""): int(m.get("create_time_msec") or 0)
                         for m in messages if m.get("MsgId")}
            # 订单已在打开会话前查好（usable），这里只做「付款时间 vs 聊天锚点」匹配，
            if usable:
                # 用户规则：截图里最后一句引导时间要早于支付时间。
                # 因此用聊天里最后一条客服消息作锚点，选付款在它之后且最接近的那单，
                # 避免误选几个月前、与本次聊天无关的未申请订单。
                    def _ts(v: Any) -> float:
                        dt = attribution.parse_time(v)
                        return dt.timestamp() if dt else 0.0
                    staff_msgs = _staff_messages(messages)
                    latest_msg = max((_ts(m.get("create_time_msec") or m.get("create_time"))
                                      for m in messages), default=0.0)
                    # 锚点用「聊天最后消息时间 - 7天」：订单付款应在本次会话期间或紧邻，
                    # 不能拿几个月前的旧单（付款后的客服回复会污染最后消息时间，故留 7 天窗口）
                    anchor = max(0.0, latest_msg - 7 * 86400) if latest_msg else 0.0
                    after_anchor = [o for o in usable if anchor and _ts(o.get("paidAt")) >= anchor]
                    print(f"[{star.get('name')}] 选单锚点={datetime.fromtimestamp(anchor).isoformat() if anchor else '无'} "
                          f"客服消息={len(staff_msgs)} 可用单={len(usable)} 锚点后单={len(after_anchor)}",
                          file=sys.stderr, flush=True)
                    # 用户 2026-12-02：同一客户符合规则的订单每一笔都要单独登记，不再只取一笔。
                    # 2026-12-05：去掉订单日期窗后不能回退到「全部可用单」——那会把几个月前的
                    # 老单也拉进来白截图（归属判定虽会拦，但浪费大量时间）。没有锚点后订单就跳过。
                    selected = after_anchor
                    if not selected:
                        print(f"[{star_name}] 无「聊天锚点后」的订单，跳过（不回退老单）",
                              file=sys.stderr, flush=True)
                    selected = sorted(selected, key=lambda x: _ts(x.get("paidAt")), reverse=True)[:6]
                    print(f"[{star.get('name')}] 本轮逐笔登记 {len(selected)} 笔",
                          file=sys.stderr, flush=True)
                    for order in selected:
                        facts_new = {
                            "order_no": str(order.get("orderNo") or ""),
                            "order_time": str(order.get("paidAt") or ""),
                            "order_vcode": str(order.get("deviceNo") or star_name),
                            "order_phone": star_name,
                            "order_account": str(order.get("agentName") or ""),
                            "meal_name": str(order.get("productName") or ""),
                            "recharge_type": str(order.get("rechargeType") or ""),
                            "is_renewal": True,
                            "order_amount": order.get("orderAmount"),
                            "source_label": str(order.get("sourceLabel") or ""),
                            "pay_method": str(order.get("payMethod") or ""),
                        }
                        candidate = {
                            "candidate_key": "star:" + facts_new["order_no"],
                            "order_no": facts_new["order_no"],
                            "device_no": str(order.get("deviceNo") or star_name),
                            "status": "eligible", "decision": "eligible",
                            "title": f"星标客户续费订单 {facts_new['order_no']}",
                            "message": "星标客户列表 + 售后推广订单（只读）",
                            "reason_codes": ["starred_customer", "renewal_paid"],
                            "confidence": 0.8,
                            "facts": facts_new,
                            "evidence": {"aftersales_order": order, "star": star},
                        }
                        new_cid = db.save_claim_candidate(TENANT, candidate)
                        saved = db.get_claim_candidate(TENANT, new_cid)
                        if saved:
                            candidate_rows.append(saved)
            if not candidate_rows:
                # 走到这里说明售后确实有可用单，但和聊天的引导时间对不上（锚点之后没有单）
                reason = (f"售后查询失败：{after_error}" if after_error
                          else "有续费单但与聊天引导时间对不上，本轮不提交")
                # 引导超 48h 的旧单：之后再订购也必然超期，取消星标免得每轮白查
                if not after_error:
                    idle_unstar_if_old()
                report["skipped"].append({"star": star.get("name"), "reason": reason})
                return
            for row in candidate_rows:
                cid = str(row.get("id"))
                if cid in handled:
                    continue
                handled.add(cid)
                report["matched"] += 1
                facts = row.get("facts") or {}
                device = str(facts.get("order_vcode") or row.get("device_no") or "")
                print(f"[{star.get('name')}] 匹配候选 {cid}", file=sys.stderr, flush=True)
                # 取消星标身份：星标路径建的候选没有 o-format openid，用芝麻只读订单补齐，
                # 否则登记后的「取消星标欠账」会缺身份、永远执行不了（历史遗留问题）。
                evidence0 = dict((db.get_claim_candidate(TENANT, cid) or {}).get("evidence") or {})
                if not (evidence0.get("zhima_identity") or {}).get("openid"):
                    ident = _zhima_identity(device, str(facts.get("order_no") or ""))
                    if ident:
                        evidence0["zhima_identity"] = ident
                        db.update_claim_candidate_evidence(TENANT, cid, evidence0)
                        print(f"[{star.get('name')}] 补星标身份 openid={ident['openid'][:12]}… app={ident['app_id']}",
                              file=sys.stderr, flush=True)
                    else:
                        print(f"[{star.get('name')}] 星标身份补齐失败（芝麻只读订单未命中），取消星标会缺 openid",
                              file=sys.stderr, flush=True)
                # 归属判定
                try:
                    payment = facts.get("order_time") or facts.get("paid_at")
                    is_custom_collection = str(facts.get("source_label") or "") == "自定义收款"
                    # 用户 2026-12-05：messages 已按「显示名=我/登录名」过滤，剩下的
                    # 客服消息就都是本人响应，不再按 FromUserName 二次过滤（协作号显示名
                    # 若不是「我」/登录名，已在前面被排除）。
                    login_staff_msgs = _staff_messages(messages)
                    if not login_staff_msgs and not is_custom_collection:
                        report["skipped"].append({
                            "star": star.get("name"), "candidate": cid,
                            "reason": f"聊天里没有登录账号 {login_name} 的人工响应，不符合规则"})
                        continue
                    # staff_id 传空：messages 里非客户消息已确认是本人，attribution 不再按 ID 过滤
                    verdict = attribution.judge_attribution(payment, _staff_messages(messages), "")
                    # 自定义收款：客户在聊天里直接发支付消息，付款后的「感谢支持」不是引导，
                    # 按常规会被判「付款早于最后响应」；只要有客户支付证据就放行。
                    if is_custom_collection and not verdict.get("valid"):
                        verdict.update(
                            valid=True,
                            reason=f"自定义收款：聊天内客户支付消息视为有效证据（原判定：{verdict.get('reason')}）",
                            code="custom_collection_paid",
                        )
                        if not verdict.get("owner"):
                            verdict["owner"] = login_id
                    verdict["openid"] = openid
                    verdict["app_id"] = str(star.get("wechatapp_id") or "")
                    verdict["search"] = {"source": "starred", "name": star.get("name"),
                                         "tokens": tokens[:10]}
                    evidence = dict((db.get_claim_candidate(TENANT, cid) or {}).get("evidence") or {})
                    evidence["attribution"] = verdict
                    db.update_claim_candidate_evidence(TENANT, cid, evidence)
                    db.add_audit(TENANT, ACTOR, "claim.attribution.judge", cid,
                                 "ok" if verdict.get("valid") else "invalid",
                                 {"code": verdict.get("code"), "source": "starred",
                                  "payment": verdict.get("payment_time")})
                    if not verdict.get("valid"):
                        # 超期(window_expired)/归属无效且引导超 48h → 取消星标（之后订购也不符合规则）
                        idle_unstar_if_old()
                        report["skipped"].append({"star": star.get("name"), "candidate": cid,
                                                  "reason": f"业绩判定无效：{verdict.get('reason')}"})
                except Exception as exc:
                    report["errors"].append({"candidate": cid,
                                             "error": f"归属判定失败：{type(exc).__name__}: {exc}"})
                    continue
                # 校验会话确实停在目标客户（禁用 WebSocket 后应稳定）
                friend_name = await client.evaluate(
                    "(()=>{const f=document.querySelector('#app')?.__vue__?.$store?.state?.chat?.friend||{};return f.name})()")
                if str(friend_name or "") != str(star.get("name") or ""):
                    report["skipped"].append({"candidate": cid,
                                              "reason": f"会话串台：当前={friend_name}，期望={star.get('name')}"})
                    continue
                # 2026-12-06 防串台闸门：截图前必须确认当前打开的会话就是本客户。
                # 曾出现提交 8640517354 的单、截图却是 03141168 会话（张浩钊发的消息）——
                # 双 worker + 历史注入后会话可能被切走。不一致就跳过，绝不提交错证据。
                try:
                    _cur_openid = str(await client.evaluate(
                        "String((document.querySelector('#app').__vue__.$store.state.chat.friend||{}).openid||'')") or "")
                    _want_openid = str(openid or "")
                    if _cur_openid and _want_openid and _cur_openid != _want_openid:
                        report["skipped"].append({
                            "candidate": cid,
                            "reason": f"截图前会话串台：当前 {_cur_openid[:16]} ≠ 目标 {_want_openid[:16]}，不提交"})
                        continue
                except Exception:  # noqa: BLE001
                    pass  # 拿不到当前会话时靠后续 iframe 校验兜底
                # 打开客户资料 iframe 的「充值订单」，按金额+付款时间定位并展开同一单
                order_info = None
                if not args.no_order_panel:
                    openid_base = openid.split(".")[0]
                    iframe = await _find_iframe(args.port, openid_base, timeout=8, page=client)
                    if iframe is None:
                        # 用户 2026-12-05 确认：资料面板没加载出来时，点一次右侧「客服面板」
                        # 标签就会重新挂载 iframe。先试这个轻量办法，避免整页重载丢会话。
                        try:
                            await client.evaluate(js_click_customer_panel())
                            iframe = await _find_iframe(args.port, openid_base, timeout=10, page=client)
                            if iframe is not None:
                                print(f"[{cid}] 点一次「客服面板」后资料面板已刷新挂载", file=sys.stderr, flush=True)
                        except Exception:
                            pass
                    if iframe is None:
                        # 面板仍没挂上：重载 → 重新点回星标 → 用列表点击重开会话，再找一次面板。
                        print(f"[{cid}] 资料面板未就绪，重载后按列表点击重试…", file=sys.stderr, flush=True)
                        await _reload_star_tab(client)
                        dom2 = await _open_star_dom(client, openid, str(star.get("name") or ""))
                        if dom2.get("ok"):
                            res2 = await _read_chat(client)
                        else:
                            raw2 = await client.evaluate(_open_star_js(openid, _SNAP.get(openid)))
                            res2 = json.loads(raw2) if isinstance(raw2, str) else (raw2 or {})
                        if not res2.get("ok"):
                            report["skipped"].append({"candidate": cid,
                                                      "reason": f"会话重载后仍打不开：{res2.get('error') or res2.get('reason')}，本轮不提交"})
                            continue
                        iframe = await _find_iframe(args.port, openid_base, timeout=15, page=client)
                    if iframe is None:
                        # 重载后再点一次「客服面板」标签兜底（面板有时需要一次点击才挂载）
                        try:
                            await client.evaluate(js_click_customer_panel())
                            iframe = await _find_iframe(args.port, openid_base, timeout=10, page=client)
                        except Exception:
                            pass
                    if iframe is None:
                        # 没有充值订单面板就无法证明「本单已支付」，绝不带着残缺证据提交
                        report["skipped"].append({"candidate": cid,
                                                  "reason": "客户资料面板未就绪（缺充值订单证据），本轮不提交"})
                        continue
                    order_obj = ((db.get_claim_candidate(TENANT, cid) or {}).get("evidence") or {}).get("aftersales_order") or {}
                    # 2026-12-08：售后订单金额字段可能是 orderActualPayMoney / orderMoney，
                    # 不是 orderAmount。金额为空会让充值订单面板回退到模糊匹配，
                    # 双设备号客户可能点开旧单截图（截错证据）。
                    amount = (facts.get("order_amount") or order_obj.get("orderAmount")
                              or order_obj.get("orderActualPayMoney") or order_obj.get("orderMoney") or "")
                    paid_at = str(facts.get("order_time") or "")
                    # 2026-12-08：双设备号客户先切到目标设备，资料面板才会显示对应订单
                    target_dev = str(facts.get("order_vcode") or facts.get("order_iccid") or "").strip()
                    if target_dev:
                        try:
                            raw_sw = await iframe.evaluate(js_switch_device(target_dev))
                            sw = json.loads(raw_sw) if isinstance(raw_sw, str) else (raw_sw or {})
                            print(f"[{cid}] 卡号切换：{str(sw)[:120]}", file=sys.stderr, flush=True)
                            report.setdefault("card_switch", []).append(
                                {"candidate": cid, "target": target_dev, "result": sw})
                            if not sw.get("ok"):
                                report["skipped"].append({"candidate": cid,
                                    "reason": f"卡号切换失败（{target_dev}）：{sw.get('error','')}，不截图避免截错单"})
                                continue
                            if sw.get("switched"):
                                # 切换后 iframe 重建，重新找一次
                                iframe2 = await _find_iframe(args.port, openid_base, timeout=10, page=client)
                                if iframe2 is not None:
                                    iframe = iframe2
                        except Exception as exc:  # noqa: BLE001
                            print(f"[{cid}] 卡号切换异常：{type(exc).__name__}", file=sys.stderr, flush=True)
                    if amount:
                        order_no = str(facts.get("order_no") or "")
                        raw_order = await iframe.evaluate(js_recharge_order(amount, paid_at, order_no))
                        order_info = json.loads(raw_order) if isinstance(raw_order, str) else (raw_order or {})
                        print(f"[{cid}] 充值订单展开：{str(order_info)[:150]}", file=sys.stderr, flush=True)
                        # 审核要求：截图里必须点开本单详情。匹配失败就不提交，避免审核不通过。
                        if order_no and not order_info.get("matched"):
                            report["skipped"].append({
                                "candidate": cid,
                                "reason": f"充值订单未点开本单 {order_no}（面板里没匹配到），本轮不提交"})
                            continue
                # 截整页（左侧星标列表 + 聊天记录 + 中间客户资料/充值订单详情）
                # 视口高度调大，让充值订单展开详情（含充值时间）完整落在截图内
                print(f"[{cid}] 按示例模板截图（滚到付款前引导 + 最小化浮窗）…", file=sys.stderr, flush=True)
                # 聊天记录自动定位：最后一句停在付款前的客服引导，付款后消息不进画面
                dom_n = await _wait_message_dom(client, 10)
                if dom_n == 0:
                    print(f"[{cid}] 聊天 DOM 仍未渲染出消息节点（10s）", file=sys.stderr, flush=True)
                # 用户 2026-11-30 要求：截图前先确认聊天时间是「月-日」或「年-月-日」；
                # 出现「今天/昨天」就点消息旁日期，切到「固定显示日期」，切不过来不提交。
                time_ok, time_info = await _ensure_fixed_date(client, str(star.get("name") or cid))
                report.setdefault("time_display", {})[str(star.get("name") or cid)] = {
                    "ok": time_ok, "mode": time_info.get("mode"),
                    "samples": time_info.get("samples"), "bad": time_info.get("bad")}
                if not time_ok:
                    report["skipped"].append({
                        "candidate": cid,
                        "reason": f"聊天时间非日期格式且未切到固定显示日期（{time_info.get('bad')}），不截图"})
                    continue
                paid_at = str(facts.get("order_time") or facts.get("paid_at") or "")
                paid_ts = attribution.parse_time(paid_at)
                guidance_ids = set()
                guide_texts = []   # 引导话术文本：翻页历史 MsgId 映射失效时靠文本定位截图
                # 2026-12-06：从 raw_messages（全部消息含翻页历史）提取引导文本，
                # 不只依赖 messages（过滤后可能漏掉翻页消息）。
                _guide_candidates = []
                # paid_ts 是 datetime，统一转成 float 时间戳再做减法（否则 datetime - float 抛 TypeError）
                _paid_ts_f = paid_ts.timestamp() if paid_ts else 0
                for m in raw_messages:
                    if str(m.get("is_customer") or "") == "1":
                        continue
                    _c = str(m.get("content") or m.get("Content") or "")
                    _mt0 = attribution.parse_time(m.get("create_time_msec") or m.get("create_time"))
                    _ts0 = _mt0.timestamp() if _mt0 else 0
                    # 2026-12-06：排除一个月前的老答疑（如 11-03「多网通设备实名认证」）。
                    # 引导应在付款前 2 天内，太老的含"订购"字样消息不是本次引导。
                    _too_old = bool(_paid_ts_f and _ts0 and (_paid_ts_f - _ts0) > 2 * 86400)
                    if (not _paid_ts_f or not _ts0 or _ts0 <= _paid_ts_f) and not _too_old and is_renew_guidance({"content": _c}):
                        if _c and _c not in guide_texts:
                            guide_texts.append(_c.strip())
                            _guide_candidates.append((_ts0, _c.strip()))
                # 按时间倒序：最接近付款的引导排最前，截图优先锁定它
                if _guide_candidates:
                    _guide_candidates.sort(key=lambda x: x[0], reverse=True)
                    guide_texts = [c for _, c in _guide_candidates]
                for m in messages:
                    # messages 已按显示名过滤（只含客户+本人），客服消息无需再按 ID 判断
                    if str(m.get("is_customer") or "") == "1":
                        continue
                    mt = attribution.parse_time(m.get("create_time_msec") or m.get("create_time"))
                    if (not paid_ts or not mt or mt <= paid_ts) and is_renew_guidance(m):
                        if m.get("MsgId"):
                            guidance_ids.add(str(m["MsgId"]))
                        _gt = str(m.get("content") or m.get("Content") or "").strip()
                        if _gt and _gt not in guide_texts:
                            guide_texts.append(_gt)
                # 自定义收款：客户在聊天里直接发支付消息（订单号/金额），售后没有对应账单面板，
                # 截图只要有这条消息即可，不强制要求付款前的「引导续费」消息。
                is_custom_collection = str(facts.get("source_label") or "") == "自定义收款"
                if not guidance_ids and not is_custom_collection:
                    report["skipped"].append({
                        "candidate": cid,
                        "reason": "付款前没有登录账号的引导续费消息（纯答疑不算），不截图"})
                    continue
                print(f"[{cid}] 引导续费消息 {len(guidance_ids)} 条 · 自定义收款={is_custom_collection}",
                      file=sys.stderr, flush=True)
                if is_custom_collection:
                    _raw_scroll = await client.evaluate(js_scroll_to_custom_payment(
                        facts.get("order_amount"), str(facts.get("order_no") or ""),
                        paid_at, msg_times, msg_from, openid))
                else:
                    _raw_scroll = await client.evaluate(js_scroll_to_payment(paid_at, msg_times,
                                                                 msg_from, login_id, openid, guidance_ids, guide_texts))
                try:
                    scroll_res = json.loads(_raw_scroll) if isinstance(_raw_scroll, str) else (_raw_scroll or {})
                except Exception:
                    scroll_res = {"ok": False, "error": str(_raw_scroll)[:200]}
                print(f"[{cid}] 聊天定位：{str(scroll_res)[:160]}", file=sys.stderr, flush=True)
                # 2026-12-06 诊断：写独立文件（last_round.json 只存白名单字段，report 自定义字段会被丢）
                try:
                    import os as _os
                    _appdata = _os.environ.get("APPDATA") or _os.path.expanduser("~")
                    _diag_path = _os.path.join(_appdata, "own-workbench", "data", "scroll_diag.json")
                    _diag = {}
                    if _os.path.exists(_diag_path):
                        try:
                            _diag = json.load(open(_diag_path, encoding="utf-8"))
                        except Exception:
                            _diag = {}
                    _diag[str(star.get("name") or cid)] = {
                        "time": datetime.now().isoformat(),
                        "lastTime": scroll_res.get("lastTime") if isinstance(scroll_res, dict) else "",
                        "text": str(scroll_res.get("text") or "")[:120] if isinstance(scroll_res, dict) else "",
                        "domNodes": scroll_res.get("domNodes") if isinstance(scroll_res, dict) else None,
                        "guideTexts": [str(t)[:40] for t in guide_texts],
                        "guidanceIds": [str(x)[:12] for x in guidance_ids],
                        "msgCount": len(messages),
                        "guideInMessages": sum(1 for m in messages if is_renew_guidance(m)),
                        "pay": paid_at,
                    }
                    with open(_diag_path, "w", encoding="utf-8") as _f:
                        json.dump(_diag, _f, ensure_ascii=False, indent=2)
                except Exception:
                    pass
                if not (isinstance(scroll_res, dict) and scroll_res.get("ok")):
                    # DOM 未渲染 / 付款前无消息：重试一次（等渲染）
                    await asyncio.sleep(1.5)
                    if is_custom_collection:
                        _raw_scroll = await client.evaluate(js_scroll_to_custom_payment(
                            facts.get("order_amount"), str(facts.get("order_no") or ""),
                            paid_at, msg_times, msg_from, openid))
                    else:
                        _raw_scroll = await client.evaluate(js_scroll_to_payment(paid_at, msg_times,
                                                                 msg_from, login_id, openid, guidance_ids, guide_texts))
                    try:
                        scroll_res = json.loads(_raw_scroll) if isinstance(_raw_scroll, str) else (_raw_scroll or {})
                    except Exception:
                        scroll_res = {"ok": False, "error": str(_raw_scroll)[:200]}
                    print(f"[{cid}] 聊天定位重试：{str(scroll_res)[:160]}", file=sys.stderr, flush=True)
                if not (isinstance(scroll_res, dict) and scroll_res.get("ok")):
                    report["skipped"].append({"candidate": cid,
                                              "reason": f"聊天定位失败：{scroll_res.get('error') if isinstance(scroll_res, dict) else 'DOM未渲染'}，不截图避免证据无效"})
                    continue
                # 2026-12-06 证据闸门：截图最后一句必须是引导话术，不能是「麻烦了哈」等答疑。
                # 之前 preview 只检查有没有截图，不检查内容，导致截图错位仍提交。
                _shot_text = str(scroll_res.get("text") or "").replace(" ", "")
                _guide_hit = any(
                    gt.replace(" ", "")[:20] in _shot_text for gt in guide_texts
                )
                if guide_texts and not _guide_hit:
                    report["skipped"].append({
                        "candidate": cid,
                        "reason": f"截图最后一句非引导话术（{_shot_text[-40:]}），不提交避免证据无效"})
                    continue
                # 最小化客服小助手浮窗，露出最右侧「资料」面板（与用户示例图一致）
                mini = await client.evaluate(JS_MINIMIZE_FLOAT)
                print(f"[{cid}] 浮窗：{mini}", file=sys.stderr, flush=True)
                # 上移客户资料 iframe，让充值订单详情（订单号→总计）完整显示；
                # 自定义收款在售后侧没有对应订单面板，上移反而会把聊天区挤出截图，跳过。
                if is_custom_collection:
                    shifted = "skip(custom_collection)"
                else:
                    shifted = await client.evaluate(JS_SCROLL_ORDER_PANEL)
                print(f"[{cid}] 订单面板：{shifted}", file=sys.stderr, flush=True)
                await _pin_viewport(client, 1920, 996)
                await _close_modals(client, "截图前")
                await asyncio.sleep(0.8)
                still = await _visible_modals(client)
                if still:
                    # 再试一次（有些弹窗有动画），仍关不掉就放弃本轮，别交遮挡证据
                    await asyncio.sleep(1.2)
                    await _close_modals(client, "截图前重试")
                    still = await _visible_modals(client)
                if still:
                    report["skipped"].append({"candidate": cid,
                                              "reason": f"弹窗未关闭（{still[:2]}），截图会被遮挡，本轮不提交"})
                    continue
                # 2026-12-06：截图前最终复核。定位 JS 之后的一堆操作（最小化浮窗/iframe 调整/
                # 关弹窗/等待）可能让聊天区滚走。这里确认引导节点仍在可视区，否则重新定位再截。
                if guide_texts and not is_custom_collection:
                    _verify_js = JS_VERIFY_GUIDE_VISIBLE.replace(
                        "/*GUIDETEXTS*/", json.dumps(guide_texts, ensure_ascii=False))
                    _vis = await client.evaluate(_verify_js)
                    try:
                        _vis = json.loads(_vis) if isinstance(_vis, str) else (_vis or {})
                    except Exception:
                        _vis = {}
                    # 验证结果立即写诊断文件（截图前最后一刻的画面状态）
                    try:
                        import os as _os2
                        _vp = _os.path.join(_os.environ.get("APPDATA") or _os.path.expanduser("~"),
                                            "own-workbench", "data", "verify_diag.json")
                        _vd = {}
                        if _os.path.exists(_vp):
                            try:
                                _vd = json.load(open(_vp, encoding="utf-8"))
                            except Exception:
                                _vd = {}
                        _vd[str(star.get("name") or cid)] = {
                            "time": datetime.now().isoformat(),
                            "verify": dict(_vis),
                        }
                        with open(_vp, "w", encoding="utf-8") as _f2:
                            json.dump(_vd, _f2, ensure_ascii=False, indent=2)
                    except Exception:
                        pass
                    if _vis.get("error") == "guide-not-in-dom":
                        # store 里引导消息都没了（会话被重置/虚拟滚动回收）：
                        # 重新翻页注入历史，再重新定位、再复核一次。
                        _hist2 = JS_HISTORY_MSG_PAGED.replace(
                            "/*OPENID*/", json.dumps(openid)
                        ).replace("/*APPID*/", json.dumps(str(star.get("wechatapp_id") or "")))
                        await client.evaluate(_hist2)
                        await asyncio.sleep(1.0)
                        await client.evaluate(js_scroll_to_payment(
                            paid_at, msg_times, msg_from, login_id, openid, guidance_ids, guide_texts))
                        await asyncio.sleep(0.3)
                        _vis2 = await client.evaluate(_verify_js)
                        try:
                            _vis2 = json.loads(_vis2) if isinstance(_vis2, str) else (_vis2 or {})
                        except Exception:
                            _vis2 = {}
                        print(f"[{cid}] 截图前引导不在DOM→重注入+重定位，复核={str(_vis2)[:100]}", file=sys.stderr, flush=True)
                        _vis = _vis2
                    elif not _vis.get("visible") and not _vis.get("rescrolled"):
                        await client.evaluate(js_scroll_to_payment(
                            paid_at, msg_times, msg_from, login_id, openid, guidance_ids, guide_texts))
                        await asyncio.sleep(0.3)
                        print(f"[{cid}] 截图前引导不在可视区，已重新定位", file=sys.stderr, flush=True)
                    elif _vis.get("rescrolled"):
                        await asyncio.sleep(0.3)
                        print(f"[{cid}] 截图前引导被滚走，已拉回可视区", file=sys.stderr, flush=True)
                    # 最终检查：引导必须已在可视区或已锁定，否则不截图（避免错误证据）
                    if _vis.get("error") == "guide-not-in-dom":
                        report["skipped"].append({
                            "candidate": cid,
                            "reason": "截图前引导消息不在DOM（重注入后仍缺失），不截图避免错误证据"})
                        continue
                raw_shot = await client.screenshot()
                # 释放截图前的滚动锁（客服前端定时器会恢复自动滚底）
                try:
                    await client.evaluate("(()=>{if(window.__wbLockTimer){clearInterval(window.__wbLockTimer);window.__wbLockTimer=null;window.__wbLockTop=null;}return 1})()")
                except Exception:
                    pass
                if not raw_shot:
                    # 重试：重新启用 Page domain 后再截
                    await client._call("Page.enable", timeout=8, retries=1)
                    await asyncio.sleep(1)
                    raw_shot = await client.screenshot()
                if not raw_shot:
                    report["skipped"].append({"candidate": cid, "reason": "CDP 截图失败"})
                    continue
                # 只保留一张截图：清掉该候选旧截图，新图作为唯一提交证据
                old_shots = list(((db.get_claim_candidate(TENANT, cid) or {}).get("evidence") or {}).get("screenshots") or [])
                if old_shots:
                    ev_old = dict((db.get_claim_candidate(TENANT, cid) or {}).get("evidence") or {})
                    ev_old["screenshots"] = []
                    db.update_claim_candidate_evidence(TENANT, cid, ev_old)
                shot_ok, shot_why = screenshots.looks_like_page_capture(raw_shot)
                if not shot_ok:
                    report["skipped"].append({"candidate": cid, "reason": shot_why})
                    continue
                if is_custom_collection:
                    shot_label = "聊天记录（客户支付信息）"
                else:
                    shot_label = args.label if args.label != "聊天记录" else "聊天记录+支付账单（综合）"
                added = screenshots.save_upload(TENANT, cid, ACTOR, f"star-{device}.png",
                                                raw_shot, shot_label)
                if not added.get("ok"):
                    report["errors"].append({"candidate": cid, "error": added.get("error")})
                    continue
                report["screenshotted"] += 1
                # 提交前实时重读「仅预演」：界面勾选后，当前轮剩余客户也立即只截图不提交
                try:
                    from app import settings as _settings

                    now_dry = bool(_settings.load().get("auto_dry_run"))
                except Exception:
                    now_dry = False
                if args.dry_run or now_dry:
                    # 打预演标记：界面「预览」按钮据此列出未提交的截图与订单
                    try:
                        cand = db.get_claim_candidate(TENANT, cid) or {}
                        ev_prev = dict(cand.get("evidence") or {})
                        ev_prev["preview_at"] = datetime.now().isoformat(timespec="seconds")
                        ev_prev["preview_by"] = ACTOR
                        db.update_claim_candidate_evidence(TENANT, cid, ev_prev)
                        report["previewed"] = int(report.get("previewed") or 0) + 1
                    except Exception:
                        pass
                    report["skipped"].append({"candidate": cid, "reason": "dry-run 未提交"})
                    continue
                ev = dict((db.get_claim_candidate(TENANT, cid) or {}).get("evidence") or {})
                if not (ev.get("attribution") or {}).get("valid"):
                    # 2026-12-11：归属无效直接排除，避免留在eligible里反复补截图/跳过
                    try:
                        db.review_claim_candidate(TENANT, cid, "excluded", ACTOR,
                                                  "invalid_attribution:归属判定无效")
                        report["invalid_excluded"] = int(report.get("invalid_excluded") or 0) + 1
                    except Exception:
                        pass
                    report["skipped"].append({"candidate": cid, "reason": "归属判定无效，不提交"})
                    continue
                preview = registration.build_registration_preview(TENANT, cid, ACTOR)
                if not preview.get("ok"):
                    report["errors"].append({"candidate": cid, "error": preview.get("error")})
                    continue
                blockers = preview.get("blockers") or []
                if blockers:
                    reason = "；".join(blockers)
                    report["skipped"].append({"candidate": cid, "reason": reason})
                    # 业绩已被（本机或其他账号）登记：本账号不该重复提交，星标也已无意义。
                    # 直接入队取消星标，否则每轮都会扫到这个客户、判定 blocker、再跳过，
                    # 进度看起来「卡住」。幂等键 registered-<cid>，同一客户只入队一次。
                    if any("已存在有效业绩申请" in str(b) for b in blockers) \
                            and not getattr(args, "dry_run", False):
                        star = ev.get("star") or {}
                        openid = str(star.get("openid") or "")
                        if openid:
                            try:
                                db.add_star_pending(TENANT, {
                                    "candidate_id": f"registered-{cid}",
                                    "order_no": str((ev.get("aftersales_order") or {}).get("orderNo") or ""),
                                    "device_no": str(star.get("name") or ""),
                                    "openid": openid,
                                    "app_id": str(star.get("wechatapp_id") or ""),
                                    "star_color": str(star.get("color") or ""),
                                    "actor": ACTOR,
                                })
                                report["registered_unstar"] = int(report.get("registered_unstar") or 0) + 1
                            except Exception:
                                pass
                    continue
                result = registration.submit_registration(TENANT, cid, ACTOR, True, False)
                if result.get("ok"):
                    report["submitted"] += 1
                    star["_submitted"] = True  # 冷却机制：本客户提交成功，清除无单计数
                else:
                    report["errors"].append({"candidate": cid, "error": result.get("error")})
        except Exception as exc:
            # 单个客户异常不中断整轮，也不额外开页卡
            report["errors"].append({"star": star.get("name"), "error": f"{type(exc).__name__}: {exc}"})
    # 单客户 25 秒超时 + 整轮 8 分钟预算：卡住的跳过，超预算就收工，游标只推进到已处理位置
    try:
        star_timeout = float(getattr(args, "star_timeout", 45) or 45)
    except (TypeError, ValueError):
        star_timeout = 45.0
    try:
        budget = float(getattr(args, "round_budget", 480) or 480)
    except (TypeError, ValueError):
        budget = 480.0
    started_at = time.time()
    processed = 0
    dispatcher = getattr(args, "dispatcher", None)
    worker_id = int(getattr(args, "worker_id", 0) or 0)
    if dispatcher is not None:
        # 过滤冷却中的客户（活跃但连续无单），有新消息的会自动放行
        cd = _load_cooldown()
        cooled = [s for s in served_all if _cooldown_active(s, cd)]
        if cooled:
            served_all = [s for s in served_all if not _cooldown_active(s, cd)]
            report["cooldown_skipped"] = [str(s.get("name") or "")[:16] for s in cooled]
            print(f"[冷却] 跳过 {len(cooled)} 个连续无单客户：{[s.get('name') for s in cooled][:6]}",
                  file=sys.stderr, flush=True)
            if not served_all:
                # 窗口内全被冷却：推进游标跳过这批，否则每轮空转0客户、永远卡住
                report["all_cooled"] = True
                report["served_to"] = skip + len(cooled)
                report["shard_done"] = True
                print(f"[冷却] 窗口内全部冷却，游标推进 {skip}→{skip+len(cooled)}，下轮扫下一批",
                      file=sys.stderr, flush=True)
        await dispatcher.fill(served_all, worker_id)
        report["dynamic"] = True

    async def _take_star():
        """动态模式从共享队列领任务；静态模式按固定 served 顺序。"""
        if dispatcher is not None:
            return await dispatcher.take(worker_id)
        # 静态：用索引游标遍历 served
        idx = getattr(_take_star, "_idx", 0)
        if idx >= len(served):
            return None
        _take_star._idx = idx + 1
        return served[idx]

    while True:
        star = await _take_star()
        if star is None:
            break
        if time.time() - started_at > budget:
            report["budget_exhausted"] = True
            print(f"整轮预算 {int(budget)}s 用尽，本轮已处理 {processed} 个，剩余留到下一轮",
                  file=sys.stderr, flush=True)
            if dispatcher is not None:
                await dispatcher.ack(star)  # 没处理也要确认，避免claimed残留
            break
        name0 = str(star.get("name") or "")
        try:
            await asyncio.wait_for(_one(star), timeout=star_timeout)
        except asyncio.TimeoutError:
            star["_timeout"] = True  # 冷却只对超时客户生效
            report["skipped"].append({"star": name0,
                                      "reason": f"客户处理超时 {int(star_timeout)}s，跳过（下一圈再试）"})
            print(f"[{name0}] 单客户超时 {int(star_timeout)}s，跳过（下一圈再试）",
                  file=sys.stderr, flush=True)
            try:
                await _reload_star_tab(client)
            except Exception:
                pass
        except Exception as exc:  # noqa: BLE001
            report["errors"].append({"star": name0, "error": f"{type(exc).__name__}: {exc}"})
        processed += 1
        report["served_to"] = skip + processed
        # 冷却计数：提交成功→清除；无提交→累加，达阈值则冷却COOLDOWN_HOURS小时
        try:
            with _COOLDOWN_LOCK:
                _cd = _load_cooldown()
                _key = str(star.get("openid") or star.get("name") or "")
                _last_chat = float(star.get("lastChatTime") or 0)
                # 2026-12-11：只有「超时」客户才冷却。无单/锚点不匹配的活跃客户
                # 可能马上下单，不能冻结（否则当月活跃客户被全冷导致空转）。
                if star.get("_submitted") or not star.get("_timeout"):
                    _cd.pop(_key, None)
                elif _key:
                    _rec = _cd.get(_key) or {}
                    if _last_chat and _last_chat > float(_rec.get("seen_chat", 0)):
                        _rec = {"count": 0, "seen_chat": _last_chat}
                    _rec["count"] = int(_rec.get("count") or 0) + 1
                    _rec["seen_chat"] = max(_last_chat, float(_rec.get("seen_chat", 0)))
                    if _rec["count"] >= COOLDOWN_ROUNDS:
                        _rec["until"] = time.time() + COOLDOWN_HOURS * 3600
                        report.setdefault("cooldown_new", []).append(str(star.get("name") or "")[:16])
                    _cd[_key] = _rec
                _save_cooldown(_cd)
        except Exception:
            pass
        if dispatcher is not None:
            await dispatcher.ack(star)
            report.setdefault("shard_keys", []).append(dispatcher.key_of(star))
    report["served_to"] = skip + processed
    if dispatcher is not None:
        report["shard_count"] = processed
        snap = dispatcher.snapshot()
        print(f"[监控器] worker{worker_id} 完成 {processed} 个；全池 done={snap['done_count']}/{snap['total']} pending={snap['pending']}",
              file=sys.stderr, flush=True)
    # 本分片是否全部处理完（预算耗尽或中途异常时为 False，游标就不能推进到窗口末尾）
    report["shard_done"] = (processed >= len(served)) if dispatcher is None else (dispatcher.snapshot()["done_count"] >= dispatcher.total)
    report["target_id"] = target_id
    # 单页模式下这就是内嵌窗口唯一的页面，关掉等于关窗口，绝不能关
    if not getattr(args, "keep_tab", False) and not single_page:
        await cdp.close_target(args.port, target_id)
    db.add_audit(TENANT, ACTOR, "claim.evidence.auto", "starred", "ok",
                 {k: report.get(k) for k in ("starred", "matched", "screenshotted", "submitted")})
    return report


async def run(args) -> dict:
    bg_target = ""
    shared_client = None
    shared_bg = ""
    if args.attach:
        # 在「客服小助手」同一浏览器会话里新建【后台页卡】，复用已登录会话，
        # 不新开浏览器、不二次登录、不切换可见页卡，主界面照常回复客户。
        # 2026-12-11：补图/导入模式要走 history 视图（已接待列表，客户定位可靠）。
        # receive 视图的「消息」列表搜索组件连续处理会劣化，导致"找不到客户"。
        _hist_url = cdp.find_page_url(args.port, "chat/history")
        _is_import = bool(str(getattr(args, "candidate_ids", "") or "").strip())
        if _is_import and _hist_url:
            chat_url = _hist_url
        else:
            chat_url = cdp.find_page_url(args.port, "chat/receive") or LOGIN_URL
        print(f"复用登录会话来源：{chat_url[:90]}", file=sys.stderr)
        _diag_log(f"run.chat_url={chat_url[:100]}")
        # 外部浏览器模式：窗口内建不了新页卡时允许借用已打开的聊天页（收尾不会关掉它）
        ws_url, bg_target = await cdp.create_background_tab(args.port, chat_url,
                                                            timeout=40, allow_existing=True)
        client = cdp.CDP(ws_url)
        # 整轮导入只用一个页卡（用户要求：别反复开关窗口）
        shared_client, shared_bg = client, bg_target
        # 外部浏览器模式下拿到的可能是后台标签，先激活，否则截图拿不到帧
        await client.bring_to_front()
        print(f"已接管原软件登录会话（后台页卡 {bg_target[:12]}…），主界面不受影响", file=sys.stderr)
        for _ in range(20):
            if await client.evaluate("!!document.querySelector('#app')") is True:
                break
            await asyncio.sleep(1)
    else:
        if not args.no_launch:
            build_browser(args.port, args.profile)
        ws_url = cdp.get_page_ws(args.port, timeout=45)
        client = cdp.CDP(ws_url)
        await client.goto(LOGIN_URL)

    waits = args.wait_login if args.wait_login > 0 else 20
    ready = False
    for i in range(waits):
        ready = await client.evaluate("!!document.querySelector('#app')")
        if ready is True:
            break
        if args.wait_login > 0 and i % 10 == 0:
            print(f"等待登录…（{i}/{waits}s）请在弹出的客服窗口登录 im.xiaokefu.com.cn", file=sys.stderr)
        await asyncio.sleep(1)
    if not ready:
        print("[提示] 页面未就绪，当前 URL=", await client.evaluate("location.href"), file=sys.stderr)

    rows = db.list_claim_candidates(TENANT, "eligible", args.limit, include_duplicates=False)
    raw_ids = str(getattr(args, "candidate_ids", "") or "")
    # 自动巡检必须按「当前设置的时间范围」复核候选：否则换成当月后，
    # 上个月遗留的 eligible 候选还会被逐个提交。导入模式（candidate_ids）不受限，
    # 因为导入本来就要查不限月份的历史续费单。
    if not raw_ids:
        win_start, win_end, win_label = customer_window(args)
        if win_start is not None or win_end is not None:
            kept_rows: list[dict] = []
            dropped = 0
            for cand_row in rows:
                cand_facts = cand_row.get("facts") or {}
                cand_ts = attribution.parse_time(cand_facts.get("order_time") or cand_facts.get("paid_at"))
                if cand_ts is None:
                    kept_rows.append(cand_row)
                    continue
                stamp = cand_ts.timestamp()
                if ((win_start is not None and stamp < win_start)
                        or (win_end is not None and stamp > win_end)):
                    dropped += 1
                    continue
                kept_rows.append(cand_row)
            if dropped:
                print(f"按时间范围 {win_label} 过滤掉 {dropped} 个范围外候选", file=sys.stderr, flush=True)
            rows = kept_rows
    # 导入模式：只处理本次导入建的候选，不碰全量池里的其他客户
    if raw_ids:
        wanted = {x.strip() for x in raw_ids.replace("，", ",").split(",") if x.strip()}
        rows = [r for r in rows if str(r.get("id")) in wanted]
        rows.sort(key=lambda r: list(wanted).index(str(r.get("id"))))
    print(f"候选数={len(rows)}", file=sys.stderr, flush=True)
    zl = ZhimaLocalConnector(load_connector_config().get("zhima_local"))
    zl_ok = zl.authenticate().get("ok")
    print(f"zhima_local={zl_ok}", file=sys.stderr, flush=True)
    report = {"time": datetime.now().isoformat(timespec="seconds"), "dry_run": args.dry_run,
              "candidates": len(rows), "screenshotted": 0, "submitted": 0,
              "submitted_ids": [], "skipped": [], "errors": []}

    # 2026-12-10：CDP worker 搜索组件会随连续处理劣化（假无命中/CDP 500）。
    # 每 REFRESH_EVERY 条强制 Page.reload 重载 SPA，彻底重置组件状态。
    REFRESH_EVERY = 8
    processed_since_reload = 0
    for row in rows:
        cid = str(row.get("id"))
        progress = getattr(args, "progress_cb", None)
        if callable(progress):
            try:
                progress({"event": "candidate_start", "candidate": cid})
            except Exception:
                pass
        processed_since_reload += 1
        print(f"[{cid}] 开始", file=sys.stderr, flush=True)
        # 每个候选都用全新后台页卡：连续搜索会让同一个页卡的截图挂起，
        # 新建页卡仍复用同会话（不二次登录、不切换可见页卡）。
        if args.attach:
            # 整轮只维护一个页卡：候选之间导航回聊天列表复用，不再反复关/建
            # （外部 Edge 模式下每次新建都可能拿不到页卡，是之前反复报错的根源）
            if shared_client is not None:
                client = shared_client
                bg_target = shared_bg
                try:
                    if processed_since_reload >= REFRESH_EVERY:
                        # 强制重载 SPA，重置搜索组件（goto 不清 SPA 内部状态）
                        await client._call("Page.reload", {"ignoreCache": False})
                        processed_since_reload = 0
                        print(f"[{cid}] 刷新worker页卡（重置搜索组件）", file=sys.stderr, flush=True)
                    else:
                        await client.goto(chat_url)
                    await asyncio.sleep(1.2)
                except Exception:
                    # 页卡被用户关掉/崩了：重建一次
                    ws_url, shared_bg = await cdp.create_background_tab(
                        args.port, chat_url, timeout=40, allow_existing=True)
                    client = cdp.CDP(ws_url)
                    shared_client = client
                    bg_target = shared_bg
                    await client.bring_to_front()
            else:
                ws_url, shared_bg = await cdp.create_background_tab(
                    args.port, chat_url, timeout=40, allow_existing=True)
                client = cdp.CDP(ws_url)
                shared_client = client
                bg_target = shared_bg
                await client.bring_to_front()
            for _ in range(20):
                if await client.evaluate("!!document.querySelector('#app')") is True:
                    break
                await asyncio.sleep(1)
            # 自定义收款单要切到聊天视图定位客户支付消息：后台页卡的实时 socket
            # 会不断把当前会话切走，导致聊天区不渲染、截图停在搜索结果。
            # 与 run_starred 一致，加载前禁用 WebSocket 并重载，稳定停留目标会话。
            # 2026-12-10：仅自定义收款禁用 WS（全量禁用会导致页面未就绪，0截图）。
            # 普通订单的空白截图风险由 screenshots.looks_like_page_capture 空页面检测兜底。
            _is_custom = str((row.get("facts") or {}).get("source_label") or "") == "自定义收款"
            if _is_custom:
                try:
                    await client._call("Page.addScriptToEvaluateOnNewDocument", {"source": DISABLE_WS_JS})
                    await client._call("Page.reload", {"ignoreCache": False})
                    await asyncio.sleep(3)
                    await client.maximize()
                    await _wait_chat_ready(client, timeout=20)
                    print(f"[{cid}] 后台页卡已禁用实时推送（自定义收款）", file=sys.stderr, flush=True)
                except Exception as exc:  # noqa: BLE001
                    print(f"[{cid}] 禁用实时推送失败：{type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
        evidence = dict((db.get_claim_candidate(TENANT, cid) or {}).get("evidence") or {})
        facts = row.get("facts") or {}
        shot_ok, shot_why = True, ""
        device = str(facts.get("order_vcode") or row.get("device_no") or facts.get("order_iccid") or "").strip()
        zid = evidence.get("zhima_identity") or {}
        if not zid.get("openid") and zl_ok:
            for k in ("order_vcode", "card_vcode", "order_phone", "card_phone", "order_iccid"):
                lookup = str(facts.get(k) or "").strip()
                if not lookup:
                    continue
                ident = zl.lookup_order_identity(lookup, "")
                if ident.get("ok") and ident.get("openid"):
                    evidence["zhima_identity"] = {"openid": ident["openid"],
                                                   "app_id": ident.get("app_id") or "", "source": "zhima_local"}
                    db.update_claim_candidate_evidence(TENANT, cid, evidence)
                    zid = evidence["zhima_identity"]
                    break
        # 搜索键：(关键词, 类型) 1=按内容 2=按昵称 3=按openid
        # 客服系统改版后，很多客户的会话昵称就是设备号/手机号，只按「内容」搜会「无命中」，
        # 所以每个号码都补一条「昵称」搜索兜底。
        keys: list[tuple[str, str]] = []
        for k in ("order_vcode", "card_vcode"):
            v = str(facts.get(k) or "").strip()
            for stype in ("2", "1"):
                if v and (v, stype) not in keys:
                    keys.append((v, stype))
        if zid.get("openid"):
            keys.append((str(zid["openid"]), "3"))
        for k in ("order_phone", "card_phone", "order_iccid"):
            v = str(facts.get(k) or "").strip()
            for stype in ("2", "1"):
                if v and (v, stype) not in keys:
                    keys.append((v, stype))
        if not keys:
            report["skipped"].append({"candidate": cid, "reason": "无搜索键（设备号/openid）"})
            continue

        if args.reuse and (row.get("evidence") or {}).get("screenshots"):
            chat = {"ok": True, "messages": [], "staff_id": ""}
        else:
            res: dict = {"ok": False, "error": "未尝试"}
            for keyword, stype in keys[:6]:
                print(f"[{cid}] 搜索 {stype}:{keyword[:30]}", file=sys.stderr, flush=True)
                raw = await client.evaluate(js_search_open(keyword, stype,
                                            shots_only=bool(getattr(args, "shots_only", False))))
                print(f"[{cid}] 搜索返回 {str(raw)[:80]}", file=sys.stderr, flush=True)
                if isinstance(raw, str):
                    try:
                        res = json.loads(raw)
                    except Exception:
                        res = {"ok": False, "error": str(raw)[:300]}
                else:
                    res = raw if isinstance(raw, dict) else {"ok": False, "error": str(raw)[:200]}
                if res.get("ok"):
                    break
            if not res.get("ok"):
                report["skipped"].append({"candidate": cid, "device": device,
                                          "reason": res.get("error") or "搜索/打开会话失败"})
                continue
            chat = res
            if str((row.get("facts") or {}).get("source_label") or "") == "自定义收款":
                print(f"[{cid}] 搜索消息全文：{json.dumps(chat.get('messages') or [], ensure_ascii=False)[:3000]}",
                      file=sys.stderr, flush=True)
            # 归属判定：只算人工客服消息，排除客户提问与自动回复
            # 2026-12-09 修正：补图不做归属重判——补图用的搜索消息不完整
            # （shots_only 只读1会话 + 引导常在更早分页），重判会把合格单误判无效。
            # 归属判定在导入阶段用完整消息（翻页）+ 新规则完成；补图只截图。
            if getattr(args, "shots_only", False):
                pass  # 补图只截图，归属用导入时的判定
            else:
              try:
                messages = _staff_messages(chat.get("messages") or [])
                payment = facts.get("order_time") or facts.get("paid_at")
                is_custom_src = str(facts.get("source_label") or "") == "自定义收款"
                # 2026-12-06 用户规则：普通订单导入当月多笔时，只有「我的引导」那笔才算业绩。
                # 传 staff_id 让 attribution 只认当前登录账号发的消息（FromUserName==staff_id）。
                # 拿不到 staff_id 时 fail-closed：普通订单不提交（避免把同事的单算给自己）。
                # 2026-12-06 加固：统一多层兜底解析登录账号（getters/state/chat/搜索返回）
                staff_id, staff_source = await resolve_staff_id(client, chat.get("staff_id") or "")
                # 2026-12-13 用户规则：捡单去重 + 非本人客服跳过
                # 1) 台账：同一设备「最后一条客服消息时间」没变→客户没新来信→跳过（其他客服接单不改此时戳）
                # 2) 最后一条客服消息不是当前账号→跳过，除非售后查到该客户有未登记订单
                if not getattr(args, "skip_scan_history", False):
                    _raw_msgs = chat.get("messages") or []
                    _staff_msgs_all = [m for m in _raw_msgs
                                       if str(m.get("is_customer") or "") == "0" or m.get("mine")]
                    _last_staff = _staff_msgs_all[-1] if _staff_msgs_all else None
                    _last_from = str((_last_staff or {}).get("FromUserName") or "")
                    _last_ts = str((_last_staff or {}).get("create_time_msec")
                                   or (_last_staff or {}).get("create_time") or "")
                    # 搜索阶段可能只读到客户消息（无客服消息）→时间戳用最后任意消息兜底，保证去重有效
                    if not _last_ts and _raw_msgs:
                        _last_any = _raw_msgs[-1]
                        _last_ts = str(_last_any.get("create_time_msec") or _last_any.get("create_time") or "")
                    # 仍拿不到时间戳→从当前打开的会话页面DOM读（最准确）
                    if not _last_ts:
                        try:
                            _dom_js = """(()=>{const app=document.querySelector('#app');const st=app&&app.__vue__?.$store?.state;
                              const msgs=(st&&st.chat&&st.chat.messages)||[];
                              const staff=msgs.filter(m=>String(m.is_customer||'')==='0'||m.mine);
                              const last=staff[staff.length-1]||msgs[msgs.length-1];
                              return JSON.stringify({from:String((last||{}).FromUserName||''),
                                ts:String((last||{}).create_time_msec||(last||{}).create_time||'')});})()"""
                            _dom = json.loads(str(await client.evaluate(_dom_js)) or '{}')
                            _last_from = _dom.get("from") or _last_from
                            _last_ts = _dom.get("ts") or _last_ts
                        except Exception:
                            pass
                    try:
                        import app.db as _scan_db
                        _hist = _scan_db.get_scan_history(TENANT, device)
                        _same_ts = bool(_last_ts and _hist and str(_hist.get("last_staff_msg_ts") or "") == _last_ts)
                        if _same_ts:
                            report["skipped"].append({"candidate": cid, "device": device,
                                                      "reason": f"已检索过且客户无新来信（最后客服消息时间 {_last_ts}）"})
                            _mark_blocked(cid, "no_new_message", f"已检索过且客户无新来信（{_last_ts}）")
                            continue
                        # 非本人客服最后接待→查售后是否有未登记订单，无则跳过
                        _other_staff = bool(staff_id and _last_from and _last_from != staff_id)
                        if _other_staff:
                            _has_order = False
                            try:
                                # 用模块顶部已导入的 AftersalesConnector/load_connector_config，
                                # 局部import会导致UnboundLocalError(与4159行全局使用冲突)
                                _af = AftersalesConnector(load_connector_config().get("aftersales"))
                                _ao = _af.query_promotion_orders(device, 1, 15)
                                for _o in (_ao.get("items") or _ao.get("orders") or []):
                                    _fl = _o.get("claimFlags") or {}
                                    if not (_fl.get("hasPendingClaim") or _fl.get("hasApprovedClaim")):
                                        _has_order = True
                                        break
                            except Exception:
                                _has_order = True  # 售后查询失败时 fail-open，继续判定
                            if not _has_order:
                                report["skipped"].append({"candidate": cid, "device": device,
                                                          "reason": f"最后客服非本人({_last_from[:12]})且售后无未登记订单，跳过"})
                                _mark_blocked(cid, "other_staff", f"最后客服非本人({_last_from[:12]})且售后无未登记订单")
                                continue
                        # 通过预检→写台账
                        _scan_db.save_scan_history(TENANT, {
                            "device_no": device, "last_staff_msg_ts": _last_ts,
                            "last_staff_id": _last_from, "last_openid": str(chat.get("openid") or ""),
                            "result": "scanned"})
                    except Exception as _scan_exc:
                        print(f"[{cid}] 检索台账检查异常（不阻断）：{type(_scan_exc).__name__}:{str(_scan_exc)[:80]}",
                              file=sys.stderr, flush=True)
                if not is_custom_src and not staff_id:
                    verdict = {"valid": False, "reason": "读不到当前登录账号，无法判定订单归属，不提交",
                               "code": "no_staff_id"}
                else:
                    verdict = attribution.judge_attribution(payment, messages, "" if is_custom_src else staff_id)
                verdict["staff_source"] = staff_source
                # 自定义收款同样放宽：聊天内有客户支付消息即可，付款后的「感谢」不算引导
                if is_custom_src and not verdict.get("valid"):
                    verdict.update(valid=True,
                                   reason=f"自定义收款：聊天内客户支付消息视为有效证据（原判定：{verdict.get('reason')}）",
                                   code="custom_collection_paid")
                verdict["openid"] = str(zid.get("openid") or chat.get("openid") or "")
                verdict["app_id"] = str(zid.get("app_id") or chat.get("wechatapp_id") or "")
                verdict["staff_id"] = staff_id
                verdict["search"] = {"keyword": chat.get("keyword"), "type": chat.get("searchType"),
                                     "hits": chat.get("hits"), "name": chat.get("name"),
                                     "openid": chat.get("openid")}
                evidence = dict((db.get_claim_candidate(TENANT, cid) or {}).get("evidence") or {})
                evidence["attribution"] = verdict
                # 2026-12-14：判定有结果后清旧 block_reason（本次重新判定覆盖历史拦截）
                evidence.pop("block_reason", None)
                db.update_claim_candidate_evidence(TENANT, cid, evidence)
                db.add_audit(TENANT, ACTOR, "claim.attribution.judge", cid,
                             "ok" if verdict.get("valid") else "invalid",
                             {"code": verdict.get("code"), "owner": verdict.get("owner"),
                              "staff_id": staff_id, "deadline": verdict.get("deadline"),
                              "payment": verdict.get("payment_time")})
                if not verdict.get("valid"):
                    report["skipped"].append({"candidate": cid, "device": device,
                                              "reason": f"业绩判定无效：{verdict.get('reason')}"})
                    _mark_blocked(cid, "invalid_attribution", str(verdict.get("reason") or "")[:80])
                    continue  # 无效单跳过截图（导入阶段已过滤，这里一般不到）
              except Exception as exc:
                report["errors"].append({"candidate": cid,
                                         "error": f"归属判定失败：{type(exc).__name__}: {exc}"})
                continue

            # 自定义收款单：客户在聊天里发支付消息卡片。按用户思路——
            # 用售后订单的支付时间戳，在真实聊天消息里按时间定位支付卡片并渲染截图。
            is_custom_collection = str(facts.get("source_label") or "") == "自定义收款"
            # 2026-12-09：导入设备号截图是「聊天+充值订单支付详情同框」的综合证据，
            # label 必须含"综合"才能通过提交校验（payment 判定靠 label）。
            label = "聊天记录+支付账单（综合）" if (args.label or "聊天记录") == "聊天记录" else (args.label or "聊天记录")
            if is_custom_collection:
                # 自定义收款：走「已接待」列表打开原生会话窗口。
                # 会话窗口是唯一同时带「消息时间 + 支付链接」的视图（搜索记录页的卡片不渲染时间）。
                openid = str(chat.get("openid") or zid.get("openid") or "")
                name = str(chat.get("name") or device)
                try:
                    raw_nick = await client.evaluate(js_search_open(device, "2"))
                    nick = json.loads(raw_nick) if isinstance(raw_nick, str) else (raw_nick or {})
                    if nick.get("openid"):
                        openid = str(nick["openid"])
                    if nick.get("name"):
                        name = str(nick["name"])
                except Exception as exc:  # noqa: BLE001
                    print(f"[{cid}] 昵称搜索异常：{type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
                if not openid:
                    report["skipped"].append({"candidate": cid, "device": device,
                                              "reason": "未获取到客户 openid，不截图避免证据无效"})
                    continue
                try:
                    raw_open = await client.evaluate(js_history_open(openid, device))
                    opened = json.loads(raw_open) if isinstance(raw_open, str) else (raw_open or {})
                except Exception as exc:  # noqa: BLE001
                    opened = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
                if not opened.get("ok"):
                    # 客户可能归属其他客服：改走「搜索聊天记录」，能跨客服查到此人记录
                    fallback: dict = {"ok": False, "error": "未执行"}
                    try:
                        # 复用已验证的搜索组件（它负责切页签、选类型、触发检索）
                        for stype in ("2", "1"):
                            await client.evaluate(js_search_open(device, stype))
                            await asyncio.sleep(2.0)
                            raw_fb = await client.evaluate(js_click_search_result(device))
                            cand_fb = json.loads(raw_fb) if isinstance(raw_fb, str) else (raw_fb or {})
                            if cand_fb.get("ok"):
                                fallback = cand_fb
                                break
                            fallback = cand_fb
                    except Exception as exc:  # noqa: BLE001
                        fallback = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
                    if fallback.get("ok"):
                        opened = fallback
                    else:
                        report["skipped"].append({"candidate": cid, "device": device,
                                                  "reason": f"打开会话失败：{str(opened.get('error'))[:80]}；搜索记录也未找到该客户",
                                                  })
                        continue
                # 真实点击列表项（该列表只认鼠标事件）
                px, py = int(opened.get("x") or 0), int(opened.get("y") or 0)
                for kind in ("mousePressed", "mouseReleased"):
                    await client._call("Input.dispatchMouseEvent",
                                       {"type": kind, "x": px, "y": py, "button": "left", "clickCount": 1})
                await asyncio.sleep(3)
                for _ in range(12):
                    n_items = await client.evaluate("document.querySelectorAll('.item').length")
                    if isinstance(n_items, int) and n_items > 0:
                        break
                    await asyncio.sleep(0.8)
                # 先关弹窗再定位：关弹窗会触发重新布局，放在滚动之后会把时间行顶出去
                await _close_modals(client, "截图前")
                try:
                    # 下移量不再写死：JS 侧按「时间行是否被顶部裁掉」实测补位
                    raw_scroll = await client.evaluate(js_scroll_pay(str(facts.get("order_no") or ""), 0))
                    scrolled = json.loads(raw_scroll) if isinstance(raw_scroll, str) else (raw_scroll or {})
                    # 会话页会自动贴底把滚动拉回，隔一拍再校正一次
                    await asyncio.sleep(0.7)
                    raw_scroll2 = await client.evaluate(js_scroll_pay(str(facts.get("order_no") or ""), 0))
                    scrolled2 = json.loads(raw_scroll2) if isinstance(raw_scroll2, str) else (raw_scroll2 or {})
                    if scrolled2.get("ok"):
                        scrolled = scrolled2
                except Exception as exc:  # noqa: BLE001
                    scrolled = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
                print(f"[{cid}] 会话支付定位：{str(scrolled)[:220]}", file=sys.stderr, flush=True)
                # 2026-12-06 诊断：记录自定义收款支付定位完整结果
                try:
                    import os as _os3
                    _sp = _os.path.join(_os.environ.get("APPDATA") or _os.path.expanduser("~"),
                                        "own-workbench", "data", "pay_scroll_diag.json")
                    _sd = {}
                    if _os.path.exists(_sp):
                        try:
                            _sd = json.load(open(_sp, encoding="utf-8"))
                        except Exception:
                            _sd = {}
                    _sd[str(device)] = {
                        "time": datetime.now().isoformat(),
                        "order_no": str(facts.get("order_no") or ""),
                        "scrolled": dict(scrolled) if isinstance(scrolled, dict) else str(scrolled),
                    }
                    with open(_sp, "w", encoding="utf-8") as _f3:
                        json.dump(_sd, _f3, ensure_ascii=False, indent=2)
                except Exception:
                    pass
                if not scrolled.get("ok"):
                    report["skipped"].append({"candidate": cid, "device": device,
                                              "reason": f"支付消息定位失败：{str(scrolled.get('error'))[:110]}，不截图避免证据无效"})
                    _mark_blocked(cid, "no_payment_card", f"支付消息定位失败：{str(scrolled.get('error'))[:80]}")
                    continue
                # 硬校验：订单号必须在（防张冠李戴）+ 时间行必须进画面（平台只认带时间的凭证）。
                # header 识别不到时 hasTime=null，不拦（避免不同布局误杀）。
                if not scrolled.get("hasOrder"):
                    report["skipped"].append({"candidate": cid, "device": device,
                                              "reason": "支付消息里找不到该订单号，不截图避免证据无效"})
                    continue
                if scrolled.get("hasTime") is False:
                    report["skipped"].append({"candidate": cid, "device": device,
                                              "reason": f"支付消息上方的时间行未进画面（补位 {scrolled.get('pad')}px，"
                                                        f"时间行 top={scrolled.get('headerTop')} / 可视顶 {scrolled.get('visTop')}），不截图避免证据无效",
                                              })
                    continue
                if scrolled.get("mine") is False:
                    report["skipped"].append({"candidate": cid, "device": device,
                                              "reason": "该收款消息不是当前登录账号发出的，不截图"})
                    continue
                raw = await client.screenshot()
                if not raw:
                    await asyncio.sleep(2)
                    raw = await client.screenshot()
                if raw:
                    # 校验必须在裁剪/裁白之前：原始帧才是客服页面的真实比例
                    shot_ok, shot_why = screenshots.looks_like_page_capture(raw)
                # 还原临时下移，避免影响后续候选的截图
                try:
                    await client.evaluate("(() => { const h = document.querySelector('[data-wb-shift]'); if (!h) return 1; h.style.paddingTop = ''; if (h.dataset.wbTr) { h.style.transform = h.dataset.wbTr; delete h.dataset.wbTr; } delete h.dataset.wbShift; return 1; })()")
                except Exception:
                    pass
                if raw:
                    try:
                        raw = screenshots.trim_blank(raw)
                    except Exception:
                        pass
                label = "聊天记录（客户支付信息）"
            else:
                # 普通订单：点开搜索结果，截「客户列表 + 会话记录」整页（含消息时间），
                # 只截列表没有聊天内容，平台不认。
                # 先走「已接待」列表（chat/receive 视图）：右侧才有「资料」标签和充值订单 iframe；
                # 搜索页只有聊天，没有资料面板。找不到再退回搜索页。
                hit: dict = {"ok": False}
                _target_openid = ""  # try 失败时也要有定义
                try:
                    # 2026-12-10：优先用 evidence.attribution.openid（重判脚本写入的正确 openid），
                    # 而不是 chat.openid（多会话搜索遍历后可能是错误会话）。
                    _attr = evidence.get("attribution") or {}
                    _attr_openid = str(_attr.get("openid") or "")
                    # 2026-12-11：优先用搜索时实际命中的 openid（search.openid）——
                    # attribution.openid 可能是换号前的历史openid，拿它定位会话会失败。
                    _search_openid = str((_attr.get("search") or {}).get("openid") or "")
                    _zhima_openid = str((evidence.get("zhima_identity") or {}).get("openid") or "")
                    _target_openid = _search_openid or _attr_openid or _zhima_openid or str(chat.get("openid") or "")
                    _attr_appid = str((evidence.get("attribution") or {}).get("appid") or "506998")
                    # 搜索串行锁：客服系统多页卡同时搜索会互相干扰；超时25s防死锁
                    _got = _CDP_SEARCH_LOCK.acquire(timeout=25)
                    try:
                        raw_h = await client.evaluate(js_history_open(_target_openid, device, _attr_appid))
                    finally:
                        if _got:
                            _CDP_SEARCH_LOCK.release()
                    hit = json.loads(raw_h) if isinstance(raw_h, str) else (raw_h or {})
                    try:
                        _href = await client.evaluate("location.href")
                    except Exception:
                        _href = "?"
                    print(f"[{cid}] 已接待定位：{str(hit)[:100]}", file=sys.stderr, flush=True)
                    _diag_log(f"[{cid}] device={device} target_oid={_target_openid[:28]} "
                              f"search_oid={_search_openid[:20]} attr_oid={_attr_openid[:20]} "
                              f"url={str(_href)[:60]} hit={str(hit)[:150]}")
                except Exception as exc:  # noqa: BLE001
                    hit = {"ok": False}
                    _diag_log(f"[{cid}] js_history_open异常 {type(exc).__name__}: {str(exc)[:100]}")
                if not hit.get("ok"):
                    try:
                        _got = _CDP_SEARCH_LOCK.acquire(timeout=25)
                        try:
                            raw_hit = await client.evaluate(js_click_search_result(device))
                        finally:
                            if _got:
                                _CDP_SEARCH_LOCK.release()
                        hit = json.loads(raw_hit) if isinstance(raw_hit, str) else (raw_hit or {})
                    except Exception:  # noqa: BLE001
                        hit = {"ok": False}
                    _diag_log(f"[{cid}] fallback设备搜索 device={device} hit={str(hit)[:150]}")
                opened_ok = False
                # 2026-12-10 用户规则：openid 精确定位成功即视为会话正确，
                # 不再要求聊天里出现设备号文本（很多会话客户用昵称咨询，从不发设备号）。
                # 2026-12-11：搜索命中(hit.ok)即视为会话正确——搜索按设备号/昵称精确匹配，
                # 老订单无 openid 时不再强求 openid 校验（626条老单因此全部跳过无法补截图）。
                _openid_located = bool(hit.get("ok"))
                if hit.get("ok"):
                    hx, hy = int(hit.get("x") or 0), int(hit.get("y") or 0)
                    for kind in ("mousePressed", "mouseReleased"):
                        await client._call("Input.dispatchMouseEvent",
                                           {"type": kind, "x": hx, "y": hy, "button": "left", "clickCount": 1})
                    # 等会话真正渲染出来（点一下立刻读 DOM 往往是空的）
                    for _ in range(16):
                        await asyncio.sleep(0.5)
                        try:
                            n_now = await client.evaluate(
                                "document.querySelectorAll('[class*=\"message-id-\"]').length")
                        except Exception:  # noqa: BLE001
                            n_now = 0
                        if isinstance(n_now, int) and n_now > 0:
                            break
                    # 2026-12-11：等路由跳转彻底完成——否则紧接着点资料tab/卡号切换时
                    # 页面正在导航，报 -32000 Inspected target navigated or closed。
                    await asyncio.sleep(1.5)
                    # 防止点到「提到该设备号的其他会话」：必须校验「当前打开的会话」就是这个人
                    # （只看页面是否含设备号会假阳性——搜索框和结果列表里都有）
                    # 2026-12-13：校验目标必须用「定位会话时实际用的openid」——
                    # _target_openid是search.openid优先，校验却用attr.openid会导致大面积误拦截。
                    want_openid = str(_target_openid or (evidence.get("attribution") or {}).get("openid")
                                      or (evidence.get("zhima_identity") or {}).get("openid") or chat.get("openid") or "")
                    try:
                        raw_cur = await client.evaluate(JS_CURRENT_CHAT)
                        cur = json.loads(raw_cur) if isinstance(raw_cur, str) else (raw_cur or {})
                    except Exception:  # noqa: BLE001
                        cur = {}
                    cur_openid = str(cur.get("openid") or "")
                    # openid 可能带 appid 后缀（xxx.629611），比较时只比主 ID
                    _cur_main = cur_openid.split(".")[0]
                    _want_main = want_openid.split(".")[0]
                    # 2026-12-13 防串台修复：只有 openid 精确命中(via=openid)才直接通过。
                    # 设备号命中(via=device)时列表可能有多条相似客户，点错会话会导致截错人证据——
                    # 必须校验「当前会话openid == 目标openid」才算对。
                    _via = str(hit.get("via") or "")
                    if _openid_located and _via == "openid":
                        opened_ok = True  # openid 精确命中，可信
                    elif _want_main and _cur_main:
                        # 设备号命中或无 openid 命中：openid 一致才算对（防串台）
                        opened_ok = _cur_main == _want_main
                    elif _openid_located and _via == "device":
                        # 设备号命中但目标当前会话openid读不到：不直接放行，走下方消息区设备号兜底
                        opened_ok = False
                    # 2026-12-13：openid 明确不一致时禁止设备号兜底——
                    # 别人聊该设备号时消息区也有设备号，兜底会放行错会话（串台根因）。
                    # 只有「目标openid缺失」时才允许设备号兜底。
                    _openid_conflict = bool(_want_main and _cur_main and _cur_main != _want_main)
                    if not opened_ok and not _openid_conflict:
                        # openid 缺失时，退回「聊天消息区」设备号校验。
                        # 只查消息列表容器（排除搜索框/结果列表的假阳性）。
                        try:
                            _dev_keys = [device]
                            for _k in ("order_vcode", "card_vcode", "order_phone"):
                                _v = str(facts.get(_k) or "").strip()
                                if _v and _v not in _dev_keys:
                                    _dev_keys.append(_v)
                            has_dev = await client.evaluate(
                                "(()=>{const m=document.querySelector('.message-list,.chat-list,[class*=message-list],[class*=chat-record]')||document.body;"
                                "const t=(m.innerText||'');return " + json.dumps(_dev_keys) + ".some(k=>k&&t.includes(k))})()")
                            opened_ok = bool(has_dev)
                        except Exception:  # noqa: BLE001
                            opened_ok = False
                    print(f"[{cid}] 当前会话 {_cur_main[:16] or '-'} / 期望 {_want_main[:16] or '-'} | 匹配={opened_ok}",
                          file=sys.stderr, flush=True)
                    _diag_log(f"[{cid}] 校验 cur={_cur_main[:24]} want={_want_main[:24]} "
                              f"openid_located={_openid_located} opened_ok={opened_ok}")
                if not opened_ok:
                    report["skipped"].append({"candidate": cid, "device": device,
                                              "reason": "无法确认会话身份（openid命中失败且无设备号），已跳过"})
                    continue
                # —— 与星标巡检一致的凭证规范 ——
                # 1) 登录身份（只认当前账号发的话术）
                try:
                    raw_login = await client.evaluate(js_login_staff())
                    login = json.loads(raw_login) if isinstance(raw_login, str) else (raw_login or {})
                except Exception:  # noqa: BLE001
                    login = {"ok": False}
                login_id = str(login.get("id") or "")
                # 搜索结果只返回命中的 1-2 条消息，必须点开会话后读完整聊天记录，
                # 否则「付款前后 48h 内的引导话术」永远找不到。
                msgs = []
                # 优先读 DOM（界面上的完整气泡），store 里往往只有搜索结果那 1-2 条
                try:
                    raw_dom0 = await client.evaluate(JS_READ_CHAT_DOM)
                    dom0 = json.loads(raw_dom0) if isinstance(raw_dom0, str) else (raw_dom0 or {})
                    dom_items = [x for x in (dom0.get("items") or []) if x.get("ts")]
                    if len(dom_items) >= 2:
                        msgs = [{"MsgId": "", "content": x.get("text") or "",
                                 "is_customer": "1", "FromUserName": "",
                                 "create_time": x.get("ts") or "",
                                 "sender": x.get("sender") or "",
                                 "mine_hint": bool(x.get("mineByClass"))} for x in dom_items]
                except Exception as exc:  # noqa: BLE001
                    print(f"[{cid}] DOM 读取失败：{type(exc).__name__}", file=sys.stderr, flush=True)
                if not msgs:
                    try:
                        full = await _read_chat(client)
                        if isinstance(full, dict) and full.get("ok"):
                            msgs = full.get("messages") or []
                            if full.get("login_staff_id"):
                                login_id = str(full.get("login_staff_id"))
                    except Exception as exc:  # noqa: BLE001
                        print(f"[{cid}] store 读取失败：{type(exc).__name__}", file=sys.stderr, flush=True)
                if not msgs:
                    # store 里没有（搜索页切过来常见）→ 直接读 DOM 气泡
                    try:
                        raw_dom = await client.evaluate(JS_READ_CHAT_DOM)
                        dom = json.loads(raw_dom) if isinstance(raw_dom, str) else (raw_dom or {})
                        my_names = {"我", str(login.get("name") or "")}
                        for it in (dom.get("items") or []):
                            if not it.get("ts"):
                                continue  # 右侧面板/筛选项没有时间，不是聊天消息
                            sender = str(it.get("sender") or "").strip()
                            is_mine = sender in my_names or bool(it.get("mineByClass"))
                            msgs.append({
                                "MsgId": "",
                                "content": it.get("text") or "",
                                "is_customer": "0" if is_mine else "1",
                                "FromUserName": login_id if is_mine else "",
                                "create_time": it.get("ts") or "",
                            })
                    except Exception:  # noqa: BLE001
                        pass
                if not msgs:
                    msgs = chat.get("messages") or []
                print(f"[{cid}] 聊天消息 {len(msgs)} 条（登录 {login.get('name') or login_id}）",
                      file=sys.stderr, flush=True)
                # 2026-12-13：识别「补差升级/订购套餐」收款链接话术——这类是自定义收款，
                # 不能按普通订单登记。写标记到 evidence，提交闸门据此拦截。
                try:
                    _all_txt = " ".join(str(m.get("content") or m.get("Content") or "") for m in (msgs or []))
                    _has_pay_link = any(k in _all_txt for k in ("url.cn", "收款链接", "付款链接", "支付宝", "微信收款"))
                    _custom_hint = any(k in _all_txt for k in ("补差升级", "补升", "订购套餐"))
                    if _custom_hint and _has_pay_link:
                        _ev_now = dict((db.get_claim_candidate(TENANT, cid) or {}).get("evidence") or {})
                        _ev_now["chat_payment_type"] = "custom_collection"
                        db.update_claim_candidate_evidence(TENANT, cid, _ev_now)
                        print(f"[{cid}] 检测到补差升级/订购套餐收款链接，标记自定义收款", file=sys.stderr, flush=True)
                except Exception:  # noqa: BLE001
                    pass
                paid_at = str(facts.get("order_time") or facts.get("paid_at") or "")

                def _epoch(v: Any, ref_ts: float = 0.0) -> float:
                    """解析时间；界面文案常是「12/01 04:03:21」（无年份），按订单年份补。"""
                    dt = attribution.parse_time(v)
                    if dt:
                        return dt.timestamp()
                    raw = str(v or "").strip()
                    m = re.match(r"^(\d{1,2})[/-](\d{1,2})\s+(\d{1,2}):(\d{2}):(\d{2})$", raw)
                    if not m:
                        return 0.0
                    mo, dy, hh, mi, ss = (int(x) for x in m.groups())
                    year = datetime.now().year
                    if ref_ts:
                        year = datetime.fromtimestamp(ref_ts).year
                    try:
                        cand = datetime(year, mo, dy, hh, mi, ss)
                    except ValueError:
                        return 0.0
                    if ref_ts and cand.timestamp() - ref_ts > 86400:
                        try:
                            cand = cand.replace(year=year - 1)
                        except ValueError:
                            pass
                    return cand.timestamp()

                paid_ts = _epoch(paid_at)
                msg_times, msg_from = {}, {}
                for m in msgs:
                    mid = str(m.get("MsgId") or "")
                    if not mid:
                        continue
                    # 与星标路径一致：界面时间戳只能用毫秒表定位
                    msg_times[mid] = int(m.get("create_time_msec") or 0) or int(_epoch(m.get("create_time")) * 1000)
                    msg_from[mid] = str(m.get("FromUserName") or "")
                # 2) 付款前、本人发的、引导消费话术；且必须在订单时间前 48 小时内
                guidance_ids, guidance_ts, guidance_frags = set(), [], []
                my_msgs: list[str] = []
                my_names = {"我", str(login.get("name") or "")}
                for m in msgs:
                    sender = str(m.get("sender") or "").strip()
                    if sender:
                        # DOM 消息：按发送者名判本人（同事/客户都不算）
                        if sender not in my_names:
                            continue
                    else:
                        if str(m.get("is_customer") or "") == "1":
                            continue
                        if login_id and str(m.get("FromUserName") or "") != login_id:
                            continue
                    mt = _epoch(m.get("create_time_msec") or m.get("create_time"))
                    if not mt:
                        continue
                    if not is_guide_loose(m):
                        continue
                    # 订单时间前后 48 小时都算（实际操作里客服常在客户下单后才引导续费）
                    if paid_ts and abs(paid_ts - mt) > 48 * 3600:
                        continue
                    if m.get("MsgId"):
                        guidance_ids.add(str(m["MsgId"]))
                    txt = str(m.get("content") or "").replace("\n", " ").strip()
                    if txt:
                        my_msgs.append(txt)
                        guidance_frags.append(txt)
                    guidance_ts.append(mt)
                # DOM 消息没有 MsgId，不能只看 guidance_ids；以文本片段为准
                if not guidance_ids and not guidance_frags:
                    report["skipped"].append({"candidate": cid, "device": device,
                                              "reason": f"订单前后48h无本人引导（消息{len(msgs)}条，本人{len(my_msgs)}条，符合引导{len(guidance_frags)}条，最近：{(my_msgs[-1][:18] if my_msgs else '无')}）"})
                    _mark_blocked(cid, "no_self_guidance", f"订单前后48h无本人引导（本人{len(my_msgs)}条）")
                    continue
                print(f"[{cid}] 普通订单引导话术 {len(guidance_frags)} 条（登录 {login.get('name') or login_id}）",
                      file=sys.stderr, flush=True)
                # 3) 滚到付款前最后一条本人引导（付款后消息不进画面）
                try:
                    raw_scroll_n = await client.evaluate(js_scroll_to_guidance(
                        guidance_ids, guidance_frags, msg_times, msg_from,
                        str(login.get("id") or login.get("staff_id") or login_id or ""),
                        str(chat.get("openid") or ""), str(facts.get("order_time") or "")))
                    scroll_n = json.loads(raw_scroll_n) if isinstance(raw_scroll_n, str) else (raw_scroll_n or {})
                    print(f"[{cid}] 聊天定位：{str(scroll_n)[:150]}", file=sys.stderr, flush=True)
                    if not scroll_n.get("ok"):
                        report["skipped"].append({"candidate": cid, "device": device,
                                                  "reason": f"聊天定位失败：{scroll_n.get('error') or '定位未命中'}，不截图"})
                        continue
                except Exception as exc:  # noqa: BLE001
                    report["skipped"].append({"candidate": cid, "device": device,
                                              "reason": f"聊天定位异常：{type(exc).__name__}，不截图"})
                    continue
                # 4) 时间必须是「月-日/年-月-日」而不是「今天/昨天」
                #    搜索页会话视图没有「点击日期→固定显示」的控件，
                #    但只要画面里的时间是绝对格式（12/01 04:17:44）就已经合规，直接放行。
                abs_ok = False
                try:
                    stamps = [str(m.get("create_time") or "") for m in msgs if m.get("create_time")]
                    abs_ok = bool(stamps) and all(
                        re.match(r"^(\d{4}[/-])?\d{1,2}[/-]\d{1,2}\s+\d{1,2}:\d{2}:\d{2}$", x)
                        for x in stamps)
                except Exception:  # noqa: BLE001
                    abs_ok = False
                if not abs_ok:
                    try:
                        time_ok, _time_info = await _ensure_fixed_date(client, device)
                        if not time_ok:
                            report["skipped"].append({"candidate": cid, "device": device,
                                                      "reason": "聊天时间未切成固定日期格式，不截图"})
                            continue
                    except Exception:  # noqa: BLE001
                        pass
                # 5) 最小化浮窗，露出最右资料面板
                try:
                    await client.evaluate(JS_MINIMIZE_FLOAT)
                except Exception:  # noqa: BLE001
                    pass
                await _pin_viewport(client, 1920, 996)
                await _close_modals(client, "截图前")
                # 凭证必须含右侧「客服面板 → 充值订单」的订单卡片。
                # 已接待视图：资料面板是独立 iframe，走 iframe 内展开；
                # 搜索页视图：右侧客服面板在主文档里，直接点 tab 层级。
                # 两种视图的右侧面板都是 iframe：先点主 tab（资料/客服面板）把它显示出来
                try:
                    raw_pt2 = await client.evaluate(js_open_profile_tab())
                    pt2 = json.loads(raw_pt2) if isinstance(raw_pt2, str) else (raw_pt2 or {})
                    if not pt2.get("ok"):
                        raw_cp = await client.evaluate(js_click_customer_panel())
                        print(f"[{cid}] 客服面板 tab：{raw_cp}", file=sys.stderr, flush=True)
                    else:
                        print(f"[{cid}] 资料 tab：{raw_pt2}", file=sys.stderr, flush=True)
                except Exception:  # noqa: BLE001
                    pass
                try:
                    # 会话切过来时资料面板没加载（iframe 根本不存在）：
                    # 先点「资料」标签把 iframe 拉起来，再在里面切「充值订单」。
                    try:
                        raw_pt = await client.evaluate(js_open_profile_tab())
                        print(f"[{cid}] 资料标签：{raw_pt}", file=sys.stderr, flush=True)
                    except Exception:  # noqa: BLE001
                        pass
                    # 2026-12-12：资料iframe的URL openid可能是attr/search/zhima中任一个
                    # （9570437371：iframe用search的openid，attr/chat是另一个→找不到）。
                    # 逐个尝试所有候选openid，任一命中即用。
                    _cur_oid = str((cur.get("openid") if isinstance(cur, dict) else "") or "").split(".")[0]
                    _chat_oid = str(chat.get("openid") or "").split(".")[0]
                    _search_oid = str((_attr.get("search") or {}).get("openid") or "").split(".")[0]
                    _oid_candidates = []
                    for _o in (_cur_oid, _search_oid, _attr_openid.split(".")[0],
                               _zhima_openid.split(".")[0], _chat_oid):
                        if _o and _o not in _oid_candidates:
                            _oid_candidates.append(_o)
                    openid_base = _oid_candidates[0] if _oid_candidates else ""
                    iframe = None
                    for _oid_try in _oid_candidates:
                        iframe = await _find_iframe(args.port, _oid_try, timeout=8, page=client)
                        if iframe is not None:
                            print(f"[{cid}] 资料iframe命中 openid={_oid_try[:20]}", file=sys.stderr, flush=True)
                            break
                    if iframe is None:
                        # 2026-12-10：chat.openid 与实际资料 iframe 的 openid 常不一致（搜索结果 vs 会话真实身份），
                        # 导致找不到 iframe、跳过订单展开直接截图（截到设备信息tab的错证据）。
                        # 兜底：枚举所有 xiaokefu iframe，取 body 含目标设备号的那个。
                        try:
                            import urllib.request as _ur
                            _op = _ur.build_opener(_ur.ProxyHandler({}))
                            _targets = json.loads(_op.open(f"http://127.0.0.1:{args.port}/json", timeout=2).read().decode())
                            for _t in _targets:
                                if _t.get("type") != "iframe" or "xiaokefu" not in _t.get("url",""): continue
                                if not _t.get("webSocketDebuggerUrl"): continue
                                _c = cdp.CDP(_t["webSocketDebuggerUrl"])
                                try:
                                    _body = str(await _c.evaluate("document.body.innerText||''"))
                                    _oid_key = openid_base[:16] if openid_base else ""
                                    if (device and device in _body) or (_oid_key and _oid_key in _body):
                                        iframe = _c
                                        print(f"[{cid}] 兜底找到资料 iframe（设备/oid命中）", file=sys.stderr, flush=True)
                                        break
                                except Exception:
                                    pass
                        except Exception as exc:
                            print(f"[{cid}] iframe兜底枚举异常：{type(exc).__name__}", file=sys.stderr, flush=True)
                    if iframe is None:
                        # 找不到资料 iframe 就不能展开订单，绝不截图（否则截到设备信息tab的错证据）
                        report["skipped"].append({"candidate": cid, "device": device,
                            "reason": "找不到客户资料iframe，无法展开本单订单，不截图避免截错单"})
                        continue
                    else:
                        order_obj = (((db.get_claim_candidate(TENANT, cid) or {}).get("evidence") or {})
                                     .get("aftersales_order") or {})
                        # 2026-12-08：金额兜底加 orderActualPayMoney/orderMoney（售后真实字段），
                        # 否则金额空→面板模糊匹配→双设备号客户可能截到旧单。
                        amount = (facts.get("order_amount") or order_obj.get("orderAmount")
                                  or order_obj.get("orderActualPayMoney") or order_obj.get("orderMoney") or "")
                        paid_at_2 = str(facts.get("order_time") or "")
                        order_no_2 = str(facts.get("order_no") or "")
                        # 2026-12-12 重构：先直接展开订单，匹配成功就【完全不碰卡号切换】。
                        # 单设备号客户面板默认就是目标设备，切换是多余且有害的（长脚本跨导航必-32000）。
                        # 只有展开失败（面板显示旧设备）时才切设备重试。
                        target_dev = str(facts.get("order_vcode") or facts.get("order_iccid") or "").strip()
                        raw_order = await iframe.evaluate(js_recharge_order(str(amount), paid_at_2, order_no_2))
                        order_info = json.loads(raw_order) if isinstance(raw_order, str) else (raw_order or {})
                        print(f"[{cid}] 充值订单展开(首次)：{str(order_info)[:160]}", file=sys.stderr, flush=True)
                        if not order_info.get("matched") and target_dev:
                            # 首次没匹配 → 可能面板显示的是旧设备，切到目标设备再试一次
                            print(f"[{cid}] 首次未匹配，尝试切设备 {target_dev}", file=sys.stderr, flush=True)
                            await asyncio.sleep(1.0)
                            sw = {}
                            for _retry in range(2):
                                try:
                                    raw_sw = await iframe.evaluate(js_switch_device(target_dev))
                                    sw = json.loads(raw_sw) if isinstance(raw_sw, str) else (raw_sw or {})
                                    break
                                except Exception as exc:  # noqa: BLE001
                                    print(f"[{cid}] 卡号切换异常({_retry+1}/2)：{type(exc).__name__}", file=sys.stderr, flush=True)
                                    sw = {"ok": False, "error": f"{type(exc).__name__}"}
                                    if _retry == 0:
                                        await asyncio.sleep(1.5)
                                        try:
                                            iframe = await _find_iframe(args.port, openid_base, timeout=10, page=client) or iframe
                                        except Exception:
                                            pass
                            print(f"[{cid}] 卡号切换：{str(sw)[:120]}", file=sys.stderr, flush=True)
                            report.setdefault("card_switch", []).append(
                                {"candidate": cid, "target": target_dev, "result": sw})
                            # 2026-12-12：-32000(navigated or closed)多为登录已执行、页面导航导致
                            # evaluate返回失败——不是登录失败。重取iframe后再试展开订单。
                            _nav_err = "-32000" in str(sw.get("error") or "") or "navigated or closed" in str(sw.get("error") or "")
                            if sw.get("ok") or sw.get("already") or _nav_err:
                                await asyncio.sleep(1.5)
                                iframe2 = None
                                for _oid_try in _oid_candidates:
                                    iframe2 = await _find_iframe(args.port, _oid_try, timeout=8, page=client)
                                    if iframe2 is not None:
                                        break
                                if iframe2 is not None:
                                    iframe = iframe2
                                try:
                                    raw_order = await iframe.evaluate(js_recharge_order(str(amount), paid_at_2, order_no_2))
                                    order_info = json.loads(raw_order) if isinstance(raw_order, str) else (raw_order or {})
                                    print(f"[{cid}] 充值订单展开(切设备后)：{str(order_info)[:160]}", file=sys.stderr, flush=True)
                                except Exception as _oe:
                                    print(f"[{cid}] 切设备后展开异常：{type(_oe).__name__}", file=sys.stderr, flush=True)
                        # 2026-12-08：匹配失败必须跳过截图，不能带着截错的订单当证据提交。
                        if order_no_2 and not order_info.get("matched"):
                            report["skipped"].append({
                                "candidate": cid,
                                "reason": f"充值订单未点开本单 {order_no_2}（面板里没匹配到），跳过避免截错单"})
                            continue
                except Exception as exc:  # noqa: BLE001
                    print(f"[{cid}] 订单面板展开失败：{type(exc).__name__}", file=sys.stderr, flush=True)
                try:
                    shifted_n = await client.evaluate(JS_SCROLL_ORDER_PANEL)
                    print(f"[{cid}] 订单面板：{shifted_n}", file=sys.stderr, flush=True)
                except Exception:  # noqa: BLE001
                    pass
                # 2026-12-10 截图前最终复核：tab 必须还在充值订单且订单详情含本单订单号
                try:
                    if iframe is None:
                        raise RuntimeError("无资料iframe，无法复核订单")
                    verify_js = JS_VERIFY_ORDER_SHOT.replace("/*ORDERNO*/", json.dumps(str(order_no_2 or ""), ensure_ascii=False))
                    vraw = await iframe.evaluate(verify_js)
                    v = json.loads(vraw) if isinstance(vraw, str) else (vraw or {})
                    print(f"[{cid}] 截图前订单复核：{str(v)[:160]}", file=sys.stderr, flush=True)
                    if not v.get("ok"):
                        report["skipped"].append({"candidate": cid, "device": device,
                            "reason": f"截图前复核失败：充值订单tab/本单订单号不在画面（{str(v.get('detail'))[:60]}），不截图避免截错单"})
                        continue
                except Exception as exc:  # noqa: BLE001
                    pass  # 复核JS异常不阻断截图（保守：让后续内容校验兜底）
                raw = await client.screenshot()
                if not raw:
                    await _wait_chat_ready(client, 8)
                    await asyncio.sleep(2)
                    raw = await client.screenshot()
                if raw:
                    shot_ok, shot_why = screenshots.looks_like_page_capture(raw)
            # 闸门结果已在「原始帧」阶段算好（裁剪后比例会变，不能拿裁剪图判定）
            if not shot_ok:
                report["skipped"].append({"candidate": cid, "device": device, "reason": shot_why})
                continue
            if not raw:
                report["skipped"].append({"candidate": cid, "device": device, "reason": "CDP 截图失败"})
                continue
            # 2026-12-08：重补截图时清掉该候选旧图，否则旧错图+新图共存，
            # 预览取第0张仍是错的（双设备号截错单场景）。只保留最新一张作为提交证据。
            old_shots = list(((db.get_claim_candidate(TENANT, cid) or {}).get("evidence") or {}).get("screenshots") or [])
            if old_shots:
                ev_old = dict((db.get_claim_candidate(TENANT, cid) or {}).get("evidence") or {})
                ev_old["screenshots"] = []
                db.update_claim_candidate_evidence(TENANT, cid, ev_old)
            added = screenshots.save_upload(TENANT, cid, ACTOR, f"auto-{device}.png", raw, label)
            if not added.get("ok"):
                report["errors"].append({"candidate": cid, "error": added.get("error")})
                continue
            report["screenshotted"] += 1

        # 单间留一点间隔：连续查售后接口容易触发「查询太频繁」
        try:
            gap_s = float(settings.load().get("import_gap_seconds") or 3)
        except Exception:  # noqa: BLE001
            gap_s = 3.0
        if gap_s > 0:
            await asyncio.sleep(gap_s)

        if args.dry_run:
            try:
                cand_p = db.get_claim_candidate(TENANT, cid) or {}
                ev_p = dict(cand_p.get("evidence") or {})
                ev_p["preview_at"] = datetime.now().isoformat(timespec="seconds")
                ev_p["preview_by"] = ACTOR
                db.update_claim_candidate_evidence(TENANT, cid, ev_p)
                report["previewed"] = int(report.get("previewed") or 0) + 1
            except Exception:
                pass
            report["skipped"].append({"candidate": cid, "reason": "dry-run 未提交"})
            continue
        # 归属无效时即使已有截图也不提交（证据保留供人工复核）
        ev = dict((db.get_claim_candidate(TENANT, cid) or {}).get("evidence") or {})
        if not (ev.get("attribution") or {}).get("valid"):
            # 2026-12-11：归属无效直接排除，避免留在eligible里反复补截图/跳过
            try:
                db.review_claim_candidate(TENANT, cid, "excluded", ACTOR,
                                          "invalid_attribution:归属判定无效")
                report["invalid_excluded"] = int(report.get("invalid_excluded") or 0) + 1
            except Exception:
                pass
            report["skipped"].append({"candidate": cid, "reason": "归属判定无效，不提交"})
            continue
        preview = registration.build_registration_preview(TENANT, cid, ACTOR)
        if not preview.get("ok"):
            report["errors"].append({"candidate": cid, "error": preview.get("error")})
            continue
        blockers = preview.get("blockers") or []
        if blockers:
            report["skipped"].append({"candidate": cid, "reason": "；".join(blockers)})
            continue
        result = registration.submit_registration(TENANT, cid, ACTOR, True, False)
        if result.get("ok"):
            report["submitted"] += 1
            report["submitted_ids"].append(cid)
        else:
            report["errors"].append({"candidate": cid, "error": result.get("error")})

    db.add_audit(TENANT, ACTOR, "claim.evidence.auto", "batch", "ok",
                 {k: report.get(k) for k in ("candidates", "screenshotted", "submitted")})
    if bg_target:
        await cdp.close_target(args.port, bg_target)
        print("已关闭后台页卡（主会话未受影响）", file=sys.stderr)
    return report


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--attach", action="store_true", help="接管客服小助手已登录会话（端口9222），开后台页卡，不二次登录")
    ap.add_argument("--starred", action="store_true", help="只遍历客服系统星标客户列表（不做搜索），用聊天里的设备号匹配候选")
    ap.add_argument("--no-order-panel", action="store_true", help="截图时不展开客户资料的充值订单面板（默认展开）")
    ap.add_argument("--star-name", default="", help="只处理指定客户名的星标客户（如 8510493793）")
    ap.add_argument("--star-timeout", type=int, default=25,
                    help="单客户处理超时秒数，超时跳过（下一圈再试）")
    ap.add_argument("--round-budget", type=int, default=480,
                    help="整轮时间预算秒数，超预算立即收工，剩余客户留到下一轮")
    ap.add_argument("--star-color", default=os.environ.get("WORKBENCH_STAR_COLOR", "#FF9900"),
                    help="只看该颜色的星标客户，默认黄星 #FF9900（界面可选）；传 any 表示不限颜色")
    ap.add_argument("--from-date", default=os.environ.get("WORKBENCH_RANGE_FROM", ""),
                    help="抓取客户起始日期 YYYY-MM-DD（按会话最后消息时间），留空=当月")
    ap.add_argument("--to-date", default=os.environ.get("WORKBENCH_RANGE_TO", ""),
                    help="抓取客户结束日期 YYYY-MM-DD，留空=至今")
    ap.add_argument("--force-order", default="", help="强制用指定订单号建候选（用于验证截图规则，忽略是否已申请）")
    ap.add_argument("--candidate-ids", default="", help="只处理指定候选 ID（逗号分隔，导入文件模式用）")
    ap.add_argument("--port", type=int, default=int(os.environ.get("KEFU_CDP_PORT", "9222")),
                    help="客服窗口 CDP 端口：内嵌 exe 用 9223，外部客服小助手用 9222")
    ap.add_argument("--single-page", dest="single_page", action="store_true", default=None,
                    help="复用已登录客服页本身，不新建页卡（内嵌窗口 9223 默认开启）")
    ap.add_argument("--multi-page", dest="single_page", action="store_false",
                    help="强制新开后台页卡（外部 Chrome 内核的客服小助手用）")
    ap.add_argument("--worker-window", action="store_true",
                    help="使用同会话隐藏窗口 about:blank#wb-worker-N，不动主客服窗口")
    ap.add_argument("--worker-index", type=int, default=1, help="隐藏窗口编号：1 或 2")
    ap.add_argument("--profile", default=DEFAULT_PROFILE)
    ap.add_argument("--no-launch", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--reuse", action="store_true", help="已有截图则跳过重新截图")
    ap.add_argument("--limit", type=int, default=10)
    ap.add_argument("--recent-minutes", type=int, default=0,
                    help="只处理最近 N 分钟有新消息的星标客户（0=全量）")
    ap.add_argument("--any-month", action="store_true",
                    help="不限制月份（默认只处理本月有消息的星标客户）")
    ap.add_argument("--label", default="聊天记录")
    ap.add_argument("--wait-login", type=int, default=0, help="等待人工登录的秒数（首次使用）")
    args = ap.parse_args()
    args.month_only = not args.any_month
    # 手工在命令行跑时最容易踩的坑：没设 WORKBENCH_DATA_DIR 就会写进项目目录的 data/，
    # 而界面读的是 %APPDATA%\own-workbench\data\，于是「提交成功但列表看不到」。
    if not os.environ.get("WORKBENCH_DATA_DIR"):
        app_data = Path(os.environ.get("APPDATA", "")) / "own-workbench" / "data"
        if (app_data / "workbench.sqlite3").exists() and Path(db.DATA_DIR) != app_data:
            print(f"[警告] 当前库={db.DATA_DIR}，界面用的是 {app_data}。"
                  f"手工核对/重跑请加环境变量 WORKBENCH_DATA_DIR=\"{app_data}\"",
                  file=sys.stderr, flush=True)
    result = asyncio.run(run_starred(args) if args.starred else run(args))
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
