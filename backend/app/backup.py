"""Sicherung und Wiederherstellung (Phase 11c): Datenbank und Konfiguration.

- Datenbank: konsistente Kopie im laufenden Betrieb (SQLite-Backup-API), danach Integritaetspruefung.
  Es bleiben die letzten `keep` Sicherungen.
- Wiederherstellung: Die Sicherung wird VOR dem Ersetzen geprueft (lesbar, Integritaet, bekanntes Schema,
  nicht neuer als dieses Programm). Die aktuelle Datenbank wird vorher gesichert. Die Datenbank-Verbindung
  wird geschlossen und muss danach vom Aufrufer neu geoeffnet werden (dabei laufen ggf. Migrationen).
- Konfiguration: nur Einstellungen als JSON. Keine Passwoerter, keine RPC-Zugangsdaten, keine Schluessel.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import time
from dataclasses import dataclass
from typing import Any, Callable

from .db import Database, DatabaseError
from .migrations import LATEST_VERSION
from .settings import SettingsError, SettingsStore, UpdateResult

CONFIG_FORMAT = "ecash-solo-pool-config"
CONFIG_VERSION = 1
_NAME_RE = re.compile(r"^xec-pool-(\d{8}-\d{6})(?:-\d+)?\.db$")


class BackupError(Exception):
    pass


@dataclass(frozen=True)
class BackupInfo:
    path: str
    name: str
    size: int
    created: float


def _stamp(clock: Callable[[], float]) -> str:
    return time.strftime("%Y%m%d-%H%M%S", time.gmtime(clock()))


def verify_backup(path: str) -> tuple[bool, str, int]:
    """-> (ok, Meldung, Schema-Version). Oeffnet die Datei nur lesend."""
    if not os.path.isfile(path):
        return False, "file not found", 0
    try:
        con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            res = [r[0] for r in con.execute("PRAGMA integrity_check").fetchall()]
            if res != ["ok"]:
                return False, f"integrity check failed: {res[:3]}", 0
            has = con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_migrations'").fetchone()
            if not has:
                return False, "not an eCash Solo Pool database (no schema_migrations table)", 0
            version = int(con.execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0] or 0)
        finally:
            con.close()
    except sqlite3.Error as exc:
        return False, f"not a readable SQLite database: {exc}", 0
    if version < 1:
        return False, "database has no schema version", version
    if version > LATEST_VERSION:
        return False, f"backup schema version {version} is newer than this program supports ({LATEST_VERSION})", version
    return True, "ok", version


def create_backup(db: Database, backup_dir: str, *, keep: int = 14, clock: Callable[[], float] = time.time) -> BackupInfo:
    if keep < 1:
        raise BackupError("keep must be at least 1")
    os.makedirs(backup_dir, exist_ok=True)
    base = f"xec-pool-{_stamp(clock)}"
    path, n = os.path.join(backup_dir, base + ".db"), 1
    while os.path.exists(path):
        path = os.path.join(backup_dir, f"{base}-{n}.db")
        n += 1
    try:
        db.backup_to(path)
    except DatabaseError as exc:
        raise BackupError(str(exc)) from None
    ok, msg, _ = verify_backup(path)
    if not ok:
        os.remove(path)
        raise BackupError(f"backup was created but failed verification: {msg}")
    for old in list_backups(backup_dir)[keep:]:
        os.remove(old.path)
    return BackupInfo(path, os.path.basename(path), os.path.getsize(path), clock())


def list_backups(backup_dir: str) -> list[BackupInfo]:
    if not os.path.isdir(backup_dir):
        return []
    out = []
    for name in os.listdir(backup_dir):
        if _NAME_RE.match(name):
            p = os.path.join(backup_dir, name)
            out.append(BackupInfo(p, name, os.path.getsize(p), os.path.getmtime(p)))
    return sorted(out, key=lambda b: (_NAME_RE.match(b.name).group(1), b.name), reverse=True)


@dataclass(frozen=True)
class RestoreResult:
    restored_from: str
    schema_version: int
    safety_backup: str | None


def restore_backup(db_path: str, backup_path: str, *, current_db: Database | None = None,
                   safety_dir: str | None = None, clock: Callable[[], float] = time.time) -> RestoreResult:
    ok, msg, version = verify_backup(backup_path)
    if not ok:
        raise BackupError(f"refusing to restore: {msg}")
    safety: str | None = None
    if safety_dir and (current_db is not None or os.path.exists(db_path)):
        os.makedirs(safety_dir, exist_ok=True)
        safety = os.path.join(safety_dir, f"xec-pool-before-restore-{_stamp(clock)}.db")
        try:
            if current_db is not None and current_db._conn is not None:
                current_db.backup_to(safety)
            else:
                src = sqlite3.connect(db_path)
                dst = sqlite3.connect(safety)
                try:
                    src.backup(dst)
                finally:
                    src.close(); dst.close()
        except (DatabaseError, sqlite3.Error) as exc:
            raise BackupError(f"could not save the current database before restoring: {exc}") from None
    if current_db is not None:
        current_db.close()
    tmp = db_path + ".restore.tmp"
    try:
        os.makedirs(os.path.dirname(os.path.abspath(db_path)), exist_ok=True)   # frische Installation: Verzeichnis fehlt noch
        src = sqlite3.connect(f"file:{backup_path}?mode=ro", uri=True)
        dst = sqlite3.connect(tmp)
        try:
            src.backup(dst)
        finally:
            src.close(); dst.close()
        for suffix in ("-wal", "-shm"):
            if os.path.exists(db_path + suffix):
                os.remove(db_path + suffix)
        os.replace(tmp, db_path)
    except (sqlite3.Error, OSError) as exc:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise BackupError(f"restore failed: {exc}") from None
    return RestoreResult(backup_path, version, safety)


# -- Konfiguration -----------------------------------------------------------------------
def export_config(store: SettingsStore, clock: Callable[[], float] = time.time) -> dict[str, Any]:
    return {"format": CONFIG_FORMAT, "version": CONFIG_VERSION, "exported_at": clock(), "settings": store.get_all()}


def import_config(store: SettingsStore, data: Any, *, confirm_payout: bool = False, changed_by: str | None = "config-import",
                  node_verifier=None) -> UpdateResult:
    if not isinstance(data, dict) or data.get("format") != CONFIG_FORMAT:
        raise BackupError("not an eCash Solo Pool configuration file")
    if data.get("version") != CONFIG_VERSION:
        raise BackupError(f"unsupported configuration version {data.get('version')!r}")
    settings = data.get("settings")
    if not isinstance(settings, dict):
        raise BackupError("configuration has no settings")
    try:
        return store.update(settings, confirm_payout=confirm_payout, changed_by=changed_by, node_verifier=node_verifier)
    except SettingsError as exc:
        raise BackupError(f"configuration rejected: {exc}") from None


def write_config_backup(store: SettingsStore, directory: str, clock: Callable[[], float] = time.time) -> str:
    os.makedirs(directory, exist_ok=True)
    path = os.path.join(directory, f"xec-pool-config-{_stamp(clock)}.json")
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(export_config(store, clock), fh, indent=2, sort_keys=True)
    os.replace(tmp, path)
    return path
