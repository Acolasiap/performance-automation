# 业绩捡单自动化（改造版）

当前版本：**1.1.379** · 基线：官方 3.4.3 + 全量改造补丁

## 安装器下载

- 最新版安装器（180,363,973 字节）：[zhima-assistant-mod-setup-1.1.379.exe](https://github.com/Acolasiap/performance-automation/releases/download/v1.1.379/zhima-assistant-mod-setup-1.1.379.exe)
- 或进入 [Releases](https://github.com/Acolasiap/performance-automation/releases/tag/v1.1.379) 下载

> 安装器超过 GitHub 单文件 100MB 限制，以 Release 附件形式发布，不在仓库树内。

## 当前状态

- pyrt md5：`26bde5ad561146e8ae8820c8e017e0f0`
- automation.bundle.js md5：`8541153107f1777b628a0ae400bc838e`（沿用 1.1.377）
- plugin.bundle.js md5：`d06447555a75520538b4d2cf31d72308`（沿用 1.1.377）
- app.asar md5：`749ff7b6f47ae13ccace7719b8fd47f6`（未改）
- 安装器 md5：`c8e810fe0264facd41d675b01a13bb6c`

## 目录结构

| 路径 | 内容 |
|---|---|
| `src/patches/` | 全部 exe 字节码补丁、热更部署脚本、诊断工具 |
| `src/asar/` | Electron 3.4.3 asar 源码（build/lib、modules、shell、package.json） |
| `src/installer/` | 安装器源码 `installer_main.py` 与 PyInstaller spec |
| `legacy/python-base/` | 旧版 Python 基线源码（1.1.126 起） |
| `docs/` | 交接总结、项目规则与踩坑、程序包说明等 |
| `项目总结.md` / `更新规范.md` | 版本总账与每次更新必须执行的规范 |
| `VERSION` | 当前版本号 |

## 阅读顺序

1. [项目总结.md](./项目总结.md) —— 唯一总账（系统架构、提交规则与铁律、踩坑清单、1.1.126–1.1.367 版本全表、运行事件、数据快照）
2. [更新规范.md](./更新规范.md) —— 贡献与发布规则：**任何改动完成后，必须更新 `项目总结.md` 并提交到本仓库，才算完成**

## 关键文档

- [docs/交接总结-20261223.md](docs/交接总结-20261223.md) — 详细改动与验证记录
- [docs/项目规则与踩坑.md](docs/项目规则与踩坑.md) — 提交业绩规则与铁律

## 热更配置（脱敏）

公开仓库不保存热更站点域名与分享码。`src/asar/build/lib/hotpatch.js` 中的 `REMOTE_BASE` / `REMOTE_SHARECODE` 以及文档中的发布站地址均以 `<RELEASE_HOST>` / `<SHARECODE>` 占位；实际部署时从本机私有配置填入。

> 仓库内不存放：登录 token、api_token.json、claim_automation.sqlite、账号密码、热更分享码、可执行安装包（仅记录 md5 与版本说明，安装包见 Releases）。
