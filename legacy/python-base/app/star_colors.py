"""星标颜色：发现客服列表里实际存在的颜色，并提供统一的命名/匹配口径。

界面只让用户选「当前星标列表里有的颜色」；客服页不可用时回退到最近一次
观测快照（reports/star_by_day.json，2026-11-30）。匹配按色系，容忍客服系统
同一颜色的细微色值差异（例如黄星 #FF9900 / #FFA000）。
"""
from __future__ import annotations

import asyncio
import colorsys
import json
import os
import re
import time
from datetime import datetime
from typing import Any

# 最近一次从客服星标列表观测到的颜色（含数量），仅作离线回退。
OBSERVED_SNAPSHOT: dict[str, int] = {
    "#FF9900": 1610,  # 黄
    "#FB363F": 95,    # 红
    "#22A665": 61,    # 绿
    "#164799": 2,     # 蓝
    "#6524FD": 1,     # 紫
}

# 界面固定提供的五种星标颜色（数量尽量实时，取不到就显示 0/快照）
COLOR_CHOICES: list[tuple[str, str]] = [
    ("#FF9900", "黄"),
    ("#FB363F", "红"),
    ("#22A665", "绿"),
    ("#164799", "蓝"),
    ("#6524FD", "紫"),
]

# 实时扫描结果缓存：打开下拉/轮询状态时不要每次都去滚动客服列表
_COUNT_CACHE: dict[str, Any] = {"at": 0.0, "counts": None}

# 同一颜色的常见别名（客服系统不同版本会给出略有差异的色值）。
ALIASES: dict[str, str] = {
    "#FF9900": "黄", "#FF9500": "黄", "#FFB300": "黄", "#FFC107": "黄",
    "#FADB14": "黄", "#FAAD14": "黄", "#FFCC00": "黄", "YELLOW": "黄", "黄": "黄",
    "#FB363F": "红", "#FF0000": "红", "#F5222D": "红", "#FF4D4F": "红",
    "RED": "红", "红": "红",
    "#22A665": "绿", "#52C41A": "绿", "#00B42A": "绿", "#00B050": "绿",
    "GREEN": "绿", "绿": "绿",
    "#164799": "蓝", "#1890FF": "蓝", "#1677FF": "蓝", "#2196F3": "蓝",
    "BLUE": "蓝", "蓝": "蓝",
    "#6524FD": "紫", "#722ED1": "紫", "#9254DE": "紫", "#8000FF": "紫",
    "PURPLE": "紫", "紫": "紫",
}

# 给界面文字上色用的代表色。
REPRESENTATIVE: dict[str, str] = {
    "黄": "#FF9900", "红": "#FB363F", "绿": "#22A665",
    "蓝": "#164799", "紫": "#6524FD", "灰": "#8C8C8C", "自定义": "#595959",
}

JS_STAR_COLORS = r"""(() => {
  const st = document.querySelector('#app')?.__vue__?.$store?.state?.receive || {};
  const rows = (st.list || []).filter(f => String(f.is_star) === '1');
  const map = window.__wbStarMap || {};
  const startMs = /*START*/ || 0;
  const endMs = /*END*/ || 0;
  const msOf = f => {
    const t = Number((f && (f.last_chat_time || f.lastChatTime)) || 0);
    return t > 1e12 ? t : t * 1000;   // last_chat_time 可能是秒，兼容毫秒
  };
  const inRange = f => {
    const ms = msOf(f);
    if (!ms) return !startMs && !endMs;   // 没有最后消息时间的，限时统计时不纳入
    if (startMs && ms < startMs) return false;
    if (endMs && ms > endMs) return false;
    return true;
  };
  const out = {};
  // store.list 与 __wbStarMap 装的是同一批客户（map 就是 list 的快照），
  // 直接 concat 会把每个客户算两遍（曾出现 77 个显示成 154 个）→ 按 openid 去重
  const seen = new Set();
  const uniq = rows.concat(Object.values(map)).filter(f => {
    if (!f) return false;
    const key = String(f.openid || f.real_open_id || '') ||
                (String(f.name || '') + '|' + String(f.wechatapp_id || ''));
    if (!key) return true;
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  });
  uniq.filter(inRange).forEach(f => {
    const c = String((f && (f.color || f.star_color)) || '').trim();
    if (c) out[c.toUpperCase()] = (out[c.toUpperCase()] || 0) + 1;
  });
  return JSON.stringify({ ok: true, colors: out, loaded: rows.length, ranged: !!(startMs || endMs) });
})()"""

# 左侧会话列表是滚动懒加载：只读首屏约 29 条，后面的颜色（红/绿/蓝/紫）看不到。
JS_SCROLL_STEP = r"""(() => {
  const p = document.querySelector('.__panel') || document.querySelector('.scroll-view-content');
  if (!p) return JSON.stringify({ ok: false });
  const before = p.scrollTop;
  p.scrollTop = p.scrollHeight;
  const st = document.querySelector('#app')?.__vue__?.$store?.state?.receive || {};
  return JSON.stringify({ ok: true, moved: p.scrollTop > before,
                          loaded: (st.list || []).length,
                          total: Number(st.all_totals || 0) });
})()"""

JS_SCROLL_RESTORE = r"""(() => {
  const p = document.querySelector('.__panel') || document.querySelector('.scroll-view-content');
  if (p) p.scrollTop = 0;
  return 'ok';
})()"""


def normalize(value: Any) -> str:
    return re.sub(r"\s+", "", str(value or "")).upper()


def family(value: Any) -> str:
    """把任意色值归入黄/红/绿/蓝/紫/灰；无法判断返回空串。"""
    c = normalize(value)
    if not c:
        return ""
    if c in ALIASES:
        return ALIASES[c]
    m = re.fullmatch(r"#?([0-9A-F]{6})", c)
    if not m:
        return ""
    rgb = m.group(1)
    r, g, b = (int(rgb[i:i + 2], 16) / 255 for i in (0, 2, 4))
    h, s, _v = colorsys.rgb_to_hsv(r, g, b)
    if s < 0.18:
        return "灰"
    deg = h * 360
    if deg < 12 or deg >= 345:
        return "红"
    if deg < 70:
        return "黄"
    if deg < 170:
        return "绿"
    if deg < 260:
        return "蓝"
    return "紫"


def is_want_star_color(color: Any, want: Any) -> bool:
    """want 为空 / any / * 表示不限；其余按色系匹配，兼容近似色值。"""
    w = normalize(want)
    if w in ("", "ANY", "*"):
        return True
    c = normalize(color)
    if not c:
        return False
    if c == w:
        return True
    wf, cf = family(w), family(c)
    return bool(wf and cf and wf == cf)


def label(value: Any) -> str:
    """给日志/界面用的名称，例如「只看黄星」「不限颜色」。"""
    c = normalize(value)
    if c in ("", "ANY", "*"):
        return "不限颜色"
    return f"{family(value) or '自定义'}星"


def text_color(value: Any) -> str:
    """界面文字用的色值。"""
    return REPRESENTATIVE.get(family(value), REPRESENTATIVE["自定义"])


def _range_bounds() -> tuple[float, float]:
    """当前「抓取客户范围」的起止（秒级时间戳）；未设置回退当月，与巡检口径一致。"""
    try:
        from . import settings as app_settings

        cfg = app_settings.load()
    except Exception:
        cfg = {}

    def parse(value: Any):
        try:
            return datetime.strptime(str(value or "").strip(), "%Y-%m-%d")
        except Exception:
            return None

    start_day = parse(cfg.get("range_from"))
    end_day = parse(cfg.get("range_to"))
    if start_day or end_day:
        if start_day and end_day and start_day > end_day:
            start_day, end_day = end_day, start_day
        start = start_day.timestamp() if start_day else 0.0
        end = (end_day.replace(hour=23, minute=59, second=59, microsecond=999000).timestamp()
               if end_day else 9.9e12)
        return start, end
    now = datetime.now()
    return (now.replace(day=1, hour=0, minute=0, second=0, microsecond=0).timestamp(),
            now.replace(hour=23, minute=59, second=59, microsecond=999000).timestamp())


async def _discover(start_ms: float = 0, end_ms: float = 0) -> dict[str, int] | None:
    """连内嵌客服页，读取当前星标列表里实际出现的颜色及数量。"""
    try:
        from . import cdp

        port = int(os.environ.get("KEFU_CDP_PORT", "9223"))
        ws_url = ""
        for key in ("chat/receive", "im.xiaokefu.com.cn", "starList"):
            try:
                ws_url = cdp.get_page_ws(port, timeout=4, url_contains=key)
                break
            except Exception:
                continue
        if not ws_url:
            return None
        c = cdp.CDP(ws_url)
        # 列表是滚动懒加载的：首屏只有约 29 条，不翻到底会漏掉红/绿/蓝/紫。
        last = -1
        stable = 0
        for _ in range(24):
            raw = await asyncio.wait_for(c.evaluate(JS_SCROLL_STEP), timeout=3)
            step = json.loads(raw) if isinstance(raw, str) else (raw or {})
            loaded = int(step.get("loaded") or 0)
            total = int(step.get("total") or 0)
            if total and loaded >= total:
                break
            if loaded == last:
                stable += 1
                if stable >= 3:
                    break
            else:
                stable = 0
            last = loaded
            await asyncio.sleep(0.35)
        try:
            await c.evaluate(JS_SCROLL_RESTORE)
        except Exception:
            pass
        js = (JS_STAR_COLORS
              .replace("/*START*/", str(int(start_ms or 0)))
              .replace("/*END*/", str(int(end_ms or 0))))
        raw = await asyncio.wait_for(c.evaluate(js), timeout=8)
        data = json.loads(raw) if isinstance(raw, str) else (raw or {})
        counts = data.get("colors") or {}
        return {str(k).upper(): int(v) for k, v in counts.items() if k and int(v) > 0} or None
    except Exception:
        return None


def _counts_cached(start: float, end: float, ttl: float = 60.0) -> dict[str, int] | None:
    """实时颜色数量，带 60s 缓存（缓存键含时间范围，改范围立即重扫）。"""
    key = (int(start or 0), int(end or 0))
    now = time.time()
    if _COUNT_CACHE.get("key") == key and now - float(_COUNT_CACHE.get("at") or 0) < ttl:
        cached = _COUNT_CACHE.get("counts")
        return cached if isinstance(cached, dict) else None
    try:
        # _range_bounds 返回秒级，扫描脚本按毫秒比较
        counts = asyncio.run(_discover(float(start or 0) * 1000, float(end or 0) * 1000))
    except RuntimeError:
        counts = None
    _COUNT_CACHE.update({"key": key, "at": now, "counts": counts})
    return counts


def _by_choice(counts: dict[str, int]) -> dict[str, int]:
    """把按原始色值统计的数量归并到五个固定色系上。

    客服系统同一颜色可能有多个色值（#FF9900 / #FFA000），界面选项只有固定值，
    直接 counts.get(value) 会漏掉别名导致显示 0。
    """
    out: dict[str, int] = {}
    for key, num in (counts or {}).items():
        fam = family(key)
        for value, name in COLOR_CHOICES:
            if family(value) == fam:
                out[value] = out.get(value, 0) + int(num or 0)
                break
    return out


def available() -> list[dict[str, Any]]:
    """固定列出黄/红/绿/蓝/紫五种星标颜色（数量尽量实时，取不到用快照）。

    之前只列「实时扫描到的颜色」：客服列表懒加载、或当前只剩黄星时，
    下拉就只剩黄星，用户没法选其他颜色。颜色是过滤条件，应该始终可选。
    数量按界面「抓取客户范围」统计（范围外/无最后消息时间的客户不计）。
    """
    start, end = _range_bounds()
    counts = _counts_cached(start, end)
    source = "live" if counts else "snapshot"
    # 实时取不到数量时显示 0，不要拿历史快照冒充当前数量（快照是 11-30 的旧数据）
    counts = _by_choice(counts or {})
    return [
        {"value": value, "name": name, "label": f"{name}星",
         "text_color": REPRESENTATIVE.get(name, "#595959"),
         "count": int(counts.get(value, 0)), "source": source}
        for value, name in COLOR_CHOICES
    ]
