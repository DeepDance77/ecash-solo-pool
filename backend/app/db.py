"""SQLite-Datenbankschicht (Phase 11). Nur Python-Standardbibliothek.

- WAL-Modus, Fremdschluessel an, Busy-Timeout. Eine Verbindung, durch eine Sperre geschuetzt
  (aus asyncio ueber asyncio.to_thread nutzbar).
- Versionierte Migrationen in einer Transaktion je Migration. Vor dem Migrieren einer bestehenden
  Datenbank wird eine Sicherungskopie angelegt.
- Eine Datenbank mit NEUEREM Schema als dieser Code wird nicht angeruehrt (Downgrade-Schutz).
- Die Blockchain liegt ausschliesslich bei der eCash-Node, nie hier.
"""
from __future__ import annotations

import logging
import os
import sqlite3
import threading
import time
from contextlib import contextmanager
from typing import Any, Iterable, Iterator

from .migrations import LATEST_VERSION, MIGRATIONS

log = logging.getLogger("xecpool.db")


class DatabaseError(Exception):
    pass


class Database:
    def __init__(self, path: str, *, migrations=MIGRATIONS, backup_before_migrate: bool = True):
        self.path = path
        self.migrations = migrations
        self.backup_before_migrate = backup_before_migrate
        self._conn: sqlite3.Connection | None = None
        self._lock = threading.RLock()

    # -- Lebenszyklus ------------------------------------------------------
    def open(self) -> "Database":
        with self._lock:
            if self._conn is not None:
                return self
            if self.path != ":memory:":
                os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)
            try:
                conn = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None, timeout=5.0)
                conn.row_factory = sqlite3.Row
                conn.execute("PRAGMA foreign_keys=ON")
                conn.execute("PRAGMA busy_timeout=5000")
                if self.path != ":memory:":
                    conn.execute("PRAGMA journal_mode=WAL")
                    conn.execute("PRAGMA synchronous=NORMAL")
            except sqlite3.Error as exc:
                raise DatabaseError(f"cannot open database {self.path!r}: {exc}") from None
            self._conn = conn
            try:
                self._migrate()
            except Exception:
                self.close()
                raise
        return self

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                try:
                    self._conn.close()
                finally:
                    self._conn = None

    def __enter__(self) -> "Database":
        return self.open()

    def __exit__(self, *exc: Any) -> None:
        self.close()

    @property
    def conn(self) -> sqlite3.Connection:
        if self._conn is None:
            raise DatabaseError("database is not open")
        return self._conn

    # -- Migrationen --------------------------------------------------------
    def schema_version(self) -> int:
        with self._lock:
            has = self.conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_migrations'").fetchone()
            if not has:
                return 0
            row = self.conn.execute("SELECT MAX(version) AS v FROM schema_migrations").fetchone()
            return int(row["v"] or 0)

    def _migrate(self) -> None:
        current = self.schema_version()
        known = max((m[0] for m in self.migrations), default=0)
        if current > known:
            raise DatabaseError(f"database schema version {current} is newer than this program supports "
                                f"({known}); refusing to touch it (update the application)")
        pending = [m for m in self.migrations if m[0] > current]
        if not pending:
            return
        if current > 0 and self.backup_before_migrate and self.path != ":memory:":
            self.backup_to(f"{self.path}.pre-migration-v{current}")
        self.conn.execute("CREATE TABLE IF NOT EXISTS schema_migrations "
                          "(version INTEGER PRIMARY KEY, name TEXT NOT NULL, applied_at REAL NOT NULL)")
        for version, name, statements in sorted(pending):
            try:
                self.conn.execute("BEGIN IMMEDIATE")
                for stmt in statements:
                    self.conn.execute(stmt)
                self.conn.execute("INSERT INTO schema_migrations(version, name, applied_at) VALUES (?,?,?)",
                                  (version, name, time.time()))
                self.conn.execute("COMMIT")
            except sqlite3.Error as exc:
                self.conn.execute("ROLLBACK")
                raise DatabaseError(f"migration {version} ({name}) failed and was rolled back: {exc}") from None
            log.info("applied migration %s: %s", version, name)

    # -- Zugriff --------------------------------------------------------------
    def execute(self, sql: str, params: Iterable[Any] = ()) -> int:
        with self._lock:
            try:
                cur = self.conn.execute(sql, tuple(params))
                return cur.lastrowid if cur.lastrowid else cur.rowcount
            except sqlite3.Error as exc:
                raise DatabaseError(str(exc)) from None

    def executemany(self, sql: str, rows: Iterable[Iterable[Any]]) -> int:
        with self._lock:
            try:
                return self.conn.executemany(sql, [tuple(r) for r in rows]).rowcount
            except sqlite3.Error as exc:
                raise DatabaseError(str(exc)) from None

    def query(self, sql: str, params: Iterable[Any] = ()) -> list[dict]:
        with self._lock:
            try:
                return [dict(r) for r in self.conn.execute(sql, tuple(params)).fetchall()]
            except sqlite3.Error as exc:
                raise DatabaseError(str(exc)) from None

    def query_one(self, sql: str, params: Iterable[Any] = ()) -> dict | None:
        rows = self.query(sql, params)
        return rows[0] if rows else None

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """Atomar: bei einer Ausnahme wird alles zurueckgerollt."""
        with self._lock:
            conn = self.conn
            conn.execute("BEGIN IMMEDIATE")
            try:
                yield conn
            except BaseException:
                conn.execute("ROLLBACK")
                raise
            else:
                conn.execute("COMMIT")

    # -- Wartung --------------------------------------------------------------
    def integrity_check(self) -> tuple[bool, list[str]]:
        with self._lock:
            rows = [r[0] for r in self.conn.execute("PRAGMA integrity_check").fetchall()]
        return rows == ["ok"], rows

    def backup_to(self, dest: str) -> None:
        """Konsistente Kopie im laufenden Betrieb (SQLite-Backup-API)."""
        os.makedirs(os.path.dirname(os.path.abspath(dest)), exist_ok=True)
        tmp = dest + ".tmp"
        if os.path.exists(tmp):
            os.remove(tmp)
        with self._lock:
            dst = sqlite3.connect(tmp)
            try:
                self.conn.backup(dst)
            except sqlite3.Error as exc:
                dst.close()
                os.remove(tmp)
                raise DatabaseError(f"backup failed: {exc}") from None
            dst.close()
        os.replace(tmp, dest)

    def vacuum(self) -> None:
        with self._lock:
            self.conn.execute("VACUUM")

    def table_counts(self) -> dict[str, int]:
        names = [r["name"] for r in self.query("SELECT name FROM sqlite_master WHERE type='table' "
                                                 "AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        return {n: self.query_one(f'SELECT COUNT(*) AS c FROM "{n}"')["c"] for n in names}


__all__ = ["Database", "DatabaseError", "LATEST_VERSION"]
