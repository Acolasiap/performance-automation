#!/usr/bin/env python3
"""从本机已登录的 Edge/Chrome 中提取客服系统 Cookie（仅目标域名，不上传）。

用法：
    .venv/Scripts/python.exe python/scripts/extract_browser_cookie.py
    .venv/Scripts/python.exe python/scripts/extract_browser_cookie.py --diagnose
    .venv/Scripts/python.exe python/scripts/extract_browser_cookie.py --launch

默认读取 Edge/Chrome 现有 profile 的 cookie 数据库并用 Windows DPAPI + AES-GCM 解密，
把目标域名的 Cookie 头写入 reports/im_cookie.txt，同时更新 .env 的 IM_COOKIE。
--launch 会启动一个带调试端口的独立浏览器实例，用户登录后按回车，脚本通过 CDP 读取 cookie
（适合浏览器启用了 App-Bound Encryption、数据库无法解密的情况）。

安全约束：
  - 只读取 TARGET_DOMAINS 中列出的域名，绝不全量导出浏览器 cookie；
  - 默认不在终端打印 cookie 明文，只有显式 --show 才打印；
  - 不联网、不上传，所有结果只写本地文件。
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import ctypes
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import time
import urllib.request
from ctypes import wintypes
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[2]
RESULT_FILE = PROJECT_ROOT / "reports" / "im_cookie.txt"
META_FILE = PROJECT_ROOT / "reports" / "im_cookie_meta.json"
ENV_FILE = PROJECT_ROOT / ".env"

TARGET_DOMAINS = (
    "imapi10.xiaokefu.com.cn",
    ".xiaokefu.com.cn",
    "xiaokefu.com.cn",
    "kf.zhimakf.com",
    ".zhimakf.com",
    "zhimakf.com",
)


class DATA_BLOB(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.c_void_p)]


_crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_crypt32.CryptUnprotectData.argtypes = [
    ctypes.POINTER(DATA_BLOB), ctypes.POINTER(DATA_BLOB), ctypes.POINTER(DATA_BLOB),
    ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(DATA_BLOB),
]
_crypt32.CryptUnprotectData.restype = wintypes.BOOL
_kernel32.LocalFree.argtypes = [ctypes.c_void_p]
_kernel32.LocalFree.restype = ctypes.c_void_p
_kernel32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
_kernel32.CreateFileW.restype = wintypes.HANDLE
_kernel32.ReadFile.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
_kernel32.ReadFile.restype = wintypes.BOOL
_kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
_kernel32.CloseHandle.restype = wintypes.BOOL


def force_copy(src: Path, dst: Path) -> None:
    """用宽松共享模式复制被浏览器占用的 cookie 数据库。"""
    GENERIC_READ = 0x80000000
    share = 0x00000001 | 0x00000002 | 0x00000004  # READ | WRITE | DELETE
    OPEN_EXISTING = 3
    handle = _kernel32.CreateFileW(str(src), GENERIC_READ, share, None, OPEN_EXISTING, 0, None)
    if handle in (None, -1, 0xFFFFFFFFFFFFFFFF):
        raise OSError(f"CreateFileW 失败，错误码 {ctypes.get_last_error()}")
    try:
        with open(dst, "wb") as out:
            while True:
                buf = ctypes.create_string_buffer(1024 * 1024)
                read = wintypes.DWORD()
                if not _kernel32.ReadFile(handle, buf, len(buf), ctypes.byref(read), None):
                    raise OSError(f"ReadFile 失败，错误码 {ctypes.get_last_error()}")
                if read.value == 0:
                    break
                out.write(buf.raw[: read.value])
    finally:
        _kernel32.CloseHandle(handle)


def dpapi_unprotect(data: bytes) -> bytes:
    buf = ctypes.create_string_buffer(data)
    src = DATA_BLOB(len(data), ctypes.cast(buf, ctypes.c_void_p))
    dst = DATA_BLOB()
    if not _crypt32.CryptUnprotectData(ctypes.byref(src), None, None, None, None, 0, ctypes.byref(dst)):
        raise OSError(f"DPAPI 解密失败，错误码 {ctypes.get_last_error()}")
    try:
        return ctypes.string_at(dst.pbData, dst.cbData)
    finally:
        if dst.pbData:
            _kernel32.LocalFree(dst.pbData)


def get_aes_key(user_data: Path) -> bytes | None:
    state_path = user_data / "Local State"
    if not state_path.exists():
        return None
    state = json.loads(state_path.read_text(encoding="utf-8"))
    enc_key_b64 = (state.get("os_crypt") or {}).get("encrypted_key")
    if not enc_key_b64:
        return None
    raw = base64.b64decode(enc_key_b64)
    if raw[:5] == b"DPAPI":
        return dpapi_unprotect(raw[5:])
    return raw


def decrypt_value(raw: bytes, aes_key: bytes | None) -> str:
    if raw.startswith((b"v10", b"v20")):
        if aes_key is None:
            raise OSError("缺少 AES 密钥")
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        nonce, blob, tag = raw[3:15], raw[15:-16], raw[-16:]
        return AESGCM(aes_key).decrypt(nonce, blob + tag, None).decode("utf-8", "replace")
    return dpapi_unprotect(raw).decode("utf-8", "replace")


def browser_candidates(browser: str) -> list[tuple[str, Path]]:
    local = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    mapping = {
        "edge": [("Edge", local / "Microsoft" / "Edge" / "User Data")],
        "chrome": [("Chrome", local / "Google" / "Chrome" / "User Data")],
    }
    if browser == "auto":
        order = mapping["edge"] + mapping["chrome"]
    else:
        order = mapping[browser]
    return [(name, root) for name, root in order if root.exists()]


def find_cookie_db(user_data: Path, profile: str) -> Path | None:
    for rel in (f"{profile}/Network/Cookies", f"{profile}/Cookies"):
        p = user_data / rel
        if p.exists():
            return p
    return None


def host_match(host: str) -> int:
    """优先级：精确 API 域名 > 主域 > 其他。数值越大优先级越高。"""
    h = host.lstrip(".").lower()
    if h == "imapi10.xiaokefu.com.cn":
        return 100
    if h.endswith(".xiaokefu.com.cn"):
        return 80
    if h.endswith(".zhimakf.com"):
        return 60
    return 0


def build_header(cookies: list[dict[str, Any]]) -> str:
    """同名 cookie 去重，保留优先级最高/路径最长/最新的一个。"""
    best: dict[str, tuple[tuple[int, int, int], str]] = {}
    for c in cookies:
        if not c.get("name") or c.get("value") is None:
            continue
        rank = (host_match(c["host"]), len(c.get("path") or ""), int(c.get("created") or 0))
        if c["name"] not in best or rank > best[c["name"]][0]:
            best[c["name"]] = (rank, str(c["value"]))
    return "; ".join(f"{name}={value}" for name, (_, value) in sorted(best.items()))


def read_from_database(browser: str, profile: str, diagnose: bool) -> tuple[list[dict[str, Any]], str]:
    errors: list[str] = []
    for name, user_data in browser_candidates(browser):
        db_path = find_cookie_db(user_data, profile)
        if not db_path:
            errors.append(f"{name}: 未找到 cookie 数据库（profile={profile}）")
            continue
        try:
            aes_key = get_aes_key(user_data)
            with tempfile.TemporaryDirectory(prefix="wb-cookie-") as td:
                copied = Path(td) / "Cookies.db"
                force_copy(db_path, copied)
                con = sqlite3.connect(f"file:{copied}?immutable=1", uri=True)
                con.row_factory = sqlite3.Row
                rows = con.execute(
                    "SELECT host_key, name, encrypted_value, path, creation_utc, expires_utc, is_secure "
                    "FROM cookies WHERE host_key LIKE '%xiaokefu.com.cn%' "
                    "OR host_key LIKE '%zhimakf.com%' ORDER BY host_key, name"
                ).fetchall()
                con.close()
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{name}: 读取数据库失败 {exc}")
            continue

        if diagnose:
            prefixes: dict[str, int] = {}
            for r in rows:
                prefix = bytes(r["encrypted_value"][:3]).decode("ascii", "replace")
                prefixes[prefix] = prefixes.get(prefix, 0) + 1
            print(f"[{name}] 命中 {len(rows)} 条 cookie，加密前缀统计: {prefixes}，AES 密钥: {'可用' if aes_key else '无'}")
            continue

        items: list[dict[str, Any]] = []
        decrypt_errors = 0
        for r in rows:
            try:
                value = decrypt_value(bytes(r["encrypted_value"]), aes_key)
            except Exception:  # noqa: BLE001
                decrypt_errors += 1
                continue
            items.append({
                "browser": name,
                "host": r["host_key"],
                "name": r["name"],
                "value": value,
                "path": r["path"],
                "created": r["creation_utc"],
                "secure": bool(r["is_secure"]),
            })
        if items:
            return items, name
        if decrypt_errors:
            errors.append(f"{name}: {decrypt_errors} 条 cookie 解密失败（可能是 App-Bound Encryption，请试 --launch）")
    raise RuntimeError("; ".join(errors) if errors else "未找到目标域名的 cookie")


async def read_from_cdp(login_url: str, port: int, wait_seconds: int) -> tuple[list[dict[str, Any]], str, str | None]:
    """登录后自动提取：优先抓前端实际发往 xiaokefu 域名的 Cookie 请求头。"""
    import urllib.parse
    import websockets

    print(f"\n已启动独立浏览器实例，请在窗口中登录：{login_url}")
    print(f"脚本会自动检测登录态并提取 Cookie，最多等待 {wait_seconds} 秒（无需回到终端操作）。")

    deadline = time.time() + wait_seconds
    last_report = 0
    attempts = 0
    while time.time() < deadline:
        attempts += 1
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/json", timeout=2) as resp:
                targets = json.loads(resp.read().decode("utf-8", "replace"))
        except Exception:  # noqa: BLE001
            await asyncio.sleep(1)
            continue
        ws_url = next((t.get("webSocketDebuggerUrl") for t in targets if t.get("type") == "page"), None)
        if not ws_url:
            await asyncio.sleep(1)
            continue
        try:
            async with websockets.connect(ws_url, max_size=8 * 1024 * 1024, proxy=None) as ws:
                await ws.send(json.dumps({"id": 1, "method": "Network.enable"}))
                cookie_id = 2
                while time.time() < deadline:
                    await ws.send(json.dumps({"id": cookie_id, "method": "Network.getAllCookies"}))
                    polling_until = min(time.time() + 2, deadline)
                    captured_header: str | None = None
                    xiaokefu_cookies: list[dict[str, Any]] = []
                    while time.time() < polling_until:
                        try:
                            msg = json.loads(await asyncio.wait_for(ws.recv(), timeout=1))
                        except asyncio.TimeoutError:
                            break
                        if msg.get("id") == cookie_id:
                            for c in (msg.get("result") or {}).get("cookies") or []:
                                dom = str(c.get("domain", "")).lower().lstrip(".")
                                if not dom.endswith("xiaokefu.com.cn"):
                                    continue
                                xiaokefu_cookies.append({
                                    "browser": "CDP", "host": c.get("domain"),
                                    "name": c.get("name"), "value": c.get("value", ""),
                                    "path": c.get("path", "/"),
                                    "created": int(c.get("creationDate") or 0),
                                    "secure": bool(c.get("secure")),
                                })
                        elif msg.get("method") == "Network.requestWillBeSent":
                            req = (msg.get("params") or {}).get("request") or {}
                            host = urllib.parse.urlparse(str(req.get("url", ""))).hostname or ""
                            if "xiaokefu.com.cn" in host:
                                headers = req.get("headers") or {}
                                cookie_header = headers.get("Cookie") or headers.get("cookie")
                                if cookie_header:
                                    captured_header = str(cookie_header)
                                    break
                    if captured_header:
                        print("已捕获前端发出的 xiaokefu Cookie 请求头。")
                        return [], "CDP-请求头", captured_header
                    if xiaokefu_cookies:
                        print(f"已发现 {len(xiaokefu_cookies)} 条 xiaokefu 域名 Cookie。")
                        return xiaokefu_cookies, "CDP", None
                    cookie_id += 1
                    if time.time() - last_report >= 15:
                        print(f"  等待登录…（已检测 {attempts} 次，尚未发现 xiaokefu 登录态）")
                        last_report = time.time()
        except Exception as exc:  # noqa: BLE001
            print(f"  CDP 连接中断（{exc}），重试…")
            await asyncio.sleep(2)
    raise RuntimeError("超时：未捕获到客服接口的登录态，请确认已在弹出的浏览器中登录并进入会话页")


def launch_browser_and_read(login_url: str, port: int) -> tuple[list[dict[str, Any]], str, str | None]:
    import subprocess
    exe_candidates = [
        Path(os.environ.get("PROGRAMFILES(X86)", "C:/Program Files (x86)")) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
        Path(os.environ.get("PROGRAMFILES", "C:/Program Files")) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
        Path(os.environ.get("LOCALAPPDATA", "")) / "Google" / "Chrome" / "Application" / "chrome.exe",
    ]
    exe = next((p for p in exe_candidates if p.exists()), None)
    if not exe:
        raise RuntimeError("未找到 Edge/Chrome 可执行文件")
    profile = Path(tempfile.mkdtemp(prefix="wb-im-login-"))
    subprocess.Popen([
        str(exe), f"--remote-debugging-port={port}", f"--user-data-dir={profile}",
        "--no-first-run", "--no-default-browser-check", "--disable-extensions", login_url,
    ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return asyncio.run(read_from_cdp(login_url, port, 180))


def write_results(items: list[dict[str, Any]], source: str, show: bool, raw_header: str | None = None) -> str:
    header = raw_header or build_header(items)
    if not header:
        raise RuntimeError("没有可用的 cookie，未写入文件")

    RESULT_FILE.parent.mkdir(parents=True, exist_ok=True)
    RESULT_FILE.write_text(header + "\n", encoding="utf-8")
    try:
        os.chmod(RESULT_FILE, 0o600)
    except OSError:
        pass

    meta = {
        "extracted_at": datetime.now(timezone.utc).isoformat(),
        "source": source,
        "cookie_count": len(items),
        "header_length": len(header),
        "names": sorted({c["name"] for c in items}),
        "hosts": sorted({c["host"] for c in items}),
        "note": "来自前端请求头，未逐条解密" if raw_header else "",
    }
    META_FILE.write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    if ENV_FILE.exists():
        lines = ENV_FILE.read_text(encoding="utf-8").splitlines()
        found = False
        for i, line in enumerate(lines):
            if line.startswith("IM_COOKIE="):
                lines[i] = "IM_COOKIE=" + header
                found = True
                break
        if not found:
            lines.append("IM_COOKIE=" + header)
        ENV_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")
        meta["env_updated"] = True
    else:
        meta["env_updated"] = False

    print(f"提取成功：{source}，{len(items)} 条 cookie，Cookie 头长度 {len(header)}")
    if meta["names"]:
        print(f"名称：{', '.join(meta['names'])}")
    if meta["hosts"]:
        print(f"域名：{', '.join(meta['hosts'])}")
    print(f"已写入：{RESULT_FILE} / {META_FILE}" + (" / .env IM_COOKIE" if meta.get("env_updated") else ""))
    if show:
        print("Cookie 头明文：" + header)
    else:
        print("（默认不打印明文；加 --show 可显示）")
    return header


def main() -> int:
    ap = argparse.ArgumentParser(description="从本机浏览器自动提取客服系统 Cookie（仅目标域名）")
    ap.add_argument("--browser", choices=("auto", "edge", "chrome"), default="auto")
    ap.add_argument("--profile", default="Default", help="浏览器 profile 目录名，默认 Default")
    ap.add_argument("--diagnose", action="store_true", help="只诊断加密格式，不解密、不写文件")
    ap.add_argument("--show", action="store_true", help="在终端打印 Cookie 明文（默认关闭）")
    ap.add_argument("--launch", action="store_true", help="启动独立浏览器实例，登录后用 CDP 读取 cookie")
    ap.add_argument("--login-url", default="http://kf.zhimakf.com/", help="--launch 时打开的登录页")
    ap.add_argument("--port", type=int, default=9223, help="CDP 调试端口")
    args = ap.parse_args()

    if sys.platform != "win32":
        print("本脚本仅支持 Windows", file=sys.stderr)
        return 3
    try:
        if args.launch:
            items, source, raw_header = launch_browser_and_read(args.login_url, args.port)
            if args.diagnose:
                print(f"[CDP] 命中 {len(items)} 条 cookie，请求头长度 {len(raw_header or '')}")
                return 0
            write_results(items, source, args.show, raw_header)
            return 0
        items, source = read_from_database(args.browser, args.profile, args.diagnose)
        if args.diagnose:
            return 0
        write_results(items, source, args.show)
        return 0
    except Exception as exc:  # noqa: BLE001
        print(f"失败：{exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
