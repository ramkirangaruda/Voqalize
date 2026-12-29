"""The database, behind one small interface.

Two engines:

* **PostgreSQL + PostGIS** (production): ``DATABASE_URL=postgresql://...``. Roads, reports,
  trips and GPS points live here, with spatial indexes. A free Neon database works.
* **SQLite** (local runs and most tests): no URL, no setup. Same tables, no spatial extras.

Both run the same numbered migrations from ``backend/migrations``. ``NNNN_name.sql`` runs on
both engines; ``NNNN_name.pg.sql`` runs on PostgreSQL only (PostGIS columns and indexes).
In a migration, ``{pk}`` becomes the engine's auto-numbering primary key.

The rest of the app writes ordinary SQL with ``?`` placeholders and reads rows by name
or position; this module translates for PostgreSQL.
"""

from __future__ import annotations

import os
import re
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Iterable

from loguru import logger

MIGRATIONS = Path(__file__).resolve().parents[1] / "migrations"


class Row(dict):
    """A row readable by column name (``row["km"]``) or position (``row[0]``)."""

    def __getitem__(self, key: Any) -> Any:
        if isinstance(key, int):
            return list(self.values())[key]
        return super().__getitem__(key)


class Result:
    def __init__(self, cur: Any, names: list[str] | None = None) -> None:
        self._cur = cur

    def fetchone(self) -> Row | None:
        return self._cur.fetchone()

    def fetchall(self) -> list[Row]:
        return self._cur.fetchall()

    @property
    def rowcount(self) -> int:
        return self._cur.rowcount


def _sqlite_row(cursor: sqlite3.Cursor, values: tuple) -> Row:
    return Row(zip([c[0] for c in cursor.description], values))


class Db:
    """Common behaviour. Subclasses provide ``_open`` and ``_translate``."""

    kind = "sqlite"

    def __init__(self, target: str) -> None:
        self.target = target
        self._lock = threading.RLock()
        self._conn: Any = None
        self._open()
        self.migrate()

    # ─── public ───────────────────────────────────────────────────────

    def execute(self, sql: str, params: Iterable | None = None) -> Result:
        sql = self._translate(sql, params is not None)
        with self._lock:
            for attempt in (1, 2):
                try:
                    if self.kind == "postgres":
                        cur = self._conn.cursor()
                        # psycopg reads % in the SQL only when parameters are passed at all.
                        cur.execute(sql, tuple(params) if params is not None else None)
                    else:
                        cur = self._conn.execute(sql, tuple(params) if params is not None else ())
                    return Result(cur)
                except Exception as exc:
                    if attempt == 1 and self._is_connection_error(exc):
                        logger.warning("database connection lost ({}); reconnecting", exc)
                        self._reopen()
                        continue
                    self._rollback()
                    raise

    def insert_many(self, table: str, columns: list[str], rows: list[tuple]) -> None:
        """Insert many rows in a few statements (one round trip per chunk, not per row)."""
        if not rows:
            return
        per = max(1, 800 // len(columns))  # stays under SQLite's 999-variable limit
        one = "(" + ",".join("?" * len(columns)) + ")"
        for i in range(0, len(rows), per):
            chunk = rows[i : i + per]
            flat = [v for r in chunk for v in r]
            self.execute(f"INSERT INTO {table} ({', '.join(columns)}) VALUES " + ",".join([one] * len(chunk)), flat)
        self.commit()

    def commit(self) -> None:
        if self.kind == "postgres":
            return  # autocommit
        with self._lock:
            try:
                self._conn.commit()
            except Exception as exc:
                if self._is_connection_error(exc):
                    logger.warning("database connection lost on commit: {}", exc)
                    self._reopen()
                    return
                raise

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.close()
            except Exception:
                pass

    # ─── migrations ───────────────────────────────────────────────────

    def migrate(self) -> list[str]:
        """Apply every migration not yet applied. Returns the versions applied now."""
        applied_now: list[str] = []
        with self._lock:
            self.execute("CREATE TABLE IF NOT EXISTS schema_migrations (version TEXT PRIMARY KEY, applied_at DOUBLE PRECISION)")
            self.commit()
            done = {r["version"] for r in self.execute("SELECT version FROM schema_migrations").fetchall()}
            for path in sorted(MIGRATIONS.glob("*.sql")):
                pg_only = path.name.endswith(".pg.sql")
                if pg_only and self.kind != "postgres":
                    continue
                version = path.name.split(".")[0]
                if version in done:
                    continue
                sql = path.read_text(encoding="utf-8").replace("{pk}", self._pk)
                for stmt in _split(sql):
                    self.execute(stmt)
                self.execute("INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?)", (version, time.time()))
                self.commit()
                applied_now.append(version)
                logger.info("database: applied migration {}", version)
        return applied_now

    # ─── engine-specific (overridden) ─────────────────────────────────

    _pk = "INTEGER PRIMARY KEY AUTOINCREMENT"

    def _open(self) -> None:
        self._conn = sqlite3.connect(self.target, check_same_thread=False)
        self._conn.row_factory = _sqlite_row

    def _reopen(self) -> None:
        self.close()
        self._open()

    def _rollback(self) -> None:
        try:
            self._conn.rollback()
        except Exception:
            pass

    def _translate(self, sql: str, has_params: bool) -> str:
        return sql

    def _is_connection_error(self, exc: Exception) -> bool:
        return False


def _tls(url: str) -> dict:
    """``sslmode=require`` (what Neon's page gives you) encrypts but accepts any certificate, so
    someone on the way could pose as the database. For Neon, whose certificates come from a public
    authority, check them too. ``DB_TLS_VERIFY=0`` turns this off."""
    from psycopg.conninfo import conninfo_to_dict

    c = conninfo_to_dict(url)
    host = str(c.get("host") or "")
    if os.environ.get("DB_TLS_VERIFY") == "0" or not host.endswith((".neon.tech", ".neon.build")) or c.get("sslmode") == "verify-full":
        return {}
    import certifi

    return {"sslmode": "verify-full", "sslrootcert": certifi.where()}


class PgDb(Db):
    kind = "postgres"
    _pk = "BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY"

    def _open(self) -> None:
        import psycopg

        def row_factory(cursor: Any):
            names = [c.name for c in cursor.description] if cursor.description else []

            def make(values: Any) -> Row:
                return Row(zip(names, values))

            return make

        self._psycopg = psycopg
        # Autocommit: every statement stands alone, so no connection sits "idle in transaction"
        # (which would keep a serverless database awake and block schema changes).
        self._conn = psycopg.connect(self.target, **_tls(self.target), row_factory=row_factory, connect_timeout=15, autocommit=True)
        # Serverless Postgres (Neon free) may have been asleep: the first connect can be slow.

    def _translate(self, sql: str, has_params: bool) -> str:
        if not has_params:
            return sql
        # psycopg uses %s for parameters, so a literal % (LIKE '%x%') must be doubled.
        return sql.replace("%", "%%").replace("?", "%s")

    def _is_connection_error(self, exc: Exception) -> bool:
        p = self._psycopg
        return isinstance(exc, (p.OperationalError, p.InterfaceError)) or self._conn.closed

    def copy_rows(self, table: str, columns: list[str], rows: Iterable[tuple]) -> int:
        """Fast bulk insert (COPY). PostgreSQL only."""
        n = 0
        with self._lock, self._conn.cursor() as cur:
            with cur.copy(f"COPY {table} ({', '.join(columns)}) FROM STDIN") as cp:
                for r in rows:
                    cp.write_row(r)
                    n += 1
        self.commit()
        return n


def _split(sql: str) -> list[str]:
    """Split a migration into statements. Statements end at a semicolon at the end of a line;
    ``--`` comment lines are dropped."""
    lines = [ln for ln in sql.splitlines() if not ln.strip().startswith("--")]
    out, cur = [], []
    for ln in lines:
        cur.append(ln)
        if ln.rstrip().endswith(";"):
            stmt = "\n".join(cur).strip().rstrip(";").strip()
            if stmt:
                out.append(stmt)
            cur = []
    tail = "\n".join(cur).strip()
    if tail:
        out.append(tail)
    return out


def connect(target: str | None = None) -> Db:
    """Open the database named by ``SAATHI_FORCE_DB`` (tests), else ``target``, else
    ``DATABASE_URL``, else an in-memory SQLite."""
    url = os.environ.get("SAATHI_FORCE_DB") or target or os.environ.get("DATABASE_URL") or ":memory:"
    if re.match(r"postgres(ql)?://", url):
        return PgDb(url)
    return Db(url)
