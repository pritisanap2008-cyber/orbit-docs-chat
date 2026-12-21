import json
import os
import sqlite3
from urllib.parse import quote

from app import http_pool

LOCAL_DB = "local.db"


# ---------- Supabase (used when SUPABASE_URL and SUPABASE_SECRET_KEY are set) ----------

def supabase_enabled():
    return bool(os.environ.get("SUPABASE_URL") and os.environ.get("SUPABASE_SECRET_KEY"))


def sb(method, table, query="", body=None, prefer=None):
    base = os.environ["SUPABASE_URL"].rstrip("/")
    headers = {
        "apikey": os.environ["SUPABASE_SECRET_KEY"],
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": "rag-app/1.0",
    }
    if prefer:
        headers["Prefer"] = prefer
    payload = json.dumps(body).encode("utf-8") if body is not None else None
    try:
        status, raw = http_pool.request(base, method, f"/rest/v1/{table}{query}", headers, payload)
    except ConnectionError:
        raise RuntimeError("Cannot reach Supabase. Check SUPABASE_URL, and that the project is not paused.")
    data = None
    if raw:
        try:
            data = json.loads(raw)
        except ValueError:
            data = None
    return status, data, raw


def check(status, raw):
    if status >= 400:
        raise RuntimeError(f"Supabase error {status}: {raw.decode('utf-8', 'replace')[:300]}")


# ---------- local SQLite (used when Supabase is not configured) ----------

def local_conn():
    conn = sqlite3.connect(LOCAL_DB)
    conn.execute(
        """CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE,
            salt TEXT,
            password_hash TEXT,
            failed_attempts INTEGER DEFAULT 0,
            locked_until TEXT
        )"""
    )
    conn.execute(
        """CREATE TABLE IF NOT EXISTS messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            conversation_id TEXT,
            role TEXT,
            content TEXT
        )"""
    )
    has_counter = conn.execute("SELECT COUNT(*) FROM sqlite_sequence WHERE name = 'users'").fetchone()[0]
    if not has_counter:
        conn.execute("INSERT INTO sqlite_sequence (name, seq) VALUES ('users', 999)")
    conn.commit()
    return conn


# ---------- users ----------

def create_user(username, salt, password_hash):
    if supabase_enabled():
        row = {"username": username, "salt": salt, "password_hash": password_hash}
        status, _, raw = sb("POST", "users", body=row, prefer="return=minimal")
        if status == 409:
            return False
        check(status, raw)
        return True

    conn = local_conn()
    try:
        conn.execute(
            "INSERT INTO users (username, salt, password_hash) VALUES (?, ?, ?)",
            (username, salt, password_hash),
        )
        conn.commit()
    except sqlite3.IntegrityError:
        return False
    finally:
        conn.close()
    return True


def get_user(username):
    columns = ("id", "salt", "password_hash", "failed_attempts", "locked_until")
    if supabase_enabled():
        query = "?username=eq." + quote(username, safe="") + "&select=" + ",".join(columns) + "&limit=1"
        status, data, raw = sb("GET", "users", query)
        check(status, raw)
        return data[0] if data else None

    conn = local_conn()
    row = conn.execute(
        "SELECT " + ", ".join(columns) + " FROM users WHERE username = ?", (username,)
    ).fetchone()
    conn.close()
    return dict(zip(columns, row)) if row else None


def set_login_state(user_id, failed_attempts, locked_until):
    if supabase_enabled():
        status, _, raw = sb(
            "PATCH",
            "users",
            f"?id=eq.{int(user_id)}",
            {"failed_attempts": failed_attempts, "locked_until": locked_until},
            prefer="return=minimal",
        )
        check(status, raw)
        return

    conn = local_conn()
    conn.execute(
        "UPDATE users SET failed_attempts = ?, locked_until = ? WHERE id = ?",
        (failed_attempts, locked_until, user_id),
    )
    conn.commit()
    conn.close()


# ---------- chat messages ----------

def add_messages(user_id, conversation_id, items):
    if supabase_enabled():
        rows = [
            {"user_id": int(user_id), "conversation_id": conversation_id, "role": role, "content": content}
            for role, content in items
        ]
        status, _, raw = sb("POST", "messages", body=rows, prefer="return=minimal")
        check(status, raw)
        return

    conn = local_conn()
    for role, content in items:
        conn.execute(
            "INSERT INTO messages (user_id, conversation_id, role, content) VALUES (?, ?, ?, ?)",
            (user_id, conversation_id, role, content),
        )
    conn.commit()
    conn.close()


def get_messages(user_id, conversation_id, limit=6):
    if supabase_enabled():
        query = (
            f"?user_id=eq.{int(user_id)}&conversation_id=eq.{quote(conversation_id, safe='')}"
            f"&select=role,content&order=id.desc&limit={int(limit)}"
        )
        status, data, raw = sb("GET", "messages", query)
        check(status, raw)
        rows = list(reversed(data or []))
        return [{"role": r["role"], "content": r["content"]} for r in rows]

    conn = local_conn()
    rows = conn.execute(
        "SELECT role, content FROM messages WHERE user_id = ? AND conversation_id = ? ORDER BY id DESC LIMIT ?",
        (user_id, conversation_id, limit),
    ).fetchall()
    conn.close()
    rows.reverse()
    return [{"role": role, "content": content} for role, content in rows]
