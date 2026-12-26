from __future__ import annotations

import re
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from api.config import get_settings

SCHEMA_PATH = Path(__file__).resolve().parent / "schema.sql"
_sqlite_lock = threading.RLock()


class Database:
    """Thin dual-driver SQL wrapper supporting PostgreSQL (production) and SQLite (local/tests).

    All queries use `?` placeholders; when running on PostgreSQL they are converted to `%s`.
    Transactions on SQLite execute atomically under WAL mode + IMMEDIATE lock so concurrent
    confirmation-id consumption tests accurately reproduce row-level atomicity.
    """

    def __init__(self, database_url: str | None = None) -> None:
        self.database_url = database_url or get_settings().database_url
        self.is_postgres = self.database_url.startswith(("postgres://", "postgresql://"))
        self._sqlite_path: str | None = None
        if not self.is_postgres:
            if self.database_url.startswith("sqlite:///"):
                self._sqlite_path = self.database_url[len("sqlite:///") :]
            else:
                self._sqlite_path = self.database_url
            if self._sqlite_path != ":memory:":
                Path(self._sqlite_path).parent.mkdir(parents=True, exist_ok=True)
        self._pg_pool: Any = None

    def _adapt_sql(self, sql: str) -> str:
        if self.is_postgres:
            # Replace `?` placeholders outside single-quoted literals.
            out: list[str] = []
            in_quote = False
            for ch in sql:
                if ch == "'":
                    in_quote = not in_quote
                if ch == "?" and not in_quote:
                    out.append("%s")
                else:
                    out.append(ch)
            return "".join(out)
        return sql

    def _open_sqlite(self) -> sqlite3.Connection:
        assert self._sqlite_path is not None
        conn = sqlite3.connect(
            self._sqlite_path,
            timeout=30.0,
            check_same_thread=False,
            isolation_level=None,
        )
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        if self._sqlite_path != ":memory:":
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("PRAGMA busy_timeout = 30000")
        return conn

    def _open_postgres(self) -> Any:
        import psycopg
        from psycopg.rows import dict_row

        # Supabase transaction pooling does not support prepared statements.
        return psycopg.connect(
            self.database_url,
            row_factory=dict_row,
            autocommit=False,
            prepare_threshold=None,
        )

    @contextmanager
    def transaction(self, immediate: bool = False) -> Iterator[_Session]:
        if self.is_postgres:
            conn = self._open_postgres()
            try:
                session = _Session(conn, is_postgres=True, adapter=self._adapt_sql)
                yield session
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()
        else:
            with _sqlite_lock:
                conn = self._open_sqlite()
                try:
                    conn.execute("BEGIN IMMEDIATE" if immediate else "BEGIN")
                    session = _Session(conn, is_postgres=False, adapter=self._adapt_sql)
                    yield session
                    conn.execute("COMMIT")
                except Exception:
                    if conn.in_transaction:
                        conn.execute("ROLLBACK")
                    raise
                finally:
                    conn.close()

    def init_schema(self) -> None:
        ddl = SCHEMA_PATH.read_text(encoding="utf-8")
        statements = [s.strip() for s in ddl.split(";") if s.strip()]
        with self.transaction(immediate=True) as tx:
            for stmt in statements:
                # Strip leading comment lines check
                non_comment = re.sub(r"(?m)^--.*$", "", stmt).strip()
                if non_comment:
                    tx.execute(stmt)


class _Session:
    def __init__(self, conn: Any, is_postgres: bool, adapter: Any) -> None:
        self._conn = conn
        self._is_postgres = is_postgres
        self._adapt = adapter

    def execute(self, sql: str, params: tuple[Any, ...] | list[Any] = ()) -> _Result:
        q = self._adapt(sql)
        cur = self._conn.cursor()
        cur.execute(q, tuple(params))
        return _Result(cur, self._is_postgres)

    def fetchone(self, sql: str, params: tuple[Any, ...] | list[Any] = ()) -> dict[str, Any] | None:
        return self.execute(sql, params).fetchone()

    def fetchall(self, sql: str, params: tuple[Any, ...] | list[Any] = ()) -> list[dict[str, Any]]:
        return self.execute(sql, params).fetchall()


class _Result:
    def __init__(self, cur: Any, is_postgres: bool) -> None:
        self._cur = cur
        self._is_postgres = is_postgres

    @property
    def rowcount(self) -> int:
        return int(self._cur.rowcount or 0)

    def fetchone(self) -> dict[str, Any] | None:
        row = self._cur.fetchone()
        if row is None:
            return None
        return dict(row)

    def fetchall(self) -> list[dict[str, Any]]:
        rows = self._cur.fetchall()
        return [dict(r) for r in rows]


_default_db: Database | None = None
_pinned_override: bool = False


def get_db() -> Database:
    global _default_db
    if _pinned_override and _default_db is not None:
        return _default_db
    url = get_settings().database_url
    if _default_db is None or _default_db.database_url != url:
        _default_db = Database(url)
    return _default_db


def reset_default_db(db: Database | None = None) -> None:
    global _default_db, _pinned_override
    _default_db = db
    _pinned_override = db is not None
