# -*- coding: utf-8 -*-
"""1.1.379 文档与记忆更新（退费场景不适用首充免引导兜底）。"""
import json
import datetime

WS = r'D:/2026-12-04-23-31-49'


def edit(path, pairs):
    s = open(path, encoding='utf-8').read()
    for old, new in pairs:
        c = s.count(old)
        assert c == 1, f'{path}: anchor count={c} for {old[:70]!r}'
        s = s.replace(old, new, 1)
    open(path, 'w', encoding='utf-8', newline='\n').write(s)
    print('updated', path)


# ---------- 项目总结 ----------
p_sum = WS + '/项目总结.md'
s = open(p_sum, encoding='utf-8').read()
i = s.find('| 1.1.379 |')
assert i > 0
j = s.find('\n', i)
row379 = (
    '| 1.1.379 | 【改什么】修复「退费场景的首充误判单被当可提交业绩」：案例 `998600618849 / MH27122711575378004`'
    '（客户此前订购过套餐，本次重新订购被奇成后台误判为“首充”，聊天为单网补差升级双网 + 发支付凭证核算退回费用；'
    '旧逻辑因 `first_charge=1` 走首充免引导兜底提交 `double_registered`，用户已手动撤回）。'
    '【根因】`_record_verdict` 首充分支 `elif not _is_custom and first_charge==\'1\'` 无脑放行，'
    '不检查聊天候选是否退费/退款场景；4 条候选全是「补差升级/支付凭证/核算退回费用」仍保留 `eligible=True`。'
    '【怎么改】pyrt 379（`patch_379_pyrt.py`，仅改 `_record_verdict` 首充分支，其余子树零改动）：'
    '首充分支内扫描 `_cands`，任一候选含退费词（`退款/退回费用/核算退回/退费`）则 '
    '`eligible=False / guidance_required=False / reason=invalid_no_guidance / detail.guidance.error=first_charge_refund_scene`，'
    '禁止走 AI 兜底；非退费首充兜底保持原口径；与 `double_claim` 无关（双记有确认引导仍 `eligible_guided`）。'
    ' | `patch_379_pyrt.py` / `deploy_local_379.py` / `pack_installer_379.py` / `tests/test_pyrt_379_refund_first_charge.py`（4 组）/ `upd_docs_379.py` | '
    'pyrt md5 `26bde5ad561146e8ae8820c8e017e0f0`（3,586,040 B）；automation/plugin 沿用 1.1.377'
    '（md5 `8541153107f1777b628a0ae400bc838e` / `d06447555a75520538b4d2cf31d72308`）；'
    '安装器 180,363,973 B，md5 `c8e810fe0264facd41d675b01a13bb6c`，sha256 `b98785d2e615c43502e00d052bdb67ab94f46d41b688e3e10f80342ec128c1f2`；'
    '门禁 `verify_final.py` **44/44**（golden=21,goto=7,374=11,375=3,376=6,378=7,379=4）；'
    '本机 01:06 部署 1.1.379（pyrt 26bde5ad）、`__arAutoState=working` 主轮自续；'
    '历史同退费词首充单另 2 笔（`35569364` 退款说明、`9503404792` 核算退回费用）未擅动、待人工确认；'
    '已撤回单本地记录未改（`auto_claims` 仍 double_registered） |'
)
s = s[:i] + row379 + s[j:]
k = s.find('## 1.1.379 ')
assert k > 0
s = s[:k] + '''## 1.1.379 退费场景不适用首充免引导兜底（2026-12-28 00:45–01:10）

### 1. 问题与证据
- 用户报：`998600618849` 这类单“就算是首充也不能算可提交业绩，我已经手动撤回了”；随后澄清：
  **“不是双记单不适用首充免引导，是这个客户为退费场景，客户之前有订购过套餐所以重新订购后是被奇成后台误判为首充了”**。
- 只读核查：订单 `MH27122711575378004`（2026-12-27 11:57:53，149 元，`S149元/6个月/每月1500G`，奇成 `isFirstRecharge=1`），
  25 日前的历史订单证据未随本次查询返回；`performance_mode=double`（主单李佩珊/抖店，双记黄天胜）；00:27:33 以 `eligible_first_charge` 提交。
- `auto_run_items.detail` 4 条候选全是“当前订购的套餐是单网…补差升级双网通道 / 体验时长… / 发支付凭证核算退回费用”，
  `_is_confirmed_guide` 全 False；`_record_verdict` 首充分支在 `all(_is_explanatory)` 与 AI 之前直接走 `first_charge_fallback_no_guide` 放行。

### 2. 规则设计（第一性原理）
- 首充免引导兜底是给「真实首充、客服没留标准引导话术」的宽容；一旦聊天明确是退费/退款场景
  （核算退回费用 / 申请退款 / 退费），说明不是正常首充成交（本例为续费/升级被奇成误标首充），首充标记不可信。
- 唯一改动：`_record_verdict` 首充分支内扫描候选，任一候选含 `退款 / 退回费用 / 核算退回 / 退费` → 直接
  `invalid_no_guidance`（error `first_charge_refund_scene`，不走 AI，防 AI 把补差升级/退费说明打高分）；
  非退费首充兜底口径完全不变；**不按 `double_claim` 判定**。
- 影响面（全部 362 笔 `auto_claims`、135 笔首充兜底）：命中退费词的仅 3 笔 ——
  `998600618849`（本笔，退回费用）、`9503404792`（12-24，核算退回费用）、`35569364`（12-20，退款说明）；其余首充单零影响。

### 3. 验证与发布
- 基线：从 378 实包重建 `_record_verdict`（base374/record_verdict.py + 374 改造 + `tests/guide_rules_370.py` 嵌套函数）
  `sem_eq` 与 378 一致后才改；嵌套引导/解释函数与签名未变，仅首充分支新增退费词判断与错误码 `first_charge_refund_scene`。
- 门禁：新增 `tests/test_pyrt_379_refund_first_charge.py` 4 组（998600618849 原文拦截、9503404792 退费文案拦截、
  非退费首充含 double_claim=True 仍正常提交、确认引导优先仍 eligible_guided），`verify_final.py` 44/44（含热更第二套 exe 回放）。
- 本机部署：`deploy_local_379.py` 两次替换后最终 pyrt `26bde5ad561146e8ae8820c8e017e0f0`（3,586,040 B），
  `__arAutoState=working` 主轮自续；备份 `claim_automation.bak-before-379-*.sqlite`。
- 发布：安装器 180,363,973 B / md5 `c8e810fe0264facd41d675b01a13bb6c` / sha256
  `b98785d2e615c43502e00d052bdb67ab94f46d41b688e3e10f80342ec128c1f2`；热更站 1.1.379 与 GitHub Release `v1.1.379`。
- 未动历史：`9503404792`、`35569364` 两笔同退费词的首充已登记单未擅自撤回，待用户确认；
  已撤回的 998600618849 本地记录按用户跳过未改。
'''
open(p_sum, 'w', encoding='utf-8', newline='\n').write(s)

# ---------- 项目规则与踩坑 ----------
p_rules = WS + '/项目规则与踩坑.md'
s = open(p_rules, encoding='utf-8').read()
k = s.find('## 2026-12-28 1.1.379 ')
assert k > 0
s = s[:k] + '''## 2026-12-28 1.1.379 新增铁律（退费场景不适用首充免引导兜底）

1. **★退费场景即使奇成标首充也不可提交**：首充 `first_charge='1'` 的 `not _is_custom and ...` 分支内必须检查候选聊天；
   任一候选含退费词 `退款 / 退回费用 / 核算退回 / 退费` → 直接 `eligible=False / reason=invalid_no_guidance / error='first_charge_refund_scene'`，**禁止**进入 AI 兜底。
   客户此前订购过套餐、本次重新订购被奇成误判为首充的（如 `998600618849 / MH27122711575378004`，聊天为单网补差升级双网 + 发支付凭证核算退回费用）即属此类。
2. **首充兜底不是无脑放行，也不要误伤普通首充**：仅退费词命中才拦截；普通首充（问设备号/寒暄/客服查询等待，即使带 `double_claim=True`）仍走 `eligible_first_charge` 兜底；
   有确认引导的双记仍按更早 `_hit` 分支判 `eligible_guided`。**禁止**把“双记单不适用首充兜底”当规则（用户 2026-12-28 明确纠正）。
3. **验证要求**：改 `_record_verdict` 必须从线上 pyrt 重建源码并先 `base_equiv.sem_eq` 证明等价再改；
   测试直接解包产出 exe 跑真实字节码，覆盖“该拦的拦 / 该过的过”对称用例；`verify_final.py` 必须 44/44（含热更第二套 exe）。
'''
open(p_rules, 'w', encoding='utf-8', newline='\n').write(s)

# ---------- README ----------
p_readme = WS + '/README.md'
s = open(p_readme, encoding='utf-8').read()
for a, b in [
    ('当前版本：**1.1.378**', '当前版本：**1.1.379**'),
    ('180,363,029 字节', '180,363,973 字节'),
    ('zhima-assistant-mod-setup-1.1.378.exe', 'zhima-assistant-mod-setup-1.1.379.exe'),
    ('releases/download/v1.1.378/', 'releases/download/v1.1.379/'),
    ('releases/tag/v1.1.378', 'releases/tag/v1.1.379'),
    ('pyrt md5：`55f21fc07cb8c4285b580c73bec7b4e9`', 'pyrt md5：`26bde5ad561146e8ae8820c8e017e0f0`'),
    ('安装器 md5：`e55f1b061f81d89c0702befad9995aa8`', '安装器 md5：`c8e810fe0264facd41d675b01a13bb6c`'),
]:
    assert a in s, a
    s = s.replace(a, b)
open(p_readme, 'w', encoding='utf-8', newline='\n').write(s)
print('updated', p_readme)

# ---------- STATE ----------
open(WS + '/STATE.md', 'w', encoding='utf-8', newline='\n').write('''# STATE.md — 当前状态速记（每次版本变更后覆写）

- 更新时间：2026-12-28 01:10（GMT+8）
- 当前版本：**1.1.379**（1.1.379 pyrt + 1.1.377 automation/plugin）
- pyrt md5：`26bde5ad561146e8ae8820c8e017e0f0`（3,586,040 B）
- automation.bundle.js md5：`8541153107f1777b628a0ae400bc838e`（1.1.377）
- plugin.bundle.js md5：`d06447555a75520538b4d2cf31d72308`（1.1.377）
- app.asar md5：`749ff7b6f47ae13ccace7719b8fd47f6`（未改）
- 安装器：`zhima-assistant-mod-setup-1.1.379.exe`（180,363,973 B，md5 `c8e810fe0264facd41d675b01a13bb6c`，sha256 `b98785d2e615c43502e00d052bdb67ab94f46d41b688e3e10f80342ec128c1f2`），GitHub Release `v1.1.379`
- 本机：已部署 1.1.379（pyrt 26bde5ad + automation377/plugin377），`D:/py312/python.exe verify_final.py` = **44/44**（golden=21,goto=7,374=11,375=3,376=6,378=7,379=4）
- 本机运行态：`__arAutoState='working'` 主轮自续；01:06 完成重启部署，备份 `claim_automation.bak-before-379-*.sqlite`
- 1.1.379 规则：`_record_verdict` 首充分支扫描候选退费词（退款/退回费用/核算退回/退费）→ 命中直接 `invalid_no_guidance`（error `first_charge_refund_scene`，不走 AI）；非退费首充兜底不变；与 double_claim 无关
- 背景：用户手动撤回 `998600618849 / MH27122711575378004`（客户此前订购过套餐、重新订购被奇成误判首充，聊天为补差升级/核算退回费用退费场景）；本地 `auto_claims` 仍 `double_registered` 未改
- 历史同退费词首充单 2 笔未动（`9503404792` 核算退回费用、`35569364` 退款说明）待人工确认
- 热更站：本地 `release-site` 已备 `zhima-pyrt-1.1.379.zip` / `zhima-bundle-1.1.379.zip` / 清单（发布状态见发布核验）
''')

# ---------- 交接总结 ----------
with open(WS + '/交接总结-20261223.md', 'a', encoding='utf-8', newline='\n') as f:
    f.write('''

---

## 2026-12-28 1.1.379 补充交接（退费场景不适用首充免引导兜底）

- **问题**：用户手动撤回 `998600618849 / MH27122711575378004`（149 元 `S149元/6个月/每月1500G`；客户此前有订购过套餐，重新订购被奇成后台误判“首充”；聊天为单网补差升级双网 + 发支付凭证核算退回费用）。用户明确不是“双记单不适用首充”，而是**退费场景**不能算可提交业绩。
- **1.1.379**（pyrt 仅改 `_record_verdict` 首充分支；md5 `26bde5ad561146e8ae8820c8e017e0f0`，3,586,040 B；`patch_379_pyrt.py`、`deploy_local_379.py`、`pack_installer_379.py`、`tests/test_pyrt_379_refund_first_charge.py` 4 组、`upd_docs_379.py`）：首充分支扫描候选，任一含退费词 `退款/退回费用/核算退回/退费` → 直接 `invalid_no_guidance`（error `first_charge_refund_scene`，不走 AI）；非退费首充兜底不变；与 double 无关。
- **影响面**：135 笔首充兜底单中命中退费词仅 3 笔（`998600618849`、`9503404792`、`35569364`），其余 0 影响。
- **验证**：378 基线重建 `sem_eq` 一致 → 370/371/373/374/375/376/378/379 全过；`verify_final.py` 44/44；01:06 本机部署最终 pyrt（备份 `claim_automation.bak-before-379-*.sqlite`），`__arAutoState=working` 主轮自续。
- **发布**：安装器 180,363,973 B，md5 `c8e810fe0264facd41d675b01a13bb6c`，sha256 `b98785d2e615c43502e00d052bdb67ab94f46d41b688e3e10f80342ec128c1f2`；GitHub Release `v1.1.379`；热更站 1.1.379（见 `manual_audit/release_379_summary.json`）。
- **未处理（待用户确认）**：
  1. 本地 `auto_claims`（998600618849）仍 `double_registered`，今日计数含该笔（用户此前对处理选项选择跳过）。
  2. 历史 2 笔同退费词首充已登记单：`9503404792`（12-24，核算退回费用）、`35569364`（12-20，退款说明）；未擅自撤回。
''')

# ---------- 当日记忆日志 ----------
with open(WS + '/.workbuddy/memory/2026-12-28.md', 'a', encoding='utf-8', newline='\n') as f:
    f.write('''
## 2026-12-28 01:00–01:10 1.1.379 退费场景不适用首充免引导兜底

- 用户纠正首版理解：不是双记单不适用首充兜底，而是 998600618849 属退费场景（客户此前订购过套餐，重新订购被奇成后台误判首充，聊天为补差升级双网 + 发支付凭证核算退回费用），首充标记不可信。
- 1.1.379 最终版（仅改 _record_verdict 首充分支）：任一候选含退费词（退款/退回费用/核算退回/退费）→ invalid_no_guidance（error first_charge_refund_scene，不走 AI）；非退费首充兜底/确认引导优先不变；与 double_claim 无关。pyrt md5 26bde5ad561146e8ae8820c8e017e0f0（3,586,040 B）。
- 影响面：135 笔首充兜底仅 3 笔命中（998600618849、9503404792、35569364）；测试 tests/test_pyrt_379_refund_first_charge.py 4 组 + 370/371/373/374/375/376/378 全过；verify_final.py 44/44。
- 本机 01:06 部署，__arAutoState=working 主轮自续；安装器 180,363,973 B md5 c8e810fe0264facd41d675b01a13bb6c sha256 b98785d2e615c43502e00d052bdb67ab94f46d41b688e3e10f80342ec128c1f2；GitHub Release v1.1.379。
- 未动：本地已撤回单仍 double_registered；历史 9503404792 / 35569364 同退费词首充单未撤回，待确认。
''')

# ---------- decisions.jsonl ----------
rec = {
    "ts": datetime.datetime.now().strftime('%Y-%m-%dT%H:%M:%S'),
    "actor": "workbuddy",
    "version": "1.1.379",
    "decision": "退费场景不适用首充免引导兜底：_record_verdict 首充分支内任一候选含退款/退回费用/核算退回/退费 → 直接 invalid_no_guidance（error first_charge_refund_scene，不走 AI）；非退费首充兜底不变，与 double_claim 无关。",
    "reason": "998600618849/MH27122711575378004 客户此前订购过套餐、重新订购被奇成误判首充，聊天为单网补差升级双网+核算退回费用；用户手动撤回并澄清是退费场景，不是双记单不适用首充。",
    "evidence": ["D:/upgrade_343/patch_379_pyrt.py", "D:/2026-12-04-23-31-49/tests/test_pyrt_379_refund_first_charge.py (4 groups)", "D:/2026-12-04-23-31-49/verify_final.py 44/44", "D:/upgrade_343/out/zhima-pyrt-379.exe md5 26bde5ad561146e8ae8820c8e017e0f0", "installer md5 c8e810fe0264facd41d675b01a13bb6c sha256 b98785d2e615c43502e00d052bdb67ab94f46d41b688e3e10f80342ec128c1f2"],
    "supersedes": "双记单不适用首充免引导兜底（同版本首版误判，未发布）",
}
with open(WS + '/.workbuddy/memory/decisions.jsonl', 'a', encoding='utf-8', newline='\n') as f:
    f.write(json.dumps(rec, ensure_ascii=False) + '\n')
print('all docs & memory updated')
