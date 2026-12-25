#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
一键调用「客服小助手内置自动业绩引擎」。

用法:
    python 一键登业绩.py           # 默认 limit=20
    python 一键登业绩.py 50        # 指定 limit
    python 一键登业绩.py --check   # 只检查环境，不提交

前提:
    1. 客服小助手已打开（且已登录）
    2. 业绩程序 core 已打开（18700 端口）
    两个程序平时都开着即可，本脚本会自动完成其余步骤。
"""

import os as _self_os, sys as _self_sys
_self_dir = _self_os.path.dirname(_self_os.path.abspath(__file__))
if _self_dir not in _self_sys.path:
    _self_sys.path.insert(0, _self_dir)
import sys
import json
import time
import urllib.request
import urllib.error
from patch_io import env_path

TOKEN_FILE = env_path('TOKEN_FILE', r"C:\Users\Administrator\AppData\Local\芝麻助手\api_token.json")
STAFF = "810081292"  # 黄天胜
KEFU = "127.0.0.1:9900"   # 客服小助手内置引擎
CORE = "127.0.0.1:18700"  # 业绩程序 core（提供命令端点）

# 关闭代理，否则本机请求可能被代理拦截
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def read_token() -> str:
    try:
        with open(TOKEN_FILE, encoding="utf-8") as f:
            return json.load(f)["token"]
    except Exception as e:
        raise RuntimeError(f"读取 token 失败: {e}")


TOKEN = read_token()


def call(base, path, body=None, timeout=30):
    """调用本机 API，返回 dict。body=None 用 GET，否则 POST。"""
    url = f"http://{base}{path}"
    if body is None:
        req = urllib.request.Request(url, headers={"X-Zhima-Token": TOKEN})
    else:
        req = urllib.request.Request(
            url,
            data=json.dumps(body).encode("utf-8"),
            headers={"X-Zhima-Token": TOKEN, "Content-Type": "application/json"},
        )
    try:
        resp = OPENER.open(req, timeout=timeout)
        return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return {"ok": False, "error": f"HTTP {e.code}", "body": e.read().decode("utf-8", "replace")[:300]}
    except Exception as e:
        return {"ok": False, "error": str(e)[:200]}


def check() -> bool:
    """检查两个程序是否就绪。"""
    print("检查环境...")
    a = call(KEFU, "/proxy/claim-auto/status")
    c = call(CORE, "/api/v1/auto/perf-command?staff=probe")
    core_ok = "error" not in c and "cmd" in c
    kefu_ok = bool(a.get("ok"))
    print(f"  客服小助手引擎(9900): {'OK' if kefu_ok else '不可用 -> ' + str(a.get('error',''))}")
    print(f"  业绩程序 core(18700):  {'OK' if core_ok else '不可用（请打开业绩程序）'}")
    if kefu_ok:
        cloud = (a.get("cloud") or {})
        print(f"  云端同步: {cloud.get('enabled')} / 授权: {cloud.get('reason')}")
    return kefu_ok and core_ok


def open_perf_window():
    """通过 core 命令让客服页面内打开独立业绩弹窗（driver 就绪）。"""
    print("唤起业绩弹窗...")
    call(CORE, "/api/v1/auto/perf-command/queue",
         {"staff": STAFF, "cmd": "open_perf_window"})
    time.sleep(6)  # 等弹窗加载 + driver 注入


def run(limit: int):
    print(f"启动任务: limit={limit} 模式=register")
    r = call(KEFU, "/proxy/claim-auto/start", {"limit": limit, "mode": "register"})
    if not r.get("ok"):
        print("启动失败:", json.dumps(r, ensure_ascii=False)[:400])
        return
    run_id = r.get("run_id")
    print(f"  运行ID: {run_id}")

    last = ""
    for _ in range(180):  # 最多等 30 分钟
        time.sleep(10)
        d = call(KEFU, "/proxy/claim-auto/status?view=report")
        run = d.get("run") or {}
        st = run.get("status")
        p = run.get("progress", {})
        s = run.get("stats", {})
        line = (f"  {st:10} 处理 {p.get('handled')}/{p.get('target')} "
                f"采集{s.get('collected')} 命中{s.get('hit')} "
                f"截图{s.get('evidence')} 提交{s.get('registered')} "
                f"续费中{s.get('renewing')} 等待{s.get('waiting')}")
        if line != last:
            print(line)
            last = line
        if st in ("completed", "stopped", "failed"):
            break

    print("\n=== 最终结果 ===")
    print(json.dumps(s, ensure_ascii=False))
    idx = call(KEFU, "/proxy/claim-auto/index?page=1&page_size=100")
    print(f"\n台账总数: {idx.get('total')}，明细请打开客服小助手的「自动业绩」面板查看。")


def main():
    args = sys.argv[1:]
    if "--check" in args:
        check()
        return
    try:
        limit = int(next((a for a in args if not a.startswith("-")), 20))
    except (ValueError, StopIteration):
        limit = 20

    if not check():
        print("\n环境未就绪，请先打开对应程序。")
        return
    print()
    open_perf_window()
    print()
    run(limit)
    print("\n完成。")


if __name__ == "__main__":
    main()
