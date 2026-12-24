# -*- coding: utf-8 -*-
"""客服小助手启动器：带 CDP 9222 参数启动，供业绩自动化/捡漏使用。

不修改桌面原快捷方式；本 exe 独立运行。
查找顺序：环境变量 KEFU_EXE > AppData/Local/Programs 下 glob 匹配。
"""
import os
import sys
import glob
import socket
import subprocess


def find_kefu_exe():
    env = os.environ.get("KEFU_EXE", "").strip().strip('"')
    if env and os.path.isfile(env):
        return env
    try:
        base = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs")
    except Exception:
        base = ""
    if base:
        patterns = [
            os.path.join(base, "*419c1*", "**", "zhima-desktop", "客服小助手.exe"),
            os.path.join(base, "**", "zhima-desktop", "客服小助手.exe"),
        ]
        for pat in patterns:
            hits = glob.glob(pat, recursive=True)
            if hits:
                return sorted(hits)[0]
    return None


def port_in_use(port=9222):
    s = socket.socket()
    s.settimeout(0.3)
    try:
        return s.connect_ex(("127.0.0.1", port)) == 0
    finally:
        s.close()


def main():
    exe = find_kefu_exe()
    if not exe:
        print("未找到客服小助手.exe，请设置环境变量 KEFU_EXE 指向它")
        return 1
    if port_in_use(9222):
        print("客服小助手已在运行（9222 已监听），无需重复启动")
        return 0
    args = [exe, "--remote-debugging-port=9222", "--remote-allow-origins=*"]
    subprocess.Popen(args, cwd=os.path.dirname(exe),
                     creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP)
    print("已启动：" + exe)
    return 0


if __name__ == "__main__":
    sys.exit(main())
