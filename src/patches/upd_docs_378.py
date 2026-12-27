# -*- coding: utf-8 -*-
import json as _json

def edit_file(path, pairs):
    s = open(path, encoding='utf-8').read()
    for old, new in pairs:
        c = s.count(old)
        assert c == 1, f'{path}: anchor count={c} for {old[:80]!r}'
        s = s.replace(old, new, 1)
    open(path, 'w', encoding='utf-8', newline='\n').write(s)
    print('updated OK:', path, len(pairs), 'hunks')


p_sum = r'D:/2026-12-04-23-31-49/项目总结.md'
row378 = (
    '| 1.1.378 | 【改什么】修复「判定后下新单不回炉」导致 3 个标星客户当日新单未提交（M82100577 / 9720454338 / M82121476），并把回炉/云同步时间戳链路的 LWW 缺陷一并根治。'
    '【根因】①`skipped`（already_registered/no_device_no 等）是终态，不在实时查单状态白名单，判定后新单永不回炉；'
    '②`skip_openids` 把 skipped/renewing/waiting/invalid 整批跳过且 `_on_collect` 对已存在客户直接 continue，页面最新昵称/设备号/最后聊天时间从未写回库（9720454338 后续补出设备号、3 人判定后均有新消息）；'
    '③实时查单固定 `last_live_check_at ASC LIMIT 8`，本月冷却/跳过池约 3828 个、刚判定客户排 1500 名后；'
    '④回炉写 `last_processed_at=now+3600` 未来时间戳推云后，客户 settle 写 now 被云端 LWW 判旧盖回 pending（首版 00:20–00:25 实测 8 个已 done 被云拉回 pending、并出现 1 次 `registered_double`），且等值云快照覆盖本地刷新后的昵称/设备号。'
    '【怎么改】pyrt 378（`patch_378_pyrt.py`，5 个函数签名不变，其余子树零改动）：'
    'A `claim_store.skip_openids` 只跳过真终态 done/hit/manual，skipped/renewing/waiting/invalid 回传页面刷元数据（6h 冷却每轮≤30 回炉不变）；'
    'B `collect._on_collect` 对已存在非 pending/failed 客户受保护刷新 nickname/device_nos/last_chat_ms（非空才写、只增不减、设备从空变有重置 `last_live_check_at=0`），不改 status 不入队；'
    'C `verdict._seed_pending_stars` 实时查单状态加入 skipped、排除空设备、优先 `last_chat_ms > last_processed_at*1000+5000` 再按 `last_live_check_at` 轮转、额度 8→10、修多命中后误跳后续多设备查询；v18/v22 回炉时间戳改 `max(now, 旧+1)`；'
    'D `claim_store.set_customer_status` processed 时 stamp 取 `max(now, 旧 last_processed_at+1)` 压过回炉 pending 防云 LWW 盖回；'
    'E `claim_store.apply_cloud_state` 客户合并 `<` → `<=`（等值旧云快照不覆盖本地元数据，设备缓存 checked_at `<` 不动）。'
    ' | `patch_378_pyrt.py` / `deploy_local_378.py` / `pack_installer_378.py`（PyInstaller 6.22.3）/ `tests/test_pyrt_378_new_order_reconcile.py`（7 组）/ `push_main_and_release_378.py` / `upd_docs_378.py` | '
    'pyrt md5 `55f21fc07cb8c4285b580c73bec7b4e9`（3,585,912 B）；automation/plugin/asar 沿用 1.1.377（md5 `8541153107f1777b628a0ae400bc838e` / `d06447555a75520538b4d2cf31d72308` / `749ff7b6f47ae13ccace7719b8fd47f6`）；'
    '安装器 180,363,029 B，md5 `e55f1b061f81d89c0702befad9995aa8`，sha256 `4692a9da7a615028fbdcc9d8a7d7c43fbd2a5d82f8dd1fbf6b36a59c58ee662a`；'
    '门禁 `verify_final.py` **44/44**（golden=21,goto=7,374=11,375=3,376=6,378=7）；本机实跑 3 客户全部自动回炉并提交成功：M82100577 `MH27122707122170737`(69 元) 00:21:16、M82121476 `MH27122706233370040`(109 元) 00:22:49、9720454338 `MH27122706305070116`(49 元) 00:32:50，今日 00:34 `today_registered=17`(auto 15/leak 2)；'
    '热更站远端 `zhima-hotpatch.json` 已发布并核验为 `1.1.378`（zip 可下载）；GitHub Release `v1.1.378` 上传核验 |'
    '\n\n### 4.4 十二-24/25 运行事件（非版本，但必须记录）'
)

sec378 = '''## 1.1.378 判定后新单回炉与云 LWW 时间戳修复实录（2026-12-27 07:19–2026-12-28 00:40）

### 1. 用户问题与三客户证据
- 用户 07:19 报「业绩自动化显示工作中/巡检待命，手动标星了有订单可提交业绩的客户但今日提交单量没涨」，随后给出 3 个设备号 `M82100577`、`9720454338`、`M82121476`。
- 只读核查：主轮 07:02–07:34 连续 12 批在跑（0 登记）；实时星标 110 个全在 `auto_customers`，其中 renewing 56 / waiting 23 / skipped 15 / invalid 15 / failed 1；三客户均有**今日新单且付款时间晚于上次判定**：
  - `M82100577`：`MH27122707122170737`（69 元，07:12:21）；06:30:59 已按 12-13 旧单 `MH26121314282168452`（19 元，宋杨 approved）判 `skipped/already_registered`。
  - `9720454338`：`MH27122706305070116`（49 元，06:30:50）；06:26:20 因昵称「邓绍芳」无设备号判 `skipped/no_device_no`；06:46:31 捡漏按台账查到该单但搜索无结果记 `failed/not_found`（24h 冷却）；页面昵称后已变为设备号。
  - `M82121476`：`MH27122706233370040`（109 元，06:23:33）；01:38:23 判 `renewing/renewal_waiting`（下单前），6h 冷却应 07:38 回炉，但主轮 07:34:01 因「本轮回 0 条新客户」结束且前端为 `paused`，回炉未发生。

### 2. 根因（4 条）
1. `skipped` 被当永久终态，不在实时查单状态白名单（`renewing/waiting/invalid`）内；
2. `skip_openids` 将 skipped/renewing/waiting/invalid 整批跳过 + `_on_collect` 对已存在客户直接 `continue` → 页面星标行的最新昵称/设备号/最后聊天时间从未回库（9720454338 无法获得设备、3 人「判定后新活跃」信号丢失）；
3. 实时查单池 `last_chat_ms>=月初` 的 renewing/waiting/invalid 共 2282 个（加 skipped 后 3828），按 `last_live_check_at ASC LIMIT 8` 轮转：M82121476 的 `last_live_check_at=01:39:04` 排在 1513 名之后，新单后数小时轮不到；主轮停止时更完全不跑；
4. **（修复中实测发现）** v18/v20/v21 回炉把 `last_processed_at` 写成 `now+3600` 并推云，客户 settle 为 done 时写 `now` 小于云端的未来 pending → 下一轮 `_sync_pull` 按 `last_processed_at` LWW 把本地 done 盖回 pending（首轮修复 00:20–00:25 实测 8 个已提交客户被拉回 pending，重跑时出现 1 次 `registered_double`）；同时 `apply_cloud_state` 对等值也覆盖，本地刷新的昵称/设备号被旧云快照刷回。

### 3. 修复（pyrt 378，5 函数，其余零改动）
- `claim_store.skip_openids`：只跳过 `done/hit/manual`；`skipped/renewing/waiting/invalid` 不再整批跳过（供 collect 回传元数据）；6h 冷却到期回炉 ≤30 逻辑保留。
- `collect._on_collect`：先解析设备号/最后聊天时间；已存在非 pending/failed 客户只做受保护元数据更新（SQL CASE：昵称/设备非空才写、last_chat_ms 只增不减、设备从空变有重置 `last_live_check_at=0`），不改 status 不入队；pending/failed/新客户流程不变。
- `verdict._seed_pending_stars`：实时查单 `status IN ('renewing','waiting','invalid','skipped')` + 排除空设备；排序优先 `last_chat_ms > last_processed_at*1000+5000`（判定后又有新消息）再按 `last_live_check_at ASC` 公平轮转；LIMIT 8→10；修正多命中后内层 `break` 误用全局 `live_hit` 跳过后续多设备查询；v18/v22 回炉时间戳 `stamp=max(now, 旧 last_processed_at+1)`。
- `claim_store.set_customer_status`：processed 时 `stamp=max(now, 旧 last_processed_at+1)`（压过回炉 pending，防云 LWW 盖回；不造 +3600 未来戳）。
- `claim_store.apply_cloud_state`：客户合并比较 `<` 改为 `<=`（只允许云端严格更新覆盖；设备缓存 checked_at 的 `<` 保持原样）。

### 4. 门禁与实测
- `patch_378_pyrt.py`：3 模块重建回读通过；基线 sem_eq 证明；`tests/test_pyrt_378_new_order_reconcile.py` 7 组（skip_openids、_on_collect 元数据、实时查单优先/回炉/排除、多命中不早停、核心零回退、set_customer_status 单调、apply_cloud_state 比较）全过；370/371/373/374/375/376/378 全套门禁通过；`D:/py312/python.exe verify_final.py` **44/44**。
- 部署（00:19 首版、00:29 含云 LWW 最终版）：备份 `claim_automation.bak-before-378-20261228_001938.sqlite`、`claim_automation.bak-before-378-20261228_002912.sqlite`；恢复 `__arAutoState='working'` 主轮自续（run_20261228_002012 起）。
- **三客户实跑结果（全部提交成功）**：
  - `M82100577`：00:20:13 实时查单回炉（skipped + 新单）→ 00:21:16 提交 `MH27122707122170737`，00:21:24 `done/eligible_guided`；
  - `M82121476`：00:21:47 批次回炉 → 00:22:49 提交 `MH27122706233370040`，00:23:09 `done/eligible_guided`；
  - `9720454338`：00:21:24 collect 刷新出昵称/设备号 `9720454338` → 00:31:41 实时查单回炉 → 00:32:49 证据入库 → 00:32:50 提交 `MH27122706305070116`，`done/eligible_guided`。
  - 00:34 状态 `today_registered=17`（auto 15 / leak 2），`manual=0`，outbox=0。
- 清理首版未来时间戳残留（00:33）：备份后把 14 个 `last_processed_at>now` 行归一化为最新 `auto_run_items.updated_at`，其中 8 个 pending（最新 item 已 done）修正为 `done`，并各写 1 条 customer outbox 推云，outbox 归零、`last_processed_at>now` 归零；三客户最终 `done`。

### 5. 发布产物
- pyrt 378：`D:/upgrade_343/out/zhima-pyrt-378.exe`，3,585,912 B，md5 `55f21fc07cb8c4285b580c73bec7b4e9`。
- 安装器：`D:/2026-12-04-23-31-49/dist/客服小助手-改造版安装器.exe`，180,363,029 B，md5 `e55f1b061f81d89c0702befad9995aa8`，sha256 `4692a9da7a615028fbdcc9d8a7d7c43fbd2a5d82f8dd1fbf6b36a59c58ee662a`；payload 内 pyrt=378、VERSION=1.1.378；`installer_main.py` 单一 1.1.378 同步块（无 1.1.377/374 残留）。
- 热更站：`D:/2026-12-01-23-48-01/release-site` 生成 `zhima-pyrt-1.1.378.zip`（md5 `5d00818762f71fbe694586fd5512896b`）、`zhima-bundle-1.1.378.zip`（md5 `6467a47efcbbb0a92a99bca9182c68c0`，沿用 automation377+plugin377），`zhima-hotpatch.json`=1.1.378，已通过 `workbuddy_sites_deploy` 发布；远端 `zhima-hotpatch.json?sharecode=...` 实测 `version=1.1.378`，`zhima-pyrt-1.1.378.zip` 200 可下载。
- GitHub：`main` 推送与 Release `v1.1.378` 由 `push_main_and_release_378.py` 完成并下载复核 sha256。

'''
edit_file(p_sum, [
    ('> 最后更新：2026-12-27 06:21（GMT+8）\n> 当前版本：**1.1.377**（官方客服小助手 3.4.3 基线 + 业绩自动化改造补丁）',
     '> 最后更新：2026-12-28 00:45（GMT+8）\n> 当前版本：**1.1.378**（官方客服小助手 3.4.3 基线 + 业绩自动化改造补丁）'),
    ('### 4.4 十二-24/25 运行事件（非版本，但必须记录）', row378),
    ('- **尾量补漏看门狗保护（1.1.377）**：',
     '- **判定后新单回炉与云 LWW（1.1.378）**：`skipped` 必须纳入实时查单回炉；星标行昵称/设备号/最后聊天时间必须每轮（受保护）回写库，否则 `no_device_no` 与「判定后新活跃」永远看不见；回炉与终态 `last_processed_at` 一律 `max(now, 旧+1)`，**禁止用 now+3600 未来时间戳**（会被云端 LWW 反杀已提交终态）；`apply_cloud_state` 客户合并只接受云端严格更新（`<=` 跳过），等值旧云快照不得覆盖本地元数据。\n- **尾量补漏看门狗保护（1.1.377）**：'),
])
s = open(p_sum, encoding='utf-8').read()
assert '## 1.1.378 判定后新单回炉与云 LWW 时间戳修复实录' not in s
open(p_sum, 'w', encoding='utf-8', newline='\n').write(s.rstrip('\n') + '\n\n---\n\n' + sec378)
print('appended 1.1.378 section to 项目总结.md')

p_rule = r'D:/2026-12-04-23-31-49/项目规则与踩坑.md'
rule378 = '''

## 2026-12-28 1.1.378 新增铁律（判定后新单回炉全状态覆盖 / 星标行元数据回写 / 回炉时间戳禁未来 / 云 LWW 严格比较）

1. **★判定后新单回炉必须覆盖 `skipped` 且以「判定后新活跃」优先**：`skipped`（already_registered / no_device_no 等）不是不可翻案的终态——客户判定后再下新单（`paidAt > last_processed_at + 5s`）必须回炉 pending。实时查单 SQL 状态白名单为 `renewing/waiting/invalid/skipped`，排除空 `device_nos`；排序先按 `last_chat_ms > last_processed_at*1000+5000`（判定后又有新消息）再按 `last_live_check_at ASC` 公平轮转；每轮额度 10；内层多命中用行级 `_hit_r` 标志，禁止用全局 `live_hit` 当 break 条件（会误跳后续客户多设备查询）。
2. **★星标行元数据必须回写库，不能只收新客户**：`skip_openids` 只跳过真终态 `done/hit/manual`（`skipped/renewing/waiting/invalid` 不整批跳过，让 collect 返回页面最新行）；`_on_collect` 对已存在非 pending/failed 客户仅做受保护元数据更新（昵称/设备号非空才写、`last_chat_ms` 只增不减、`device_nos` 从空变有把 `last_live_check_at` 重置 0 立即可查），**不改 status、不入队**。`9720454338` 因昵称后补出设备号才被实时查单抓到；该列/字段刷新后云拉取不得覆盖（见第 4 条）。
3. **★禁止用 `now+3600` 未来 `last_processed_at` 做回炉防云覆盖**：回炉/冻结类写库一律 `stamp=max(now, 旧 last_processed_at+1)`；`claim_store.set_customer_status` processed 时同样取 `max(now, 旧+1)`，保证落终态（done/skipped/…）时间戳压过回炉 pending，不被云端 LWW 盖回。实测首版 00:20–00:25 用 +3600 导致 8 个已提交客户被云拉回 pending 并产生 1 次 `registered_double`；改后即刻稳定。
4. **★`apply_cloud_state` 客户合并只接受云端「严格更新」**：比较从 `<` 改为 `<=`（即 `incoming <= existing.last_processed_at` 跳过）；等值旧云快照不得覆盖本地刷新后的 nickname/device_nos；设备缓存 `auto_device_queries.checked_at` 的 `<` 比较保持不变。改 `apply_cloud_state` 这类超大函数允许只改单个 `COMPARE_OP` oparg（`<`=2 → `<=`=26）但必须断言目标比较唯一、其它比较位点数量不变、co_names/co_varnames/co_consts 完全一致。
5. **★pyrt 失败排查先看云 LWW 与元数据新鲜度**：客户状态「刚提交又被拉回 pending」先查 `last_processed_at` 是否出现未来值/等值云覆盖；`skipped/no_device_no` 先查页面昵称是否已补出设备号、本地 `device_nos` 是否过旧；本次清理 14 个未来戳行按最新 `auto_run_items.updated_at` 归一化并补写 outbox（备份 `claim_automation.bak-before-378-cleanup-20261228_003326.sqlite` 同目录），最终 0 行未来戳、outbox 0。
'''
edit_file(p_rule, [
    ('> 当前版本：**1.1.377（官方 3.4.3 基线 + 全量改造补丁）**', '> 当前版本：**1.1.378（官方 3.4.3 基线 + 全量改造补丁）**'),
])
s = open(p_rule, encoding='utf-8').read()
assert '1.1.378 新增铁律' not in s
open(p_rule, 'w', encoding='utf-8', newline='\n').write(s.rstrip('\n') + '\n' + rule378)
print('appended 1.1.378 rules')

edit_file(r'D:/2026-12-04-23-31-49/README.md', [
    ('当前版本：**1.1.377** · 基线：官方 3.4.3 + 全量改造补丁', '当前版本：**1.1.378** · 基线：官方 3.4.3 + 全量改造补丁'),
    ('- 最新版安装器（180,361,897 字节）：[zhima-assistant-mod-setup-1.1.377.exe](https://github.com/Acolasiap/performance-automation/releases/download/v1.1.377/zhima-assistant-mod-setup-1.1.377.exe)\n- 或进入 [Releases](https://github.com/Acolasiap/performance-automation/releases/tag/v1.1.377) 下载',
     '- 最新版安装器（180,363,029 字节）：[zhima-assistant-mod-setup-1.1.378.exe](https://github.com/Acolasiap/performance-automation/releases/download/v1.1.378/zhima-assistant-mod-setup-1.1.378.exe)\n- 或进入 [Releases](https://github.com/Acolasiap/performance-automation/releases/tag/v1.1.378) 下载'),
    ('- pyrt md5：`d22fa75e9953f23f587b78fd5b1a093c`（沿用 1.1.376）\n- automation.bundle.js md5：`8541153107f1777b628a0ae400bc838e`\n- plugin.bundle.js md5：`d06447555a75520538b4d2cf31d72308`\n- app.asar md5：`749ff7b6f47ae13ccace7719b8fd47f6`\n- 安装器 md5：`175b30d87d26191e6d5f0222ebe6bddd`',
     '- pyrt md5：`55f21fc07cb8c4285b580c73bec7b4e9`\n- automation.bundle.js md5：`8541153107f1777b628a0ae400bc838e`（沿用 1.1.377）\n- plugin.bundle.js md5：`d06447555a75520538b4d2cf31d72308`（沿用 1.1.377）\n- app.asar md5：`749ff7b6f47ae13ccace7719b8fd47f6`（未改）\n- 安装器 md5：`e55f1b061f81d89c0702befad9995aa8`'),
])

p_h = r'D:/2026-12-04-23-31-49/交接总结-20261223.md'
add_h = '''

---

## 2026-12-28 1.1.378 补充交接（判定后新单回炉 + 云 LWW 时间戳修复）

- **问题**：3 个标星客户（`M82100577`/`9720454338`/`M82121476`）当日新单已下、付款晚于上次判定，但显示 0 登记。根因：`skipped` 不在实时查单白名单；`skip_openids` 整批跳过 skipped/冷却态 + `_on_collect` 不刷已存在客户元数据（昵称/设备号/最后聊天时间不回库）；实时查单 8/轮在 2282+ 池子里轮不到；回炉 `now+3600` 未来戳被云端 LWW 反杀终态（并导致 1 次 `registered_double`）、等值云快照冲掉本地元数据。
- **1.1.378**（pyrt 378，5 函数；md5 `55f21fc07cb8c4285b580c73bec7b4e9`；`patch_378_pyrt.py`、`deploy_local_378.py`、`pack_installer_378.py`、`tests/test_pyrt_378_new_order_reconcile.py` 7 组、`upd_docs_378.py`、`push_main_and_release_378.py`）：`skip_openids` 仅跳 done/hit/manual；`_on_collect` 受保护刷新元数据；`_seed_pending_stars` 回炉加 skipped + 新活跃优先 + 8→10 + 修多命中 break + 两处回炉时间戳 `max(now,旧+1)`；`set_customer_status` 终态 `max(now,旧+1)`；`apply_cloud_state` `<`→`<=`。
- **验证**：`D:/py312/python.exe verify_final.py` **44/44**（golden=21, goto=7, 374=11, 375=3, 376=6, 378=7）；本机 00:19/00:29 部署后恢复 working，3 客户全部自动回炉并登记成功：`M82100577` `MH27122707122170737`（69 元，00:21:16）、`M82121476` `MH27122706233370040`（109 元，00:22:49）、`9720454338` `MH27122706305070116`（49 元，00:32:50），`today_registered=17`（auto 15/leak 2）；清理 14 个未来戳残留行（8 个 pending→done + 归一化时间 + outbox 推云，outbox=0、future=0）。
- **发布**：安装器 180,363,029 B，md5 `e55f1b061f81d89c0702befad9995aa8`，sha256 `4692a9da7a615028fbdcc9d8a7d7c43fbd2a5d82f8dd1fbf6b36a59c58ee662a`；热更站已发布 **1.1.378**（远端清单与 zip 可访问，`release-site` 两个 378 zip + 本地清单）；GitHub `main` 与 Release `v1.1.378` 已推。
- **注意**：`apply_cloud_state` 的 `<=` 补丁是单 `COMPARE_OP` 字节替换（校验了唯一性/其它比较数量/常量），后续再改该函数建议优先拿到完整源码快照后整函数等价重建；云拉取在 00:30 后一度返回「客户 0」（无 last_error），本地与 outbox 均正常，已用 44 条 outbox 推齐当前状态。
'''
s = open(p_h, encoding='utf-8').read()
assert '1.1.378 补充交接' not in s
open(p_h, 'w', encoding='utf-8', newline='\n').write(s.rstrip('\n') + '\n' + add_h)
print('appended handoff 1.1.378')

state_txt = '''# STATE.md — 当前状态速记（每次版本变更后覆写）

- 更新时间：2026-12-28 01:05（GMT+8）
- 当前版本：**1.1.378**（1.1.378 pyrt + 1.1.377 automation/plugin）
- pyrt md5：`55f21fc07cb8c4285b580c73bec7b4e9`（3,585,912 B）
- automation.bundle.js md5：`8541153107f1777b628a0ae400bc838e`（1.1.377）
- plugin.bundle.js md5：`d06447555a75520538b4d2cf31d72308`（1.1.377）
- app.asar md5：`749ff7b6f47ae13ccace7719b8fd47f6`（未改）
- 安装器：`zhima-assistant-mod-setup-1.1.378.exe`（180,363,029 B，md5 `e55f1b061f81d89c0702befad9995aa8`，sha256 `4692a9da7a615028fbdcc9d8a7d7c43fbd2a5d82f8dd1fbf6b36a59c58ee662a`），GitHub Release `v1.1.378`
- 本机：已部署 1.1.378（pyrt 替换 + automation377/plugin377），`D:/py312/python.exe verify_final.py` = **44/44**（golden=21,goto=7,374=11,375=3,376=6,378=7）
- 本机运行态：`__arAutoState='working'` 主轮自续（00:20 起每 45–90s 一批）；2026-12-28 00:34 `today_registered=17`（auto 15 / leak 2）；`manual=0`、outbox=0、`last_processed_at>now` 0 行
- 1.1.378 实跑（3 个用户标星客户全部提交成功）：`M82100577`→`MH27122707122170737`(69 元, 00:21:16)；`M82121476`→`MH27122706233370040`(109 元, 00:22:49)；`9720454338`→`MH27122706305070116`(49 元, 00:32:50)
- 1.1.378 规则：`skipped` 纳入实时查单回炉；collect 回写星标行昵称/设备号/最后聊天时间（不改状态）；实时查单优先「判定后新活跃」再公平轮转（10/轮，含空设备排除）；回炉与终态时间戳 `max(now,旧+1)` 禁止 now+3600 未来戳；`apply_cloud_state` 客户合并 `<`→`<=`
- 热更站：已通过 `workbuddy_sites_deploy` 发布并核验远端 `zhima-hotpatch.json` = **1.1.378**（`release-site` 含 `zhima-pyrt-1.1.378.zip`/`zhima-bundle-1.1.378.zip`/清单）
'''
open(r'D:/2026-12-04-23-31-49/STATE.md', 'w', encoding='utf-8', newline='\n').write(state_txt)

mem_dir = r'D:/2026-12-04-23-31-49/.workbuddy/memory'
entry = '''
## 2026-12-28 00:10–00:45 1.1.378 判定后新单回炉与云 LWW 修复

- 用户报 3 个标星客户（M82100577/9720454338/M82121476）有今日新单但没登记；根因：skipped 不在实时查单池、collect 不回写星标行元数据（skip_openids 整批跳过 + _on_collect continue）、实时查单 8/轮在 3800+ 池子里轮不到、回炉 now+3600 未来戳被云 LWW 反杀终态且等值云快照覆盖元数据。
- pyrt 378 改 5 函数：skip_openids（仅跳 done/hit/manual，6h 回炉保留）、_on_collect（受保护刷 nickname/device_nos/last_chat_ms，设备从空变有重置 last_live_check_at=0）、_seed_pending_stars（含 skipped/去空设备/新活跃优先/10 轮/修多命中 break/两处回炉 stamp=max(now,旧+1)）、set_customer_status（终态 max(now,旧+1)）、apply_cloud_state（客户合并 <→<=）。pyrt md5 55f21fc07cb8c4285b580c73bec7b4e9。
- 门禁：tests/test_pyrt_378_new_order_reconcile.py 7 组 + 既有 370/371/373/374/375/376 全过；verify_final.py 44/44。
- 本机 00:19/00:29 两次部署（第二次含云 LWW 修复），恢复 working；三客户全部自动回炉并提交成功：M82100577 MH27122707122170737(69, 00:21:16)、M82121476 MH27122706233370040(109, 00:22:49)、9720454338 MH27122706305070116(49, 00:32:50)；00:34 today_registered=17(auto15/leak2)。
- 清理 14 个未来时间戳残留（8 个 pending→done + 归一化到最新 item 时间 + 14 条 outbox 推云，outbox=0/future=0）；备份 claim_automation.bak-before-378-cleanup-20261228_003326.sqlite。
- 发布：安装器 180,363,029 B md5 e55f1b061f81d89c0702befad9995aa8 sha256 4692a9da7a615028fbdcc9d8a7d7c43fbd2a5d82f8dd1fbf6b36a59c58ee662a；热更站已发布并核验远端 1.1.378；GitHub main + Release v1.1.378。
'''
with open(mem_dir + r'/2026-12-28.md', 'a', encoding='utf-8', newline='\n') as f:
    f.write(entry)

dec = {
    'ts': '2026-12-28T00:45:00+08:00',
    'actor': 'workbuddy',
    'version': '1.1.378',
    'decision': '判定后新单回炉补齐 skipped + 星标行元数据回写 + 新活跃优先轮转；回炉/终态时间戳 max(now,旧+1) 禁 now+3600；apply_cloud_state 客户合并严格 <=。',
    'reason': '3 个标星客户当日新单在判定后出现未提交：skipped 无回炉入口、元数据不回库、实时查单 8/轮轮不到；并修复回炉未来戳被云 LWW 反杀终态与等值云快照覆盖元数据。',
    'evidence': ['D:/upgrade_343/patch_378_pyrt.py', 'D:/2026-12-04-23-31-49/tests/test_pyrt_378_new_order_reconcile.py (7 groups)', 'D:/2026-12-04-23-31-49/verify_final.py 44/44', 'D:/upgrade_343/out/zhima-pyrt-378.exe md5 55f21fc07cb8c4285b580c73bec7b4e9', 'installer md5 e55f1b061f81d89c0702befad9995aa8 sha256 4692a9da7a615028fbdcc9d8a7d7c43fbd2a5d82f8dd1fbf6b36a59c58ee662a', 'real run: M82100577 MH27122707122170737; M82121476 MH27122706233370040; 9720454338 MH27122706305070116 all registered'],
    'supersedes': '回炉 last_processed_at=now+3600 与云端 LWV 等值覆盖（v18/v20/v21）',
}
with open(mem_dir + r'/decisions.jsonl', 'a', encoding='utf-8', newline='\n') as f:
    f.write(_json.dumps(dec, ensure_ascii=False) + '\n')
print('memory + decisions done')
