"""API-Dienst (Phase 11d). Framework-unabhaengig: alle Methoden nehmen und liefern einfache Python-Daten
und werfen `ApiError`. Die HTTP-Schicht (FastAPI) ist nur ein Transport darum herum.

Der Dienst kennt den laufenden Pool nur ueber das Interface `PoolControl`. So laeuft er sowohl im selben
Prozess als auch ueber eine interne HTTP-Verbindung zum Stratum-Container.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import time
from typing import Any, Awaitable, Callable, Protocol

from xecpool.address import verify_with_node
from xeccommon.units import format_xec
from xecpool.submitter import MATURITY

from . import __version__, backup as backup_mod
from .db import Database, DatabaseError
from .events import EventSink
from .netinfo import ROUTER_HINT, detect_addresses
from .settings import RESTART_KEYS, SCHEMA, SettingsError, SettingsStore

BACKUP_NAME_RE = re.compile(r"^xec-pool-\d{8}-\d{6}(?:-\d+)?\.db$")
HASH_RE = re.compile(r"^[0-9a-fA-F]{64}$")
WORKER_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, details: Any = None):
        super().__init__(message)
        self.status, self.code, self.message, self.details = status, code, message, details

    def to_dict(self) -> dict:
        d = {"error": self.code, "message": self.message}
        if self.details is not None:
            d["details"] = self.details
        return d


class PoolControl(Protocol):
    async def status(self) -> dict: ...
    async def miners(self) -> list[dict]: ...
    async def miner_totals(self) -> dict: ...
    async def attempts(self, limit: int) -> list[dict]: ...
    async def apply_settings(self, changed: dict, settings: dict) -> dict: ...


def _int(q: dict, name: str, default: int, lo: int, hi: int) -> int:
    raw = q.get(name)
    if raw in (None, ""):
        return default
    try:
        v = int(raw)
    except (TypeError, ValueError):
        raise ApiError(400, "bad_query", f"{name} must be a whole number") from None
    return min(max(v, lo), hi)


def _need(body: Any, **fields: type) -> dict:
    if not isinstance(body, dict):
        raise ApiError(400, "bad_body", "request body must be a JSON object")
    for name, typ in fields.items():
        if not isinstance(body.get(name), typ) or (typ is not bool and isinstance(body.get(name), bool)):
            raise ApiError(400, "bad_body", f"{name} is required and must be {typ.__name__}")
    return body


class ApiService:
    def __init__(self, *, db: Database, settings: SettingsStore, pool: PoolControl,
                 node_status: Callable[[], Awaitable[dict]], sink: EventSink | None = None, node_rpc: Any = None,
                 backup_dir: str = "backups", db_path: str | None = None, clock: Callable[[], float] = time.time,
                 public_ip_provider: Callable[[], str | None] | None = None, env: dict | None = None):
        self.db, self.settings, self.pool = db, settings, pool
        self.node_status_fn, self.sink, self.node_rpc = node_status, sink, node_rpc
        self.backup_dir, self.db_path = backup_dir, db_path or db.path
        self._clock, self.public_ip_provider, self.env = clock, public_ip_provider, env

    # ------------------------------------------------------------------ Status
    def _payout_info(self, s: dict | None = None) -> dict:
        s = s or self.settings.get_all()
        info: dict[str, Any] = {"configured": bool(s["payout_address"]), "address": s["payout_address"],
                                "network": s["network"], "kind": None, "script_hex": None}
        try:
            t = self.settings.payout_target(s)
        except Exception:  # noqa: BLE001
            t = None
        if t:
            info.update(kind=t.kind, script_hex=t.script_hex)
        return info

    def _block_row(self, r: dict, network: str) -> dict:
        maturity = MATURITY.get(network, 100)
        try:
            history = json.loads(r.get("history") or "[]")
        except ValueError:
            history = []
        conf, status = r.get("confirmations"), r["status"]
        payout = ("mature" if status == "mature" else "immature" if status in ("node_accepted", "network_confirmed") else "none")
        out = {k: r.get(k) for k in ("hash", "height", "prev_hash", "found_at", "worker", "template_id", "reward_units",
                                     "payout_address", "status", "submit_result", "reject_reason", "rpc_code",
                                     "confirmations", "submit_attempts", "updated_at")}
        out.update(reward_xec=format_xec(r["reward_units"]) if isinstance(r.get("reward_units"), int) else None,
                   payout_status=payout, history=history,
                   blocks_to_maturity=(max(0, maturity + 1 - conf) if isinstance(conf, int) and conf > 0 and payout != "none" else None),
                   maturity_confirmations=maturity + 1)
        return out

    def _block_summary(self) -> dict:
        s = self.settings.get_all()
        rows = self.db.query("SELECT status, COUNT(*) AS n FROM blocks GROUP BY status")
        last = self.db.query_one("SELECT * FROM blocks ORDER BY found_at DESC LIMIT 1")
        return {"by_status": {r["status"]: r["n"] for r in rows}, "total": sum(r["n"] for r in rows),
                "last": self._block_row(last, s["network"]) if last else None}

    async def node(self) -> dict:
        node = dict(await self.node_status_fn())
        pool = await self.pool.status()
        tpl = (pool or {}).get("template") or {}
        node.update(next_bits=tpl.get("bits"), next_target=tpl.get("target"), next_reward_units=tpl.get("coinbase_value"),
                    next_reward_xec=format_xec(tpl["coinbase_value"]) if isinstance(tpl.get("coinbase_value"), int) else None,
                    next_miner_units=tpl.get("miner_value"),
                    next_miner_xec=format_xec(tpl["miner_value"]) if isinstance(tpl.get("miner_value"), int) else None,
                    next_minerfund_units=tpl.get("minerfund_value"), next_staking_units=tpl.get("staking_value"),
                    template_height=tpl.get("height"),
                    round_best=self.sink.round_info() if self.sink else None)
        return node

    async def pool_info(self) -> dict:
        s = self.settings.get_all()
        return {"status": await self.pool.status(), "totals": await self.pool.miner_totals(),
                "stratum_port": s["stratum_port"], "blocks": self._block_summary()}

    async def overview(self) -> dict:
        return {"time": self._clock(), "node": await self.node(), "pool": await self.pool_info(),
                "payout": self._payout_info()}

    # ------------------------------------------------------------------ Miner
    async def miners(self) -> dict:
        return {"miners": await self.pool.miners(), "totals": await self.pool.miner_totals()}

    async def miner(self, worker: str) -> dict:
        if not WORKER_RE.fullmatch(worker or ""):
            raise ApiError(400, "bad_worker", "invalid worker name")
        for m in await self.pool.miners():
            if m["worker"] == worker:
                return m
        raise ApiError(404, "not_found", "unknown miner")

    async def attempts(self, query: dict) -> dict:
        return {"attempts": await self.pool.attempts(_int(query, "limit", 50, 1, 200))}

    # ------------------------------------------------------------------ Einstellungen und Auszahladresse
    def get_settings(self) -> dict:
        s = self.settings.get_all()
        return {"version": __version__, "settings": s, "restart_required_keys": sorted(RESTART_KEYS), "schema": SCHEMA, "payout": self._payout_info(s)}

    async def update_settings(self, body: Any, user: str = "admin") -> dict:
        body = _need(body, settings=dict)
        confirm = body.get("confirm_payout", False)
        if not isinstance(confirm, bool):
            raise ApiError(400, "bad_body", "confirm_payout must be true or false")
        verifier = None
        if self.node_rpc is not None:
            rpc = self.node_rpc
            verifier = lambda target: verify_with_node(rpc, target)  # noqa: E731
        try:
            result = await asyncio.to_thread(lambda: self.settings.update(
                body["settings"], confirm_payout=confirm, changed_by=user, node_verifier=verifier))
        except SettingsError as exc:
            status = 409 if any("confirmation" in m for m in exc.errors.values()) else 400
            raise ApiError(status, "invalid_settings", str(exc), exc.errors) from None
        applied: dict[str, Any] = {}
        if result.changed:
            applied = await self.pool.apply_settings(result.changed, self.settings.get_all())
            if self.sink:
                self.sink.on_event({"type": "settings_changed", "time": self._clock(), "keys": sorted(result.changed), "by": user})
                if result.payout_changed:
                    self.sink.on_event({"type": "payout_changed", "time": self._clock(), "by": user,
                                        "address": result.payout.address if result.payout else None})
        restart = sorted(set(result.restart_required) | set((applied or {}).get("restart_required", [])))
        return {"changed": sorted(result.changed), "restart_required": restart, "payout_changed": result.payout_changed,
                "applied": applied, "settings": self.settings.get_all(), "payout": self._payout_info()}

    def get_payout(self) -> dict:
        return {**self._payout_info(), "history": self.settings.payout_history(20),
                "note": "Die Blockbelohnung geht direkt an diese Adresse. Der Pool kennt keine privaten Schluessel."}

    async def set_payout(self, body: Any, user: str = "admin") -> dict:
        body = _need(body, address=str)
        confirm = body.get("confirm", False)
        if not isinstance(confirm, bool):
            raise ApiError(400, "bad_body", "confirm must be true or false")
        out = await self.update_settings({"settings": {"payout_address": body["address"]}, "confirm_payout": confirm}, user)
        return {**out, **self.get_payout()}

    # ------------------------------------------------------------------ Verbindungsdaten fuer Miner
    def connection_info(self, request_host: str | None = None) -> dict:
        s = self.settings.get_all()
        det = detect_addresses(request_host, s["pool_hostname"], self.env)
        host, port = det["recommended_host"], s["stratum_port"]
        env = self.env if self.env is not None else os.environ
        pub = str(env.get("PUBLIC_STRATUM_PORT", "")).strip()          # Docker: der von aussen erreichbare Port kann vom Port im Container abweichen
        if pub.isdigit() and 1 <= int(pub) <= 65535:
            port = int(pub)
        shown = host or "DEINE_POOL_IP"
        addr = (s["payout_address"] or "DEINE_XEC_ADRESSE").split(":", 1)[-1]   # ohne "ecash:": manche Miner-Firmwares mögen den Doppelpunkt nicht
        user, pw = f"{addr}.worker1", "x"
        public_ip = None
        if self.public_ip_provider:
            try:
                public_ip = self.public_ip_provider()
            except Exception:  # noqa: BLE001
                public_ip = None
        url = f"stratum+tcp://{shown}:{port}"
        return {"stratum_port": port, "recommended_host": host, "candidates": det["candidates"],
                "interfaces": det["interfaces"], "stratum_url": url, "username": user, "username_template": f"{addr}.<workername>",
                "password": pw, "public_ip": public_ip,
                "public_ip_note": None if public_ip else "Automatische Ermittlung ist aus (sie braucht einen Abruf bei einem externen Dienst).",
                "router_hint": ROUTER_HINT, "payout_configured": bool(s["payout_address"]),
                "miner_config": {"url": url, "host": shown, "port": port, "user": user, "password": pw,
                                 "text": f"URL:      {url}\nHost:     {shown}\nPort:     {port}\nBenutzer: {user}\nPasswort: {pw}"}}

    # ------------------------------------------------------------------ Bloecke, Shares, Ereignisse
    def blocks(self, query: dict) -> dict:
        limit, offset = _int(query, "limit", 50, 1, 500), _int(query, "offset", 0, 0, 10**9)
        net = self.settings.get("network")
        rows = self.db.query("SELECT * FROM blocks ORDER BY found_at DESC LIMIT ? OFFSET ?", (limit, offset))
        total = self.db.query_one("SELECT COUNT(*) AS n FROM blocks")["n"]
        return {"blocks": [self._block_row(r, net) for r in rows], "total": total, "summary": self._block_summary()}

    def block(self, block_hash: str) -> dict:
        if not HASH_RE.fullmatch(block_hash or ""):
            raise ApiError(400, "bad_hash", "invalid block hash")
        r = self.db.query_one("SELECT * FROM blocks WHERE hash=?", (block_hash.lower(),))
        if r is None:
            raise ApiError(404, "not_found", "unknown block")
        events = self.db.query("SELECT time,type,status,note FROM block_events WHERE hash=? ORDER BY id", (r["hash"],))
        out = self._block_row(r, self.settings.get("network"))
        out.update(events=events, header_hex=r["header_hex"], has_block_hex=bool(r["block_hex"]))
        return out

    def block_diagnostics(self, block_hash: str, query: dict) -> dict:
        """Vollstaendiger Nachweis zu EINEM Blockfund zum Weitergeben (Fehlersuche, Fehlerbericht): Blockzeile, Zeitverlauf,
        Antwort der Node, der Share, der den Block ausgeloest hat (Header, Hash, Targets, Extranonce), und die Pruefung, ob
        Header und Hash zusammenpassen. Der Blockkoerper wird nur auf Wunsch (include_block_hex=1) mitgegeben."""
        d = self.block(block_hash)
        row = self.db.query_one("SELECT block_hex, payout_script FROM blocks WHERE hash=?", (d["hash"],)) or {}
        shares = []
        if d.get("header_hex"):
            shares = self.db.query("SELECT * FROM shares WHERE header_hex=? ORDER BY time LIMIT 5", (d["header_hex"],))
        header_check = None
        if d.get("header_hex") and len(d["header_hex"]) == 160:
            import hashlib
            digest = hashlib.sha256(hashlib.sha256(bytes.fromhex(d["header_hex"])).digest()).digest()[::-1].hex()
            header_check = {"computed_hash": digest, "matches_block_hash": digest == d["hash"]}
        out = {"format": "ecash-solo-pool-block-diagnostics/1", "network": self.settings.get("network"), "block": d,
               "payout_script": row.get("payout_script"), "triggering_shares": shares, "header_check": header_check,
               "note": "Enthaelt keine Zugangsdaten. Der Blockkoerper ist nur mit include_block_hex=1 enthalten."}
        if query.get("include_block_hex") == "1":
            out["block_hex"] = row.get("block_hex")
        return out

    def shares(self, query: dict) -> dict:
        limit, offset = _int(query, "limit", 100, 1, 500), _int(query, "offset", 0, 0, 10**9)
        where, params = [], []
        if query.get("status"):
            if query["status"] not in ("accepted", "rejected", "stale", "duplicate", "block_candidate"):
                raise ApiError(400, "bad_query", "unknown status")
            where.append("status=?"); params.append(query["status"])
        if query.get("worker"):
            if not WORKER_RE.fullmatch(query["worker"]):
                raise ApiError(400, "bad_query", "invalid worker")
            where.append("worker=?"); params.append(query["worker"])
        if query.get("since"):
            try:
                where.append("time>=?"); params.append(float(query["since"]))
            except ValueError:
                raise ApiError(400, "bad_query", "since must be a number") from None
        clause = (" WHERE " + " AND ".join(where)) if where else ""
        cols = ("id,time,worker,session,ip,job_id,height,difficulty,credited_difficulty,nonce,ntime,hash,status,reason,"
                "meets_share_target,meets_network_target")
        rows = self.db.query(f"SELECT {cols} FROM shares{clause} ORDER BY time DESC, id DESC LIMIT ? OFFSET ?", (*params, limit, offset))
        total = self.db.query_one(f"SELECT COUNT(*) AS n FROM shares{clause}", params)["n"]
        return {"shares": rows, "total": total}

    def share(self, share_id: str) -> dict:
        try:
            sid = int(share_id)
        except (TypeError, ValueError):
            raise ApiError(400, "bad_id", "share id must be a number") from None
        r = self.db.query_one("SELECT * FROM shares WHERE id=?", (sid,))
        if r is None:
            raise ApiError(404, "not_found", "unknown share")
        return r

    async def diagnostic_stats(self) -> dict:
        by = {r["status"]: r["n"] for r in self.db.query("SELECT status, COUNT(*) AS n FROM shares GROUP BY status")}
        reasons = {r["reason"]: r["n"] for r in self.db.query(
            "SELECT reason, COUNT(*) AS n FROM shares WHERE status NOT IN ('accepted','block_candidate') "
            "GROUP BY reason ORDER BY n DESC LIMIT 20")}
        net = self.db.query_one("SELECT COUNT(*) AS n FROM shares WHERE meets_network_target=1")["n"]
        blocks = {r["status"]: r["n"] for r in self.db.query("SELECT status, COUNT(*) AS n FROM blocks GROUP BY status")}
        submitted = sum(n for s, n in blocks.items() if s != "candidate")
        status = await self.pool.status()
        return {"stored": {"checked": sum(by.values()), "accepted": by.get("accepted", 0) + by.get("block_candidate", 0),
                           "rejected": sum(n for s, n in by.items() if s not in ("accepted", "block_candidate")),
                           "by_status": by, "rejected_by_reason": reasons, "reached_network_target": net,
                           "block_candidates": sum(blocks.values()), "blocks_submitted": submitted,
                           "blocks_accepted": sum(blocks.get(s, 0) for s in ("node_accepted", "network_confirmed", "mature")),
                           "blocks_rejected": blocks.get("rejected", 0), "blocks_by_status": blocks,
                           "note": "Gespeicherte Daten, begrenzt durch die Aufbewahrungsfrist der Shares."},
                "since_start": (status or {}).get("validator"), "block_submitter": (status or {}).get("submitter")}

    def events(self, query: dict) -> dict:
        limit = _int(query, "limit", 100, 1, 500)
        where, params = [], []
        for col in ("level", "type"):
            if query.get(col):
                where.append(f"{col}=?"); params.append(query[col])
        clause = (" WHERE " + " AND ".join(where)) if where else ""
        return {"events": self.db.query(f"SELECT * FROM pool_events{clause} ORDER BY id DESC LIMIT ?", (*params, limit))}

    def errors(self, query: dict) -> dict:
        return {"errors": self.db.query("SELECT * FROM error_log ORDER BY id DESC LIMIT ?", (_int(query, "limit", 100, 1, 500),))}

    def difficulty(self, miners: list[dict] | None = None) -> dict:
        s = self.settings.get_all()
        keys = ("diff_mode", "start_difficulty", "min_difficulty", "max_difficulty", "unlimited_max_difficulty",
                "target_share_time", "retarget_interval", "max_step", "variance", "min_shares", "ema_alpha")
        recent = self.db.query("SELECT * FROM difficulty_changes ORDER BY id DESC LIMIT 50")
        return {"settings": {k: s[k] for k in keys}, "recent_changes": recent,
                "miners": [{"worker": m["worker"], "share_difficulty": m.get("share_difficulty"),
                            "hashrate_current": m.get("hashrate_current")} for m in (miners or [])]}

    async def difficulty_view(self) -> dict:
        return self.difficulty(await self.pool.miners())

    # ------------------------------------------------------------------ Sicherung
    async def create_backup(self) -> dict:
        try:
            info = await asyncio.to_thread(backup_mod.create_backup, self.db, self.backup_dir, clock=self._clock)
        except backup_mod.BackupError as exc:
            raise ApiError(500, "backup_failed", str(exc)) from None
        return {"name": info.name, "size": info.size}

    def list_backups(self) -> dict:
        return {"backups": [{"name": b.name, "size": b.size, "created": b.created} for b in backup_mod.list_backups(self.backup_dir)]}

    async def restore_backup(self, body: Any) -> dict:
        body = _need(body, name=str)
        if body.get("confirm") is not True:
            raise ApiError(409, "confirmation_required", "restoring replaces ALL current data; send confirm=true")
        if not BACKUP_NAME_RE.fullmatch(body["name"]):
            raise ApiError(400, "bad_name", "invalid backup name")
        path = os.path.join(self.backup_dir, body["name"])
        if not os.path.isfile(path):
            raise ApiError(404, "not_found", "unknown backup")
        try:
            res = await asyncio.to_thread(lambda: backup_mod.restore_backup(
                self.db_path, path, current_db=self.db, safety_dir=os.path.join(self.backup_dir, "before-restore"),
                clock=self._clock))
        except backup_mod.BackupError as exc:
            raise ApiError(400, "restore_failed", str(exc)) from None
        finally:
            if self.db._conn is None:
                self.db.open()                        # Verbindung immer wieder herstellen (fuehrt ggf. Migrationen aus)
        self.db.execute("DELETE FROM sessions")      # Passwort und Sitzungen stammen aus dem Backup: alle neu anmelden
        return {"restored": body["name"], "schema_version": res.schema_version,
                "safety_backup": os.path.basename(res.safety_backup) if res.safety_backup else None,
                "message": "restored; settings and the admin password are now those of the backup, please log in again; "
                           "restart the pool to apply the restored settings"}

    def export_config(self) -> dict:
        return backup_mod.export_config(self.settings, self._clock)

    async def import_config(self, body: Any, user: str = "admin") -> dict:
        _need(body, format=str)
        confirm = body.get("confirm_payout", False) is True
        try:
            res = await asyncio.to_thread(lambda: backup_mod.import_config(self.settings, body.get("config", body),
                                                                            confirm_payout=confirm, changed_by=user))
        except backup_mod.BackupError as exc:
            raise ApiError(400, "import_failed", str(exc)) from None
        applied = await self.pool.apply_settings(res.changed, self.settings.get_all()) if res.changed else {}
        return {"changed": sorted(res.changed), "payout_changed": res.payout_changed, "applied": applied,
                "restart_required": sorted(set(res.restart_required) | set((applied or {}).get("restart_required", [])))}

    # ------------------------------------------------------------------ Gesundheit
    async def health(self) -> dict:
        ok, msgs = self.db.integrity_check()
        node = await self.node_status_fn()
        pool = await self.pool.status()
        return {"ok": bool(ok), "version": __version__, "database": {"ok": ok, "version": self.db.schema_version()},
                "node": {"state": node.get("state"), "mining_ready": node.get("mining_ready")},
                "pool": {"running": (pool or {}).get("running")}}
