"""Storage layer.

* Local use: SQLite file (zero setup).
* Deployed (Vercel etc.): set DATABASE_URL to a Postgres connection string (Neon, Supabase...).
  Vercel functions have no permanent disk, so SQLite there would lose data.

The rest of the app only calls execute / insert / query / query_one with `?` placeholders.
"""
import os
import re
import sqlite3
import threading
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

ON_VERCEL = bool(os.getenv("VERCEL"))
_URL = os.getenv("DATABASE_URL") or os.getenv("POSTGRES_URL") or ""
USE_PG = bool(_URL)
BACKEND = "postgres" if USE_PG else ("sqlite-temporary" if ON_VERCEL else "sqlite")

_lock = threading.RLock()


def _schema():
    pk = "BIGSERIAL PRIMARY KEY" if USE_PG else "INTEGER PRIMARY KEY AUTOINCREMENT"
    now = "(to_char(timezone('utc', now()), 'YYYY-MM-DD HH24:MI:SS'))" if USE_PG else "(datetime('now'))"
    ts = f"created_at TEXT NOT NULL DEFAULT {now}"
    return [
        f"CREATE TABLE IF NOT EXISTS tasks (id {pk}, session_id TEXT NOT NULL, title TEXT NOT NULL, "
        f"due TEXT, status TEXT NOT NULL DEFAULT 'open', {ts})",
        f"CREATE TABLE IF NOT EXISTS notes (id {pk}, session_id TEXT NOT NULL, text TEXT NOT NULL, {ts})",
        f"CREATE TABLE IF NOT EXISTS expenses (id {pk}, session_id TEXT NOT NULL, amount DOUBLE PRECISION NOT NULL, "
        f"category TEXT NOT NULL, description TEXT, {ts})",
        f"CREATE TABLE IF NOT EXISTS messages (id {pk}, session_id TEXT NOT NULL, role TEXT NOT NULL, "
        f"content TEXT NOT NULL, {ts})",
        "CREATE TABLE IF NOT EXISTS preferences (session_id TEXT NOT NULL, key TEXT NOT NULL, "
        "value TEXT NOT NULL, PRIMARY KEY (session_id, key))",
        f"CREATE TABLE IF NOT EXISTS approvals (id {pk}, session_id TEXT NOT NULL, kind TEXT NOT NULL, "
        f"payload TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending', {ts})",
    ]


# ------------------------------------------------------------------ SQLite
if not USE_PG:
    DB_PATH = os.getenv("DB_PATH") or (
        "/tmp/assistant.db" if ON_VERCEL else os.path.join(os.path.dirname(os.path.abspath(__file__)), "assistant.db")
    )
    _conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    _conn.row_factory = sqlite3.Row
    for _stmt in _schema():
        _conn.execute(_stmt)
    _conn.commit()


# ------------------------------------------------------------------ Postgres
_pg = None
_pg_ready = False


def _clean_url(url):
    """Drop URL params libpq rejects (some hosts and ORMs add them)."""
    parts = urlsplit(url)
    keep = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
            if k.lower() not in {"supa", "pgbouncer", "schema", "connection_limit"}]
    return urlunsplit(parts._replace(query=urlencode(keep)))


def _pg_sql(sql):
    sql = sql.replace("?", "%s")
    return re.sub(r"\bLIKE\b", "ILIKE", sql)  # SQLite LIKE is case-insensitive; Postgres needs ILIKE


def _pg_conn():
    """Return a live connection, (re)connecting and creating tables when needed."""
    global _pg, _pg_ready
    import psycopg
    from psycopg.rows import dict_row

    if _pg is None or _pg.closed or _pg.broken:
        _pg = psycopg.connect(
            _clean_url(_URL), autocommit=True, row_factory=dict_row,
            prepare_threshold=None,  # safe with pooled (pgbouncer) connections
            connect_timeout=10,
        )
        _pg_ready = False
    if not _pg_ready:
        for stmt in _schema():
            try:
                _pg.execute(stmt)
            except (psycopg.errors.UniqueViolation, psycopg.errors.DuplicateTable):
                pass  # another instance created it at the same moment
        _pg_ready = True
    return _pg


def _run_pg(sql, params, mode):
    global _pg
    import psycopg

    q = _pg_sql(sql) + (" RETURNING id" if mode == "id" else "")
    for attempt in (1, 2):
        try:
            with _pg_conn().cursor() as cur:
                cur.execute(q, params)
                if mode == "all":
                    return cur.fetchall()
                if mode == "id":
                    return cur.fetchone()["id"]
                return None
        except (psycopg.OperationalError, psycopg.InterfaceError):
            # Neon suspends idle databases and Vercel freezes instances: reconnect once.
            try:
                if _pg is not None:
                    _pg.close()
            except Exception:
                pass
            _pg = None
            if attempt == 2:
                raise


def _run(sql, params, mode):
    with _lock:
        if USE_PG:
            return _run_pg(sql, tuple(params), mode)
        cur = _conn.execute(sql, params)
        _conn.commit()
        if mode == "all":
            return [dict(r) for r in cur.fetchall()]
        if mode == "id":
            return cur.lastrowid
        return None


# ------------------------------------------------------------------ public API
def execute(sql, params=()):
    """INSERT/UPDATE/DELETE where the new id is not needed."""
    _run(sql, params, "none")


def insert(sql, params=()):
    """INSERT into a table with an `id` column; returns the new id."""
    return _run(sql, params, "id")


def query(sql, params=()):
    return _run(sql, params, "all")


def query_one(sql, params=()):
    rows = query(sql, params)
    return rows[0] if rows else None
