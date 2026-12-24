# 离线测试套件

本套件不连接真实后端、不读写生产 exe / 数据库 / 热更目录，可安全离线运行。

## 运行

```bash
cd D:/2026-12-04-23-31-49
D:/py312/python.exe -m unittest discover -s tests -p "test_*.py" -v
node --test tests/node/*.test.js
```

## 覆盖

| 文件 | 范围 |
|---|---|
| `test_pyrt_patch_core.py` | `pyrt_patch_core` 纯函数：MEI/PYZ 解析、fail-closed 校验、code object 查找/替换、exe 重建保序 |
| `test_business_rules.py` | 项目铁律 golden cases：提交双闸门、负向设备不缓存、available TTL≤10min、6h 冷却、openid 冲突禁兜底、复合客户名包含匹配、`patch_io` 环境变量与 flags |
| `node/hotpatch.test.js` | `hotpatch.js`：版本比较、findSub、no-source / up-to-date、诊断字段（vm stub electron，无网络） |
| `node/proxy_pure.test.js` | `proxy.js`：panelBoxExpression、measurePanel、execTimeoutMs、resolveShellTarget、forwardHeaders、withTimeout（vm stub electron，无代理） |

## 补丁脚本测试友好化

- `patch_io.py`：`env_path(name, default)` 读取 `KFP_<NAME>` 环境变量覆盖默认路径；`write_output` 支持 `--dry-run` / `--check` / `KFP_DRY_RUN=1`，不写生产文件。
- `pyrt_patch_core.py`：统一 `parse_exe` / `find_code` / `replace_code` / `extract_func` / `compile_func` 及 PYZ 读写重建。
- `fixtures/fake_pyz.py`：生成最小 MEI/PYZ 假 exe，单测不读真实生产 exe。

示例（只校验不写出）：

```bash
D:/py312/python.exe patch_v21_live_fix.py --dry-run
KFP_OUT=D:/tmp/test.exe KFP_DRY_RUN=1 D:/py312/python.exe patch_custom_v5.py
```
