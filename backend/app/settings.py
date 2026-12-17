"""Anwendungseinstellungen (Phase 11b): strikt validiert, dauerhaft in SQLite, mit Verlauf der Auszahladresse.

Regeln:
- Unbekannte Schluessel, falsche Typen oder Bereichsverletzungen lehnen die GANZE Aenderung ab
  (nichts wird halb angewendet). Fehler kommen feldweise zurueck.
- Die Auszahladresse wird gegen das gewaehlte Netz geprueft. Eine AENDERUNG einer bereits gesetzten
  Adresse braucht `confirm_payout=True` (Bestaetigungsdialog) und wird mit altem/neuem Wert protokolliert.
  Optional gleicht ein `node_verifier` das Script mit `validateaddress` der Node ab.
- Es werden nie private Schluessel oder RPC-Zugangsdaten gespeichert.
"""
from __future__ import annotations

import json
import math
import re
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from xecpool.address import AddressError, PayoutTarget, decode_address
from xecpool.stratum_server import StratumConfig
from xecpool.vardiff import TECH_MAX_DIFFICULTY, TECH_MIN_DIFFICULTY, VarDiffConfig

from .db import Database

DEFAULTS: dict[str, Any] = {
    "payout_address": None, "network": "main",
    "stratum_port": 9877, "pool_hostname": "",
    "diff_mode": "auto", "start_difficulty": 256.0, "min_difficulty": 1.0, "max_difficulty": 1_000_000.0,
    "unlimited_max_difficulty": False, "target_share_time": 15.0, "retarget_interval": 60.0, "max_step": 4.0,
    "variance": 0.4, "min_shares": 8, "ema_alpha": 0.3, "round_power_of_two": True, "honor_suggested": True,
    "miner_timeout": 900.0, "max_miner_connections": 100, "max_connections_per_ip": 32, "coinbase_tag": "/xec-solo/",
    "node_dbcache_mb": 300, "node_max_connections": 40, "node_prune_mb": 0,
    "log_level": "INFO", "share_retention_days": 7, "event_retention_days": 90, "store_accepted_shares": True,
}

# Aenderungen an diesen Schluesseln werden erst nach einem Neustart der jeweiligen Komponente wirksam
RESTART_KEYS = {"network", "stratum_port", "node_dbcache_mb", "node_max_connections", "node_prune_mb"}

_HOST_RE = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9.-]{0,251}[A-Za-z0-9])?$")


class SettingsError(Exception):
    def __init__(self, errors: dict[str, str]):
        super().__init__("; ".join(f"{k}: {v}" for k, v in errors.items()))
        self.errors = errors


def _is_num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _num(lo: float, hi: float, as_int: bool = False):
    def check(v: Any) -> Any:
        if as_int:
            if isinstance(v, bool) or not isinstance(v, int):
                raise ValueError("must be a whole number")
        elif not _is_num(v):
            raise ValueError("must be a number")
        if not lo <= v <= hi:
            raise ValueError(f"must be between {lo:g} and {hi:g}")
        return int(v) if as_int else float(v)
    check.schema = {"type": "integer" if as_int else "number", "min": lo, "max": hi}
    return check


def _bool(v: Any) -> bool:
    if not isinstance(v, bool):
        raise ValueError("must be true or false")
    return v


_bool.schema = {"type": "boolean"}


def _choice(*options: str):
    def check(v: Any) -> str:
        if v not in options:
            raise ValueError(f"must be one of {', '.join(options)}")
        return v
    check.schema = {"type": "choice", "options": list(options)}
    return check


def _host(v: Any) -> str:
    if not isinstance(v, str) or (v != "" and not _HOST_RE.fullmatch(v)):
        raise ValueError("must be empty or a valid host name / IP address")
    return v


_host.schema = {"type": "text", "max_length": 253, "pattern": "host"}


def _tag(v: Any) -> str:
    if not isinstance(v, str) or len(v) > 40 or any(ord(c) < 0x20 or ord(c) > 0x7E for c in v):
        raise ValueError("must be printable ASCII, at most 40 characters")
    return v


_tag.schema = {"type": "text", "max_length": 40, "pattern": "ascii"}


def _payout(v: Any) -> Any:
    if v is None:
        return None
    if not isinstance(v, str) or not v.strip():
        raise ValueError("must be a eCash address or null")
    return v.strip()


_payout.schema = {"type": "address", "nullable": True}

VALIDATORS: dict[str, Callable[[Any], Any]] = {
    "payout_address": _payout, "network": _choice("main", "test", "regtest"),
    "stratum_port": _num(1, 65535, True), "pool_hostname": _host,
    "diff_mode": _choice("auto", "fixed"),
    "start_difficulty": _num(TECH_MIN_DIFFICULTY, TECH_MAX_DIFFICULTY),
    "min_difficulty": _num(TECH_MIN_DIFFICULTY, TECH_MAX_DIFFICULTY),
    "max_difficulty": _num(TECH_MIN_DIFFICULTY, TECH_MAX_DIFFICULTY),
    "unlimited_max_difficulty": _bool, "target_share_time": _num(1, 300), "retarget_interval": _num(5, 3600),
    "max_step": _num(1.1, 1024), "variance": _num(0, 0.9), "min_shares": _num(1, 100, True),
    "ema_alpha": _num(0.05, 1), "round_power_of_two": _bool, "honor_suggested": _bool,
    "miner_timeout": _num(30, 86400), "max_miner_connections": _num(1, 10000, True),
    "max_connections_per_ip": _num(1, 10000, True), "coinbase_tag": _tag,
    "node_dbcache_mb": _num(4, 16384, True), "node_max_connections": _num(1, 1000, True),
    "node_prune_mb": _num(0, 10_000_000, True),
    "log_level": _choice("DEBUG", "INFO", "WARNING", "ERROR"), "share_retention_days": _num(1, 365, True),
    "event_retention_days": _num(1, 3650, True), "store_accepted_shares": _bool,
}
assert set(VALIDATORS) == set(DEFAULTS)

# Beschreibung fuer die Oberflaeche: Typ, Grenzen, Auswahl. Das Formular im Browser wird daraus erzeugt, damit die
# Grenzen nur an EINER Stelle stehen (die Pruefer oben sind die Wahrheit, ein Test gleicht beides ab).
SCHEMA: dict[str, dict[str, Any]] = {k: dict(v.schema, default=DEFAULTS[k], restart=k in RESTART_KEYS)
                                     for k, v in VALIDATORS.items()}


@dataclass
class UpdateResult:
    changed: dict[str, Any] = field(default_factory=dict)
    restart_required: list[str] = field(default_factory=list)
    payout_changed: bool = False
    payout: PayoutTarget | None = None


def vardiff_config(s: dict[str, Any]) -> VarDiffConfig:
    return VarDiffConfig(
        mode=s["diff_mode"], start_difficulty=s["start_difficulty"], min_difficulty=s["min_difficulty"],
        max_difficulty=None if s["unlimited_max_difficulty"] else s["max_difficulty"],
        target_share_time=s["target_share_time"], retarget_interval=s["retarget_interval"], max_step=s["max_step"],
        variance=s["variance"], min_shares=s["min_shares"], ema_alpha=s["ema_alpha"],
        round_power_of_two=s["round_power_of_two"], honor_suggested=s["honor_suggested"])


def stratum_config(s: dict[str, Any], host: str = "0.0.0.0") -> StratumConfig:
    return StratumConfig(host=host, port=s["stratum_port"], initial_difficulty=s["start_difficulty"],
                         max_connections=s["max_miner_connections"], max_connections_per_ip=s["max_connections_per_ip"],
                         miner_timeout=s["miner_timeout"])


class SettingsStore:
    def __init__(self, db: Database, clock: Callable[[], float] = time.time):
        self.db, self._clock = db, clock

    # -- Lesen --------------------------------------------------------------
    def get_all(self) -> dict[str, Any]:
        out = dict(DEFAULTS)
        for row in self.db.query("SELECT key, value FROM settings"):
            if row["key"] in DEFAULTS:
                try:
                    out[row["key"]] = VALIDATORS[row["key"]](json.loads(row["value"]))
                except (ValueError, TypeError):
                    pass            # beschaedigter Wert: Standard verwenden statt abzustuerzen
        return out

    def get(self, key: str) -> Any:
        return self.get_all()[key]

    def payout_target(self, settings: dict[str, Any] | None = None) -> PayoutTarget | None:
        s = settings or self.get_all()
        if not s["payout_address"]:
            return None
        return decode_address(s["payout_address"], s["network"])

    # -- Schreiben --------------------------------------------------------
    def validate_patch(self, patch: dict[str, Any], current: dict[str, Any] | None = None) -> dict[str, Any]:
        """-> bereinigter Patch (nur Schluessel mit geaendertem Wert). Wirft SettingsError mit allen Fehlern."""
        if not isinstance(patch, dict):
            raise SettingsError({"_": "settings must be an object"})
        current = current or self.get_all()
        errors: dict[str, str] = {}
        cleaned: dict[str, Any] = {}
        for key, value in patch.items():
            if key not in VALIDATORS:
                errors[str(key)] = "unknown setting"
                continue
            try:
                cleaned[key] = VALIDATORS[key](value)
            except ValueError as exc:
                errors[key] = str(exc)
        if errors:
            raise SettingsError(errors)
        merged = {**current, **cleaned}
        # Querpruefungen
        try:
            vardiff_config(merged).validate()
        except ValueError as exc:
            # Die Meldungen von VarDiffConfig beginnen mit dem betroffenen Feld, das den Fehler verursacht.
            msg = str(exc)
            first = msg.split(" ", 1)[0]
            errors[{"mode": "diff_mode"}.get(first, first if first in VALIDATORS else "diff_mode")] = msg
        if merged["payout_address"]:
            try:
                decode_address(merged["payout_address"], merged["network"])
            except AddressError as exc:
                errors["payout_address"] = str(exc)
        if errors:
            raise SettingsError(errors)
        return {k: v for k, v in cleaned.items() if current.get(k) != v}

    def update(self, patch: dict[str, Any], *, confirm_payout: bool = False, changed_by: str | None = None,
               node_verifier: Callable[[PayoutTarget], tuple[bool, str]] | None = None) -> UpdateResult:
        current = self.get_all()
        changed = self.validate_patch(patch, current)
        result = UpdateResult(changed=changed)
        merged = {**current, **changed}
        node_ok = 0
        if "payout_address" in changed and changed["payout_address"]:
            target = decode_address(merged["payout_address"], merged["network"])
            if current["payout_address"] and not confirm_payout:
                raise SettingsError({"payout_address": "changing the payout address needs explicit confirmation "
                                                       "(confirm_payout)"})
            if node_verifier is not None:
                ok, why = node_verifier(target)
                if not ok:
                    raise SettingsError({"payout_address": f"the node does not confirm this address: {why}"})
                node_ok = 1
            result.payout, result.payout_changed = target, True
        elif "network" in changed and merged["payout_address"]:
            result.payout = decode_address(merged["payout_address"], merged["network"])
        if not changed:
            return result
        now = self._clock()
        with self.db.transaction() as c:
            for key, value in changed.items():
                c.execute("INSERT INTO settings(key,value,updated_at) VALUES (?,?,?) "
                          "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
                          (key, json.dumps(value), now))
            if result.payout_changed:
                t = result.payout
                c.execute("INSERT INTO payout_history(changed_at,address,previous_address,network,kind,script_hex,"
                          "node_confirmed,changed_by) VALUES (?,?,?,?,?,?,?,?)",
                          (now, t.address, current["payout_address"], t.network, t.kind, t.script_hex, node_ok, changed_by))
        result.restart_required = sorted(k for k in changed if k in RESTART_KEYS)
        return result

    def payout_history(self, limit: int = 50) -> list[dict]:
        return self.db.query("SELECT * FROM payout_history ORDER BY id DESC LIMIT ?", (limit,))


NODE_TUNING_FILE = "node-tuning.env"
NODE_TUNING_ENV = {"node_dbcache_mb": "DBCACHE_MB", "node_max_connections": "MAX_CONNECTIONS", "node_prune_mb": "PRUNE_MB"}


def write_node_tuning(secrets_dir: str, changed: dict, settings: dict) -> list[str]:
    """Schreibt geaenderte Node-Einstellungen in <secrets>/node-tuning.env, das die Node beim Start liest (fb-node/entrypoint.sh).
    Nur Schluessel, die der Nutzer wirklich geaendert hat; alles andere bleibt, wie es im Compose steht.
    Ohne diese Datei haette die Einstellung keine Wirkung: die Node bekommt ihre Werte sonst nur aus dem Compose."""
    import os
    keys = [k for k in NODE_TUNING_ENV if k in changed]
    if not keys:
        return []
    path = os.path.join(secrets_dir, NODE_TUNING_FILE)
    cur: dict[str, str] = {}
    try:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                k, sep, v = line.strip().partition("=")
                if sep and k in NODE_TUNING_ENV.values():
                    cur[k] = v
    except FileNotFoundError:
        pass
    for k in keys:
        cur[NODE_TUNING_ENV[k]] = str(int(settings[k]))
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write("".join(f"{k}={v}\n" for k, v in sorted(cur.items())))
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)
    return keys
