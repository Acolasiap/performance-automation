from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any


def _resolve_root() -> Path:
    """定位项目根目录。

    开发态：按文件位置回溯。
    打包态：优先 WORKBENCH_ROOT（Electron 注入，指向可热更的 code 目录），
            其次 exe 所在目录的上一级（resources/code）。
    """
    # 热更目录可能只有 python/ 和 VERSION，没有 config/.env；
    # 不能因为 WORKBENCH_ROOT 指过去就直接用它，否则连接器会退回 mock，售后永远返回 0 单。
    for key in ("WORKBENCH_ROOT", "WORKBENCH_CODE_DIR"):
        env = os.environ.get(key)
        if env:
            cand = Path(env)
            if (cand / "config").exists():
                return cand
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        for cand in (exe_dir.parent / "code", exe_dir):
            if (cand / "config").exists():
                return cand
    env = os.environ.get("WORKBENCH_ROOT") or os.environ.get("WORKBENCH_CODE_DIR")
    if env:
        return Path(env)
    return Path(__file__).resolve().parents[3]


PROJECT_ROOT = _resolve_root()
CONFIG_PATH = PROJECT_ROOT / "config" / "connectors.yaml"
ENV_PATH = PROJECT_ROOT / ".env"


def user_env_path() -> Path | None:
    """这台机器自己的凭据文件。

    打包后每台机器的售后账号不同，随包 `code/.env` 只能是兜底；
    真正生效的是用户目录那份，更新软件不会覆盖它：
      1. WORKBENCH_ENV_FILE 显式指定
      2. %APPDATA%\\own-workbench\\.env（有 data 目录时取它的上一级）
      3. %WORKBENCH_DATA_DIR% 的上一级 /.env
    """
    explicit = os.environ.get("WORKBENCH_ENV_FILE")
    if explicit:
        return Path(explicit)
    candidates: list[Path] = []
    appdata = os.environ.get("APPDATA")
    if appdata:
        candidates.append(Path(appdata) / "own-workbench" / ".env")
    data_dir = os.environ.get("WORKBENCH_DATA_DIR")
    if data_dir:
        candidates.append(Path(data_dir).parent / ".env")
    for candidate in candidates:
        if candidate.exists():
            return candidate
    return candidates[0] if candidates else None


# 实际加载过的 env 文件（按加载顺序，后者覆盖前者），排障/界面用
ENV_FILES: list[str] = []


def _load_env() -> None:
    """先读随包 env 兜底，再读本机 env 覆盖 —— 顺序反了就会把用户自己的账号盖掉。"""
    try:
        from dotenv import load_dotenv
    except ImportError:
        return
    if ENV_PATH.exists():
        try:
            load_dotenv(ENV_PATH, override=False)
            ENV_FILES.append(str(ENV_PATH))
        except Exception:
            pass
    local = user_env_path()
    if local and local.exists() and local != ENV_PATH:
        try:
            load_dotenv(local, override=True)
            ENV_FILES.append(str(local))
        except Exception:
            pass


_load_env()


def env_source() -> str:
    """最后生效的 env 文件路径（空串表示纯环境变量/配置文件）。"""
    return ENV_FILES[-1] if ENV_FILES else ""


def _load_yaml(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        import yaml
    except ImportError:
        return {}
    with path.open("r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh)
    return data if isinstance(data, dict) else {}


def _apply_env(section: dict[str, Any], prefix: str) -> dict[str, Any]:
    out = dict(section or {})
    for key in (
        "mode",
        "base_url",
        "username",
        "password",
        "login_path",
        "login_mode",
        "secret_key",
        "timeout",
        "no_proxy",
        "cookie",
        "token",
        "star_fix_path",
        "star_color",
        "app_id",
    ):
        env_key = f"{prefix}_{key.upper()}"
        if env_key in os.environ:
            out[key] = os.environ[env_key]
    return out


def load_connector_config(path: Path | None = None) -> dict[str, Any]:
    """只保留自动业绩用到的两个连接器：售后（读写业绩）、芝麻桌面端（只读身份）。"""
    raw = _load_yaml(path or CONFIG_PATH)
    aftersales = _apply_env(raw.get("aftersales") or {}, "AFTERSALES")
    zhima_local = _apply_env(raw.get("zhima_local") or {}, "ZHIMA_LOCAL")
    aftersales.setdefault("mode", "mock")
    zhima_local.setdefault("mode", "mock")
    _apply_session_auth(aftersales)
    return {"aftersales": aftersales, "zhima_local": zhima_local}


def _apply_session_auth(aftersales: dict[str, Any]) -> None:
    """售后认证只认本机登录态（和芝麻账号同口径）。

    AFTERSALES_AUTH=session（默认）：只认本机会话；没会话就明确失败，绝不拿配置里的号顶上；
    AFTERSALES_AUTH=auto：有会话用会话，没有才退回账号密码（过渡期用）；
    AFTERSALES_AUTH=password：强制账号密码（老部署/排障用）。
    """
    if str(aftersales.get("mode", "")).lower() != "http":
        return
    policy = str(os.environ.get("AFTERSALES_AUTH") or "session").strip().lower()
    if policy == "password":
        aftersales["auth_source"] = "password"
        return
    cookie = ""
    try:
        from ..local_session import aftersales_cookie

        cookie = aftersales_cookie()
    except Exception:
        cookie = ""
    if cookie:
        aftersales["cookie"] = cookie
        aftersales["cookie_auth"] = True
        aftersales["auth_source"] = "session"
        aftersales["auth_env_file"] = env_source()
        return
    aftersales["cookie_auth"] = False
    aftersales["auth_source"] = "session-missing"
    if policy == "session":
        # 这台机器没登录售后 → 不许用安装包里的账号，认证直接判失败（authenticate 里会拦）
        aftersales["auth_required"] = "session"
        aftersales["username"] = ""
        aftersales["password"] = ""
