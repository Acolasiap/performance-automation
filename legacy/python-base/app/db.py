from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

DATA_DIR = Path(os.getenv("WORKBENCH_DATA_DIR", str(Path(__file__).resolve().parents[2] / "data")))
DATA_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = DATA_DIR / "workbench.sqlite3"

PBKDF2_ROUNDS = 120_000
SESSION_HOURS = 12


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt), PBKDF2_ROUNDS).hex()
    return f"pbkdf2_sha256${salt}${digest}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algorithm, salt_hex, expected = stored.split("$", 2)
        if algorithm != "pbkdf2_sha256":
            return False
        actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), PBKDF2_ROUNDS).hex()
        return hmac.compare_digest(actual, expected)
    except Exception:
        return False


def _ensure_columns(conn: sqlite3.Connection) -> None:
    """老库补列：提交操作人 + 欠账设备号（无订单号时列表要有东西可显示）。"""
    migrations = {
        "claim_registrations": {
            "operator_username": "TEXT NOT NULL DEFAULT ''",
            "operator_name": "TEXT NOT NULL DEFAULT ''",
        },
        "star_pending": {
            "device_no": "TEXT NOT NULL DEFAULT ''",
        },
    }
    for table, wanted in migrations.items():
        try:
            have = {str(row[1]) for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}
        except sqlite3.Error:
            continue
        for name, ddl in wanted.items():
            if name not in have:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}")
    conn.commit()


def init_db() -> None:
    conn = connect()
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS tenants (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS roles (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            name TEXT NOT NULL,
            permissions TEXT NOT NULL DEFAULT '[]',
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS users (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            username TEXT NOT NULL UNIQUE,
            password_hash TEXT NOT NULL,
            role_id TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS sessions (
            token TEXT PRIMARY KEY,
            user_id TEXT NOT NULL,
            created_at TEXT NOT NULL,
            expires_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS audit_logs (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            actor TEXT NOT NULL,
            action TEXT NOT NULL,
            target TEXT NOT NULL,
            result TEXT NOT NULL,
            detail TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS claim_candidates (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            candidate_key TEXT NOT NULL,
            order_no TEXT NOT NULL DEFAULT '',
            device_no TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'new',
            decision TEXT NOT NULL DEFAULT 'pending',
            title TEXT NOT NULL DEFAULT '',
            message TEXT NOT NULL DEFAULT '',
            reason_codes TEXT NOT NULL DEFAULT '[]',
            confidence REAL NOT NULL DEFAULT 0,
            facts TEXT NOT NULL DEFAULT '{}',
            evidence TEXT NOT NULL DEFAULT '{}',
            review_note TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            reviewed_at TEXT NOT NULL DEFAULT '',
            reviewed_by TEXT NOT NULL DEFAULT ''
        );

        CREATE TABLE IF NOT EXISTS claim_registrations (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            candidate_id TEXT NOT NULL,
            idempotency_key TEXT NOT NULL,
            mode TEXT NOT NULL DEFAULT 'preview',
            status TEXT NOT NULL DEFAULT 'preview',
            target_system TEXT NOT NULL DEFAULT 'aftersales',
            action TEXT NOT NULL DEFAULT '',
            request_payload TEXT NOT NULL DEFAULT '{}',
            response TEXT NOT NULL DEFAULT '{}',
            error TEXT NOT NULL DEFAULT '',
            actor TEXT NOT NULL DEFAULT '',
            operator_username TEXT NOT NULL DEFAULT '',
            operator_name TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            finished_at TEXT NOT NULL DEFAULT ''
        );

        CREATE TABLE IF NOT EXISTS star_pending (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            candidate_id TEXT NOT NULL,
            order_no TEXT NOT NULL DEFAULT '',
            device_no TEXT NOT NULL DEFAULT '',
            openid TEXT NOT NULL DEFAULT '',
            app_id TEXT NOT NULL DEFAULT '',
            star_color TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'pending',
            attempts INTEGER NOT NULL DEFAULT 0,
            last_error TEXT NOT NULL DEFAULT '',
            actor TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            finished_at TEXT NOT NULL DEFAULT ''
        );

        -- 2026-12-13 捡单已检索台账：设备号 + 最后一条客服消息时间，用于二次来信去重
        CREATE TABLE IF NOT EXISTS claim_scan_history (
            device_no TEXT NOT NULL,
            tenant_id TEXT NOT NULL DEFAULT 't-demo',
            last_staff_msg_ts TEXT NOT NULL DEFAULT '',
            last_staff_id TEXT NOT NULL DEFAULT '',
            last_openid TEXT NOT NULL DEFAULT '',
            scanned_at TEXT NOT NULL,
            result TEXT NOT NULL DEFAULT '',
            PRIMARY KEY (tenant_id, device_no)
        );

        CREATE TABLE IF NOT EXISTS claim_scan_jobs (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'queued',
            target_limit INTEGER NOT NULL DEFAULT 0,
            batch_size INTEGER NOT NULL DEFAULT 50,
            scanned INTEGER NOT NULL DEFAULT 0,
            pages INTEGER NOT NULL DEFAULT 0,
            page_no INTEGER NOT NULL DEFAULT 1,
            total_available INTEGER NOT NULL DEFAULT 0,
            counters TEXT NOT NULL DEFAULT '{}',
            progress TEXT NOT NULL DEFAULT '{}',
            result TEXT NOT NULL DEFAULT '{}',
            error TEXT NOT NULL DEFAULT '',
            message TEXT NOT NULL DEFAULT '',
            actor TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            started_at TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL,
            finished_at TEXT NOT NULL DEFAULT ''
        );
        """
    )

    _ensure_columns(conn)

    count = conn.execute("SELECT COUNT(*) FROM tenants").fetchone()[0]
    if count == 0:
        ts = now()
        conn.execute("INSERT INTO tenants(id,name,status,created_at) VALUES(?,?,?,?)", ("t-demo", "默认租户", "active", ts))
        conn.execute(
            "INSERT INTO roles(id,tenant_id,name,permissions,created_at) VALUES(?,?,?,?,?)",
            ("r-admin", "t-demo", "管理员", json.dumps(["*"], ensure_ascii=False), ts),
        )
        conn.execute(
            "INSERT INTO roles(id,tenant_id,name,permissions,created_at) VALUES(?,?,?,?,?)",
            ("r-agent", "t-demo", "客服", json.dumps(["chat:read", "suggestion:read"], ensure_ascii=False), ts),
        )
        conn.execute(
            "INSERT INTO users(id,tenant_id,username,password_hash,role_id,status,created_at) VALUES(?,?,?,?,?,?,?)",
            ("u-admin", "t-demo", "admin", hash_password("admin123"), "r-admin", "active", ts),
        )
        conn.execute(
            "INSERT INTO users(id,tenant_id,username,password_hash,role_id,status,created_at) VALUES(?,?,?,?,?,?,?)",
            ("u-agent", "t-demo", "agent", hash_password("agent123"), "r-agent", "active", ts),
        )

        conn.commit()

    conn.close()


def get_user(username: str) -> sqlite3.Row | None:
    conn = connect()
    row = conn.execute("SELECT * FROM users WHERE username=? AND status='active'", (username,)).fetchone()
    conn.close()
    return row


def get_user_profile(user_id: str) -> dict[str, object] | None:
    conn = connect()
    row = conn.execute(
        """
        SELECT u.id, u.username, u.tenant_id, u.role_id,
               t.name AS tenant_name, r.name AS role_name, r.permissions
        FROM users u
        JOIN tenants t ON t.id=u.tenant_id
        JOIN roles r ON r.id=u.role_id
        WHERE u.id=?
        """,
        (user_id,),
    ).fetchone()
    conn.close()
    if not row:
        return None
    return {
        "id": row["id"],
        "username": row["username"],
        "tenant_id": row["tenant_id"],
        "tenant_name": row["tenant_name"],
        "role_id": row["role_id"],
        "role_name": row["role_name"],
        "permissions": json.loads(row["permissions"]),
    }


def create_session(user_id: str) -> str:
    token = secrets.token_urlsafe(32)
    expires = (datetime.now() + timedelta(hours=SESSION_HOURS)).isoformat(timespec="seconds")
    conn = connect()
    conn.execute("INSERT INTO sessions(token,user_id,created_at,expires_at) VALUES(?,?,?,?)", (token, user_id, now(), expires))
    conn.commit()
    conn.close()
    return token


def resolve_session(token: str) -> dict[str, object] | None:
    if not token:
        return None
    conn = connect()
    row = conn.execute(
        "SELECT user_id, expires_at FROM sessions WHERE token=?",
        (token,),
    ).fetchone()
    conn.close()
    if not row:
        return None
    if row["expires_at"] < now():
        delete_session(token)
        return None
    return get_user_profile(row["user_id"])


def delete_session(token: str) -> None:
    conn = connect()
    conn.execute("DELETE FROM sessions WHERE token=?", (token,))
    conn.commit()
    conn.close()


def get_scan_history(tenant_id: str, device_no: str) -> dict[str, Any] | None:
    """读设备上次捡单检索台账。"""
    conn = connect()
    try:
        row = conn.execute(
            "SELECT * FROM claim_scan_history WHERE tenant_id=? AND device_no=?",
            (tenant_id, device_no),
        ).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def save_scan_history(tenant_id: str, item: dict[str, Any]) -> None:
    """写/更新设备捡单检索台账（UPSERT）。"""
    conn = connect()
    try:
        conn.execute(
            """INSERT INTO claim_scan_history
               (device_no, tenant_id, last_staff_msg_ts, last_staff_id, last_openid, scanned_at, result)
               VALUES(?,?,?,?,?,?,?)
               ON CONFLICT(tenant_id, device_no) DO UPDATE SET
                 last_staff_msg_ts=excluded.last_staff_msg_ts,
                 last_staff_id=excluded.last_staff_id,
                 last_openid=excluded.last_openid,
                 scanned_at=excluded.scanned_at,
                 result=excluded.result""",
            (
                str(item.get("device_no") or ""), tenant_id,
                str(item.get("last_staff_msg_ts") or ""),
                str(item.get("last_staff_id") or ""),
                str(item.get("last_openid") or ""),
                str(item.get("scanned_at") or now()),
                str(item.get("result") or ""),
            ),
        )
        conn.commit()
    finally:
        conn.close()


def save_claim_candidate(
    tenant_id: str,
    candidate: dict[str, Any],
    preserve_review: bool = True,
) -> str:
    conn = connect()
    key = str(candidate.get("candidate_key", ""))
    row = conn.execute(
        "SELECT id, status FROM claim_candidates WHERE tenant_id=? AND candidate_key=?",
        (tenant_id, key),
    ).fetchone()
    ts = now()
    candidate_status = str(candidate.get("status", "new"))
    if preserve_review and row and str(row[1]) in {"manual_registered", "ignored"}:
        candidate_status = str(row[1])
    if row:
        cid = str(row[0])
        conn.execute(
            """
            UPDATE claim_candidates
            SET order_no=?, device_no=?, status=?, decision=?, title=?, message=?,
                reason_codes=?, confidence=?, facts=?, evidence=?, updated_at=?
            WHERE id=? AND tenant_id=?
            """,
            (
                str(candidate.get("order_no", "")),
                str(candidate.get("device_no", "")),
                candidate_status,
                str(candidate.get("decision", "pending")),
                str(candidate.get("title", "")),
                str(candidate.get("message", "")),
                json.dumps(candidate.get("reason_codes") or [], ensure_ascii=False),
                float(candidate.get("confidence", 0) or 0),
                json.dumps(candidate.get("facts") or {}, ensure_ascii=False),
                json.dumps(candidate.get("evidence") or {}, ensure_ascii=False),
                ts,
                cid,
                tenant_id,
            ),
        )
    else:
        cid = "cc-" + secrets.token_hex(12)
        conn.execute(
            """
            INSERT INTO claim_candidates(
                id, tenant_id, candidate_key, order_no, device_no, status, decision,
                title, message, reason_codes, confidence, facts, evidence, created_at, updated_at
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                cid,
                tenant_id,
                key,
                str(candidate.get("order_no", "")),
                str(candidate.get("device_no", "")),
                str(candidate.get("status", "new")),
                str(candidate.get("decision", "pending")),
                str(candidate.get("title", "")),
                str(candidate.get("message", "")),
                json.dumps(candidate.get("reason_codes") or [], ensure_ascii=False),
                float(candidate.get("confidence", 0) or 0),
                json.dumps(candidate.get("facts") or {}, ensure_ascii=False),
                json.dumps(candidate.get("evidence") or {}, ensure_ascii=False),
                ts,
                ts,
            ),
        )
    conn.commit()
    conn.close()
    return cid


def list_claim_candidates(
    tenant_id: str,
    status: str = "",
    limit: int = 100,
    include_duplicates: bool = False,
) -> list[dict[str, Any]]:
    conn = connect()
    if status:
        rows = conn.execute(
            "SELECT * FROM claim_candidates WHERE tenant_id=? AND status=? ORDER BY updated_at DESC LIMIT ?",
            (tenant_id, status, limit),
        ).fetchall()
    elif include_duplicates:
        rows = conn.execute(
            "SELECT * FROM claim_candidates WHERE tenant_id=? ORDER BY updated_at DESC LIMIT ?",
            (tenant_id, limit),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM claim_candidates WHERE tenant_id=? AND status<>'duplicate' ORDER BY updated_at DESC LIMIT ?",
            (tenant_id, limit),
        ).fetchall()
    conn.close()
    out = []
    for row in rows:
        item = dict(row)
        for key in ("reason_codes", "facts", "evidence"):
            default = "[]" if key == "reason_codes" else "{}"
            item[key] = json.loads(item.get(key) or default)
        out.append(item)
    return out


def get_claim_candidate(tenant_id: str, candidate_id: str) -> dict[str, Any] | None:
    conn = connect()
    row = conn.execute(
        "SELECT * FROM claim_candidates WHERE id=? AND tenant_id=?",
        (candidate_id, tenant_id),
    ).fetchone()
    conn.close()
    if not row:
        return None
    item = dict(row)
    for key in ("reason_codes", "facts", "evidence"):
        default = "[]" if key == "reason_codes" else "{}"
        item[key] = json.loads(item.get(key) or default)
    return item


def _registration_dict(row: sqlite3.Row) -> dict[str, Any]:
    item = dict(row)
    for key in ("request_payload", "response"):
        item[key] = json.loads(item.get(key) or "{}")
    return item


def save_claim_registration(tenant_id: str, record: dict[str, Any]) -> str:
    conn = connect()
    rid = "reg-" + secrets.token_hex(12)
    conn.execute(
        """
        INSERT INTO claim_registrations(
            id, tenant_id, candidate_id, idempotency_key, mode, status,
            target_system, action, request_payload, response, error, actor,
            operator_username, operator_name, created_at, finished_at
        ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        """,
        (
            rid,
            tenant_id,
            str(record.get("candidate_id", "")),
            str(record.get("idempotency_key", "")),
            str(record.get("mode", "preview")),
            str(record.get("status", "preview")),
            str(record.get("target_system", "aftersales")),
            str(record.get("action", "")),
            json.dumps(record.get("request_payload") or {}, ensure_ascii=False),
            json.dumps(record.get("response") or {}, ensure_ascii=False),
            str(record.get("error", "")),
            str(record.get("actor", "")),
            str(record.get("operator_username", "")),
            str(record.get("operator_name", "")),
            now(),
            str(record.get("finished_at", "")),
        ),
    )
    conn.commit()
    conn.close()
    return rid


def list_claim_registrations(
    tenant_id: str,
    candidate_id: str = "",
    limit: int = 50,
) -> list[dict[str, Any]]:
    conn = connect()
    if candidate_id:
        rows = conn.execute(
            """
            SELECT * FROM claim_registrations
            WHERE tenant_id=? AND candidate_id=? ORDER BY created_at DESC LIMIT ?
            """,
            (tenant_id, candidate_id, limit),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM claim_registrations WHERE tenant_id=? ORDER BY created_at DESC LIMIT ?",
            (tenant_id, limit),
        ).fetchall()
    conn.close()
    return [_registration_dict(row) for row in rows]


def _date_filter(
    where: str, params: list[Any], finished_col: str, created_col: str,
    date_mode: str = "", date_from: str = "", date_to: str = "",
) -> tuple[str, list[Any]]:
    """业绩列表按提交时间筛选。

    date_mode: today=今天 / month=本月 / custom=date_from~date_to / all 或空=不限。
    时间取 COALESCE(NULLIF(finished_col,''), created_col)：与列表排序字段一致，
    老记录没有 finished_at 时回落到 created_at。
    """
    expr = f"substr(COALESCE(NULLIF({finished_col}, ''), {created_col}), 1, 10)"
    mode = str(date_mode or "all")
    if mode == "today":
        where += f" AND {expr}=date('now','localtime')"
    elif mode == "month":
        where += f" AND substr({expr}, 1, 7)=strftime('%Y-%m','now','localtime')"
    elif mode == "custom":
        start = str(date_from or "").strip()
        end = str(date_to or "").strip()
        if start:
            where += f" AND {expr}>=?"
            params.append(start)
        if end:
            where += f" AND {expr}<=?"
            params.append(end)
    return where, params


def list_submitted_performances(
    tenant_id: str,
    page: int = 1,
    page_size: int = 10,
    operator: str = "",
    source: str = "",
    date_mode: str = "",
    date_from: str = "",
    date_to: str = "",
) -> dict[str, Any]:
    """已成功提交的业绩：以 claim_registrations 成功记录为准，按候选去重后分页。

    同一候选可能有多条 success 行（历史重试），只保留最新一条；
    老记录 finished_at 可能为空，回落到 created_at。
    operator 非空时只返回该售后账号提交的记录（账号换了界面就跟着换）。
    source：
      ""       全部已提交业绩
      "custom" 只看自定义收款单（facts.source_label=自定义收款）
      "normal" 排除自定义收款单（「已提交业绩」栏默认用它，避免和新栏目重复）
    """
    page = max(1, int(page or 1))
    page_size = max(1, min(int(page_size or 10), 50))
    where = "tenant_id=? AND status='success' AND target_system='aftersales'"
    params: list[Any] = [tenant_id]
    if operator:
        where += " AND operator_username=?"
        params.append(operator)
    if source in ("custom", "normal"):
        # 自定义收款单的两种识别方式：
        #   1) facts.source_label='自定义收款'（文件导入按「自定义」走这条时写入）
        #   2) 单号以 zb 开头（售后侧自定义收款单号形如 zb2026…，老数据没有标签）
        sub = ("SELECT id FROM claim_candidates WHERE tenant_id=? "
               "AND (json_extract(COALESCE(facts,'{}'),'$.source_label')='自定义收款' "
               "OR lower(COALESCE(order_no,'')) LIKE 'zb%')")
        where += (" AND candidate_id IN (" + sub + ")") if source == "custom" \
            else (" AND candidate_id NOT IN (" + sub + ")")
        params.append(tenant_id)
    where, params = _date_filter(where, params, "finished_at", "created_at",
                                 date_mode, date_from, date_to)
    conn = connect()
    row = conn.execute(
        f"SELECT COUNT(DISTINCT candidate_id) FROM claim_registrations WHERE {where}",
        tuple(params),
    ).fetchone()
    total = int(row[0]) if row else 0
    rows = conn.execute(
        f"""
        SELECT candidate_id,
               MAX(COALESCE(NULLIF(finished_at, ''), created_at)) AS submitted_at,
               MAX(operator_username) AS operator_username
        FROM claim_registrations
        WHERE {where}
        GROUP BY candidate_id
        ORDER BY submitted_at DESC
        LIMIT ? OFFSET ?
        """,
        tuple([*params, page_size, (page - 1) * page_size]),
    ).fetchall()
    conn.close()

    items: list[dict[str, Any]] = []
    for row in rows:
        candidate = get_claim_candidate(tenant_id, str(row["candidate_id"]))
        if not candidate:
            continue
        candidate["submitted_at"] = row["submitted_at"]
        candidate["operator"] = str(row["operator_username"] or "")
        items.append(candidate)
    pages = max(1, (total + page_size - 1) // page_size)
    return {"items": items, "total": total, "page": page, "page_size": page_size, "pages": pages}



def count_unattributed_registrations(tenant_id: str, status: str = "success") -> int:
    """1.1.27 之前没记录操作人的历史单条数（界面用来提示"不是没数据，是没记账号"）。"""
    conn = connect()
    row = conn.execute(
        """
        SELECT COUNT(DISTINCT candidate_id) FROM claim_registrations
        WHERE tenant_id=? AND status=? AND target_system='aftersales'
          AND COALESCE(operator_username, '')=''
        """,
        (tenant_id, status),
    ).fetchone()
    conn.close()
    return int(row[0]) if row else 0


def list_failed_performances(
    tenant_id: str,
    page: int = 1,
    page_size: int = 10,
    operator: str = "",
    date_mode: str = "",
    date_from: str = "",
    date_to: str = "",
) -> dict[str, Any]:
    """提交失败的业绩：以 claim_registrations 的 failed 记录为准，按候选去重后分页。

    界面「提交失败」栏用；同一候选可能失败多次（重试），只保留最新一次的时间和原因，
    并带出尝试次数，方便判断是偶发还是必然失败。operator 非空时只返回该账号的失败单。
    """
    page = max(1, int(page or 1))
    page_size = max(1, min(int(page_size or 10), 50))
    where = "r.tenant_id=? AND r.status='failed' AND r.target_system='aftersales'"
    params: list[Any] = [tenant_id]
    if operator:
        where += " AND r.operator_username=?"
        params.append(operator)
    where, params = _date_filter(where, params, "r.finished_at", "r.created_at",
                                 date_mode, date_from, date_to)
    conn = connect()
    row = conn.execute(
        f"SELECT COUNT(DISTINCT candidate_id) FROM claim_registrations r WHERE {where}",
        tuple(params),
    ).fetchone()
    total = int(row[0]) if row else 0
    rows = conn.execute(
        f"""
        SELECT r.candidate_id AS candidate_id,
               COUNT(*) AS attempts,
               MAX(COALESCE(NULLIF(r.finished_at, ''), r.created_at)) AS failed_at,
               MAX(r.operator_username) AS operator_username,
               (SELECT x.error FROM claim_registrations x
                 WHERE x.tenant_id=r.tenant_id AND x.candidate_id=r.candidate_id
                   AND x.status='failed'
                 ORDER BY COALESCE(NULLIF(x.finished_at, ''), x.created_at) DESC LIMIT 1) AS error
        FROM claim_registrations r
        WHERE {where}
        GROUP BY r.candidate_id
        ORDER BY failed_at DESC
        LIMIT ? OFFSET ?
        """,
        tuple([*params, page_size, (page - 1) * page_size]),
    ).fetchall()
    conn.close()

    items: list[dict[str, Any]] = []
    for row in rows:
        candidate = get_claim_candidate(tenant_id, str(row["candidate_id"]))
        if not candidate:
            continue
        candidate["failed_at"] = row["failed_at"]
        candidate["error"] = str(row["error"] or "")
        candidate["attempts"] = int(row["attempts"] or 1)
        candidate["operator"] = str(row["operator_username"] or "")
        items.append(candidate)
    pages = max(1, (total + page_size - 1) // page_size)
    return {"items": items, "total": total, "page": page, "page_size": page_size, "pages": pages}


def has_successful_registration(tenant_id: str, idempotency_key: str) -> bool:
    conn = connect()
    row = conn.execute(
        """
        SELECT id FROM claim_registrations
        WHERE tenant_id=? AND idempotency_key=? AND status='success' LIMIT 1
        """,
        (tenant_id, idempotency_key),
    ).fetchone()
    conn.close()
    return bool(row)


def _star_pending_dict(row: sqlite3.Row) -> dict[str, Any]:
    return dict(row)


def add_star_pending(tenant_id: str, item: dict[str, Any]) -> str:
    """登记成功后登记一条取消星标欠账；同一 candidate_id 幂等，不重复入队。"""
    conn = connect()
    existing = conn.execute(
        "SELECT id FROM star_pending WHERE tenant_id=? AND candidate_id=? AND status IN ('pending','failed') LIMIT 1",
        (tenant_id, str(item.get("candidate_id", ""))),
    ).fetchone()
    ts = now()
    if existing:
        conn.execute(
            """UPDATE star_pending SET order_no=?, device_no=?, openid=?, app_id=?, star_color=?,
               status='pending', last_error='', updated_at=? WHERE id=?""",
            (
                str(item.get("order_no", "")),
                str(item.get("device_no", "")),
                str(item.get("openid", "")),
                str(item.get("app_id", "")),
                str(item.get("star_color", "")),
                ts,
                str(existing[0]),
            ),
        )
        sid = str(existing[0])
    else:
        sid = "star-" + secrets.token_hex(10)
        conn.execute(
            """INSERT INTO star_pending(
               id, tenant_id, candidate_id, order_no, device_no, openid, app_id, star_color,
               status, attempts, last_error, actor, created_at, updated_at
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                sid,
                tenant_id,
                str(item.get("candidate_id", "")),
                str(item.get("order_no", "")),
                str(item.get("device_no", "")),
                str(item.get("openid", "")),
                str(item.get("app_id", "")),
                str(item.get("star_color", "")),
                "pending",
                0,
                "",
                str(item.get("actor", "")),
                ts,
                ts,
            ),
        )
    conn.commit()
    conn.close()
    return sid


def list_star_pending(tenant_id: str, status: str = "", limit: int = 100) -> list[dict[str, Any]]:
    conn = connect()
    if status:
        rows = conn.execute(
            "SELECT * FROM star_pending WHERE tenant_id=? AND status=? ORDER BY updated_at DESC LIMIT ?",
            (tenant_id, status, limit),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM star_pending WHERE tenant_id=? ORDER BY updated_at DESC LIMIT ?",
            (tenant_id, limit),
        ).fetchall()
    conn.close()
    return [_star_pending_dict(r) for r in rows]


def get_star_pending(tenant_id: str, pending_id: str) -> dict[str, Any] | None:
    conn = connect()
    row = conn.execute(
        "SELECT * FROM star_pending WHERE tenant_id=? AND id=?",
        (tenant_id, pending_id),
    ).fetchone()
    conn.close()
    return _star_pending_dict(row) if row else None


def update_star_pending(tenant_id: str, pending_id: str, updates: dict[str, Any]) -> bool:
    allowed = {"openid", "app_id", "star_color", "status", "attempts", "last_error", "finished_at"}
    fields = [k for k in updates if k in allowed]
    if not fields:
        return False
    conn = connect()
    sets = ", ".join(f"{k}=?" for k in fields) + ", updated_at=?"
    values = [updates[k] for k in fields] + [now()]
    conn.execute(
        f"UPDATE star_pending SET {sets} WHERE tenant_id=? AND id=?",
        (*values, tenant_id, pending_id),
    )
    conn.commit()
    conn.close()
    return True


def delete_star_pending(tenant_id: str, pending_id: str) -> bool:
    """取消成功后删记录：欠账表只留还没取消的客户（审计日志另有留存）。"""
    conn = connect()
    cur = conn.execute(
        "DELETE FROM star_pending WHERE tenant_id=? AND id=?",
        (tenant_id, pending_id),
    )
    conn.commit()
    deleted = cur.rowcount > 0
    conn.close()
    return deleted


def star_pending_counts(tenant_id: str) -> dict[str, int]:
    conn = connect()
    rows = conn.execute(
        "SELECT status, COUNT(*) AS n FROM star_pending WHERE tenant_id=? GROUP BY status",
        (tenant_id,),
    ).fetchall()
    conn.close()
    return {str(r["status"]): int(r["n"]) for r in rows}


def claim_candidate_counts(tenant_id: str) -> dict[str, int]:
    conn = connect()
    rows = conn.execute(
        "SELECT status, COUNT(*) AS total FROM claim_candidates WHERE tenant_id=? GROUP BY status",
        (tenant_id,),
    ).fetchall()
    conn.close()
    return {str(row["status"]): int(row["total"]) for row in rows}


def update_claim_candidate_evidence(
    tenant_id: str,
    candidate_id: str,
    evidence: dict[str, Any],
) -> dict[str, Any] | None:
    conn = connect()
    row = conn.execute(
        "SELECT id FROM claim_candidates WHERE id=? AND tenant_id=?",
        (candidate_id, tenant_id),
    ).fetchone()
    if not row:
        conn.close()
        return None
    conn.execute(
        "UPDATE claim_candidates SET evidence=?, updated_at=? WHERE id=? AND tenant_id=?",
        (json.dumps(evidence or {}, ensure_ascii=False), now(), candidate_id, tenant_id),
    )
    conn.commit()
    conn.close()
    return get_claim_candidate(tenant_id, candidate_id)


def review_claim_candidate(
    tenant_id: str,
    candidate_id: str,
    status: str,
    actor: str,
    note: str = "",
) -> dict[str, Any] | None:
    conn = connect()
    row = conn.execute(
        "SELECT * FROM claim_candidates WHERE id=? AND tenant_id=?",
        (candidate_id, tenant_id),
    ).fetchone()
    if not row:
        conn.close()
        return None
    conn.execute(
        """
        UPDATE claim_candidates
        SET status=?, review_note=?, reviewed_at=?, reviewed_by=?, updated_at=?
        WHERE id=? AND tenant_id=?
        """,
        (status, note, now(), actor, now(), candidate_id, tenant_id),
    )
    conn.commit()
    conn.close()
    return get_claim_candidate(tenant_id, candidate_id)


def add_audit(
    tenant_id: str,
    actor: str,
    action: str,
    target: str,
    result: str,
    detail: dict[str, Any] | None = None,
) -> None:
    conn = connect()
    conn.execute(
        "INSERT INTO audit_logs(id,tenant_id,actor,action,target,result,detail,created_at) VALUES(?,?,?,?,?,?,?,?)",
        (
            "a-" + secrets.token_hex(12),
            tenant_id,
            actor,
            action,
            target,
            result,
            json.dumps(detail or {}, ensure_ascii=False),
            now(),
        ),
    )
    conn.commit()
    conn.close()


def list_audit_by_target(tenant_id: str, target: str, limit: int = 100) -> list[dict[str, Any]]:
    conn = connect()
    rows = conn.execute(
        """
        SELECT * FROM audit_logs
        WHERE tenant_id=? AND target=?
        ORDER BY created_at DESC LIMIT ?
        """,
        (tenant_id, target, limit),
    ).fetchall()
    conn.close()
    out = []
    for row in rows:
        item = dict(row)
        item["detail"] = json.loads(item["detail"] or "{}")
        out.append(item)
    return out


def list_audit(tenant_id: str, limit: int = 100) -> list[dict[str, Any]]:
    conn = connect()
    rows = conn.execute(
        "SELECT * FROM audit_logs WHERE tenant_id=? ORDER BY created_at DESC LIMIT ?",
        (tenant_id, limit),
    ).fetchall()
    conn.close()
    out = []
    for row in rows:
        item = dict(row)
        item["detail"] = json.loads(item["detail"] or "{}")
        out.append(item)
    return out


def list_preview_performances(
    tenant_id: str, page: int = 1, page_size: int = 10, operator: str = "",
) -> dict[str, Any]:
    """仅预演产生的候选：evidence.preview_at 有值、且尚未成功提交。

    界面「预览」按钮用：展示未提交的订单与截图，确认后再真实提交。
    operator 非空时只返回该账号（与已提交列表口径一致）；老记录没有 operator 时不拦。
    后台巡检预演的 preview_by 恒为 auto-evidence（脚本无登录态），按本机当前账号归集，
    否则界面「预览」在只扫当前账号时会把后台预演全部挡掉。
    """
    page = max(1, int(page or 1))
    page_size = max(1, min(int(page_size or 10), 50))
    where = ("tenant_id=? AND json_extract(COALESCE(evidence,'{}'),'$.preview_at') IS NOT NULL "
             "AND json_extract(COALESCE(evidence,'{}'),'$.preview_at') != '' "
             "AND id NOT IN (SELECT candidate_id FROM claim_registrations "
             "WHERE tenant_id=? AND status='success' AND target_system='aftersales')")
    params: list[Any] = [tenant_id, tenant_id]
    if operator:
        where += (" AND (COALESCE(json_extract(COALESCE(evidence,'{}'),'$.preview_by'), '') IN (?, 'auto-evidence') "
                  "OR COALESCE(json_extract(COALESCE(facts,'{}'),'$.operator'), '')=?)")
        params.extend([operator, operator])
    conn = connect()
    row = conn.execute(
        f"SELECT COUNT(*) FROM claim_candidates WHERE {where}", tuple(params)).fetchone()
    total = int(row[0]) if row else 0
    rows = conn.execute(
        f"""SELECT * FROM claim_candidates WHERE {where}
            ORDER BY json_extract(evidence,'$.preview_at') DESC
            LIMIT ? OFFSET ?""",
        tuple([*params, page_size, (page - 1) * page_size]),
    ).fetchall()
    conn.close()
    items = []
    for r in rows:
        item = dict(r)
        # evidence/facts 在库里是 JSON 字符串，必须按 get_claim_candidate 的约定解析
        for key in ("facts", "evidence"):
            raw = item.get(key)
            if isinstance(raw, str):
                try:
                    item[key] = json.loads(raw or "{}")
                except Exception:
                    item[key] = {}
        item["preview_at"] = str((item.get("evidence") or {}).get("preview_at") or "")
        item["preview_by"] = str((item.get("evidence") or {}).get("preview_by") or "")
        items.append(item)
    pages = max(1, (total + page_size - 1) // page_size)
    return {"items": items, "total": total, "page": page, "page_size": page_size, "pages": pages}
