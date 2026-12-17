"""Laufzeit-Verdrahtung des Pools (Phase 11e): setzt alle Bausteine zu einer laufenden Anwendung zusammen.

Architektur-Entscheidung (Korrektur gegenueber Phase 2): Stratum und Backend laufen in EINEM Prozess (`pool`-Container
neben dem `node`-Container). Die Regel "der Blockweg haengt nicht an Datenbank oder Oberflaeche" bleibt erhalten:
Datenbank und Oberflaeche werden nur ueber nicht blockierende Warteschlangen (EventSink) und Callbacks erreicht,
ein Fehler dort stoert das Pruefen und Einreichen von Bloecken nie.

Auszahladresse: Wird sie geaendert oder entfernt, werden ALLE bisherigen Jobs sofort ungueltig (neuer Job mit
clean_jobs bzw. Registry geleert). So kann kein Block mehr an die alte Adresse gehen.
"""
from __future__ import annotations

import asyncio
import logging
import os
import time
from typing import Any, Callable

from xecpool.job_factory import CoinbaseJobFactory
from xecpool.jobs import JobDispatcher, JobRegistry
from xecpool.miners import MinerRegistry, fanout
from xecpool.shares import ShareValidator
from xecpool.stratum_server import StratumServer
from xecpool.submitter import BlockJournal, BlockSubmitter
from xecpool.template_manager import TemplateManager
from xecpool.vardiff import VarDiffController, VarDiffManager
from xeccommon.rpc import RpcClient

from .backup import create_backup
from .db import Database
from .events import EventSink
from .node_status import fetch_node_status
from .pool_control import LocalPoolControl
from .service import ApiService
from .settings import DEFAULTS, NODE_TUNING_ENV, SettingsStore, stratum_config, vardiff_config, write_node_tuning
from .ws import Hub, Publisher

log = logging.getLogger("xecpool.runtime")

VARDIFF_KEYS = {"diff_mode", "start_difficulty", "min_difficulty", "max_difficulty", "unlimited_max_difficulty",
                "target_share_time", "retarget_interval", "max_step", "variance", "min_shares", "ema_alpha",
                "round_power_of_two", "honor_suggested"}
DEFAULT_INTERVALS = {"node_poll": 5.0, "poll_status": 30.0, "save_miners": 30.0, "prune": 3600.0, "backup": 86400.0,
                     "sink_flush": 1.0, "publish": 2.0}


class _FactoryProxy:
    """Dispatcher und Runtime teilen sich diese Huelle, damit die Factory ersetzt werden kann."""

    def __init__(self) -> None:
        self.current: CoinbaseJobFactory | None = None

    def build(self, *a: Any, **kw: Any):
        if self.current is None:
            raise RuntimeError("no payout address configured")
        return self.current.build(*a, **kw)


class PoolRuntime:
    def __init__(self, data_dir: str, rpc: RpcClient, *, secrets_dir: str | None = None, listen_host: str = "0.0.0.0",
                 stratum_port_override: int | None = None, clock: Callable[[], float] = time.time,
                 intervals: dict[str, float] | None = None, env: dict | None = None):
        self.data_dir, self.rpc, self.clock = data_dir, rpc, clock
        self.secrets_dir = secrets_dir or os.path.join(data_dir, "secrets")
        self.listen_host, self.port_override, self.env = listen_host, stratum_port_override, env
        self.iv = {**DEFAULT_INTERVALS, **(intervals or {})}
        self.running = False
        self.started_at = 0.0
        self.node: dict = {"state": "offline"}
        self.payout = None
        self._tasks: list[asyncio.Task] = []
        self._stopping = False

    # ------------------------------------------------------------------ Aufbau
    async def start(self) -> "PoolRuntime":
        os.makedirs(self.data_dir, exist_ok=True)
        self.db = Database(os.path.join(self.data_dir, "pool.db")).open()
        self.settings_store = SettingsStore(self.db, self.clock)
        self.cfg = self.settings_store.get_all()                      # zwischengespeichert: der Mining-Pfad fragt nie die DB
        try:                                                         # Werte aus aelteren Versionen (nur gespeichert, nie an die Node gegeben) nachtragen
            write_node_tuning(self.secrets_dir, {k: 1 for k in NODE_TUNING_ENV if self.cfg.get(k) != DEFAULTS[k]}, self.cfg)
        except OSError:
            log.exception("could not write node tuning file")
        try:                                                         # Rest aus Version <= 0.1.x: es gibt kein Passwort mehr
            os.remove(os.path.join(self.secrets_dir, "setup-code"))
        except OSError:
            pass
        self.sink = EventSink(self.db, lambda: self.cfg, clock=self.clock)
        self.miners = MinerRegistry(clock=self.clock)
        self.sink.load_round()
        self.miners.import_state(self.sink.load_miners())
        self.hub = Hub()
        self.payout = self._payout_from_settings()

        self.job_registry = JobRegistry()
        self.factory_proxy = _FactoryProxy()
        self._make_factory()
        self.dispatcher = JobDispatcher(self.factory_proxy, self._broadcast, self.job_registry, clock=self.clock)
        self.manager = TemplateManager(self.rpc, self.cfg["network"], self._on_template)
        scfg = stratum_config(self.cfg, self.listen_host)
        if self.port_override is not None:
            scfg.port = self.port_override
        self.server = StratumServer(scfg, registry=self.job_registry,
                                    on_event=fanout(self.miners.on_event, self.sink.on_event, self._on_server_event))
        self.vardiff = VarDiffManager(self.server, VarDiffController(vardiff_config(self.cfg)), clock=self.clock)
        self.submitter = BlockSubmitter(
            self.rpc, chain=self.cfg["network"], journal=BlockJournal(os.path.join(self.data_dir, "blocks.jsonl")),
            on_event=fanout(self.sink.on_block_event, self.miners.on_block_event, self._on_block_event),
            on_accepted=self._on_block_accepted, clock=self.clock)
        self.submitter.recover()
        self.validator = ShareValidator(
            self.job_registry, on_share=fanout(self.miners.on_share, self.vardiff.on_share, self.sink.on_share),
            on_block=self.submitter.handle_candidate, clock=self.clock)
        self.server.share_handler = self.validator
        self.control = LocalPoolControl(self)
        self.service = ApiService(db=self.db, settings=self.settings_store, pool=self.control,
                                  node_status=self._node_status, sink=self.sink, node_rpc=self.rpc,
                                  backup_dir=os.path.join(self.data_dir, "backups"), clock=self.clock, env=self.env)
        self.publisher = Publisher(self.hub, self.service.overview, self.iv["publish"])

        self.started_at, self.running = self.clock(), True
        await self.sink.start(self.iv["sink_flush"])
        await self.server.start()
        await self.vardiff.start()
        await self.dispatcher.start()
        await self.manager.start()
        await self.publisher.start()
        for coro in (self._node_loop, self._status_loop, self._save_loop, self._prune_loop, self._backup_loop):
            self._tasks.append(asyncio.create_task(coro()))
        return self

    async def stop(self) -> None:
        if not self.running:
            return
        self._stopping = True
        for t in self._tasks:
            t.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks = []
        await self.publisher.stop()
        await self.manager.stop()
        await self.dispatcher.stop()
        await self.vardiff.stop()
        await self.server.stop()
        try:
            await asyncio.wait_for(self.submitter.wait_idle(), 10)    # laufende Block-Einreichungen nicht abbrechen
        except asyncio.TimeoutError:
            log.error("block submissions still running at shutdown; they are journaled and will be retried on restart")
        self.sink.save_miners(self.miners.export_state())
        await self.sink.stop()                                         # schreibt den Rest
        self.db.close()
        self.running = False

    # ------------------------------------------------------------------ Auszahladresse und Jobs
    def _payout_from_settings(self):
        try:
            return self.settings_store.payout_target(self.cfg)
        except Exception:  # noqa: BLE001 - kaputte Adresse darf den Start nicht verhindern
            log.exception("stored payout address is invalid; mining stays blocked until it is fixed")
            return None

    def _make_factory(self) -> None:
        tag = self.cfg["coinbase_tag"].encode("ascii", "ignore")
        self.factory_proxy.current = CoinbaseJobFactory(self.payout, tag=tag) if self.payout else None

    async def _on_template(self, tpl: Any, kind: str) -> None:
        if self.factory_proxy.current is None:
            return                                   # ohne Auszahladresse werden keine Jobs ausgegeben
        await self.dispatcher.on_template(tpl, kind)

    async def _broadcast(self, job: Any) -> None:
        await self.server.broadcast_job(job)

    async def _renew_jobs(self) -> None:
        """Nach Aenderung der Auszahladresse: alle alten Jobs ungueltig, sofort neuer sauberer Job."""
        self.job_registry.invalidate_all()
        tpl = self.manager.current
        if self.factory_proxy.current is not None and tpl is not None:
            await self.dispatcher.on_template(tpl, "new_block")

    # ------------------------------------------------------------------ Einstellungen live anwenden
    async def apply_settings(self, changed: dict, settings: dict) -> dict:
        self.cfg = dict(settings)
        applied: list[str] = []
        restart: list[str] = []
        if VARDIFF_KEYS & set(changed):
            await self.vardiff.update_config(vardiff_config(self.cfg))
            applied.append("vardiff")
        if {"miner_timeout", "max_miner_connections", "max_connections_per_ip"} & set(changed):
            c = self.server.config
            c.miner_timeout, c.max_connections = self.cfg["miner_timeout"], self.cfg["max_miner_connections"]
            c.max_connections_per_ip = self.cfg["max_connections_per_ip"]
            applied.append("connection limits")
        if "coinbase_tag" in changed:
            self._make_factory()
            applied.append("coinbase tag (next job)")
        if {"payout_address", "network"} & set(changed):
            self.payout = self._payout_from_settings()
            self._make_factory()
            await self._renew_jobs()
            applied.append("payout address (all jobs renewed)")
        if "log_level" in changed:
            logging.getLogger("xecpool").setLevel(self.cfg["log_level"])
            applied.append("log level")
        try:
            write_node_tuning(self.secrets_dir, changed, self.cfg)
        except OSError:
            log.exception("could not write node tuning file")
            applied.append("node settings could NOT be saved for the node (see log)")
        restart = sorted({"network", "stratum_port", "node_dbcache_mb", "node_max_connections", "node_prune_mb"} & set(changed))
        return {"applied": applied, "restart_required": restart}

    # ------------------------------------------------------------------ Ereignisse
    def _on_server_event(self, ev: dict) -> None:
        if ev.get("type") in ("connected", "authorized", "disconnected", "difficulty_changed", "authorize_failed"):
            self.hub.publish("event", ev)

    def _on_block_event(self, ev: dict) -> None:
        self.hub.publish("block", {k: v for k, v in ev.items() if k != "block_hex"})

    async def _on_block_accepted(self, rec: Any) -> None:
        try:
            await self.manager.refresh("block-accepted")       # neue Vorlage sofort, ohne auf den Watchdog zu warten
        except Exception:  # noqa: BLE001
            log.debug("template refresh after accepted block failed", exc_info=True)

    # ------------------------------------------------------------------ Hintergrundlaeufe
    async def _node_status(self) -> dict:
        return dict(self.node)

    async def _node_loop(self) -> None:
        while True:
            try:
                st = await asyncio.to_thread(fetch_node_status, self.rpc, self.clock())
                self.node = st.to_dict()
                self.sink.record_node_status(self.node)
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                log.exception("node status poll failed")
            await asyncio.sleep(self.iv["node_poll"])

    async def _status_loop(self) -> None:
        while True:
            await asyncio.sleep(self.iv["poll_status"])
            try:
                await self.submitter.poll_status()
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                log.exception("block status poll failed")

    async def _save_loop(self) -> None:
        while True:
            await asyncio.sleep(self.iv["save_miners"])
            self.sink.save_miners(self.miners.export_state())

    async def _prune_loop(self) -> None:
        while True:
            await asyncio.sleep(self.iv["prune"])
            try:
                await asyncio.to_thread(self.sink.prune)
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                self.sink.log_error("runtime", "prune failed")

    async def _backup_loop(self) -> None:
        while True:
            await asyncio.sleep(self.iv["backup"])
            try:
                await asyncio.to_thread(create_backup, self.db, os.path.join(self.data_dir, "backups"), keep=14, clock=self.clock)
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                self.sink.log_error("runtime", "automatic backup failed")
