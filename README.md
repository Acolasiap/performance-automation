# 业绩捡单自动化（改造版）

当前版本：**1.1.352** · 基线：官方 3.4.3 + 全量改造补丁

## 安装器下载

- 最新版安装器（180,081,265 字节）：[zhima-assistant-mod-setup-1.1.352.exe](https://github.com/Acolasiap/performance-automation/releases/latest/download/zhima-assistant-mod-setup-1.1.352.exe)
- 或进入 [Releases](https://github.com/Acolasiap/performance-automation/releases/tag/v1.1.352) 下载

> 安装器超过 GitHub 单文件 100MB 限制，以 Release 附件形式发布，不在仓库树内。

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

## 关键文档

- [项目总结.md](项目总结.md) — 版本时间线、工具链、踩坑、快照
- [更新规范.md](更新规范.md) — 每次改代码后必须同步的事项
- [docs/交接总结-20261223.md](docs/交接总结-20261223.md) — 详细改动与验证记录
- [docs/项目规则与踩坑.md](docs/项目规则与踩坑.md) — 提交业绩规则与铁律

## 发布站 / 热更

- 发布站：`https://neijuan-center-release.app.workbuddy.host/?sharecode=3VEEOX5RPT`
- 分机装一次安装器后，重启自动拉取 `zhima-hotpatch.json` + bundle/pyrt zip 热更
