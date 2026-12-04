"""Jobs, Job-Registry und Verteilung (Phase 5).

Der JOB-AUFBAU (Coinbase, Merkle-Zweig) folgt in Phase 6/7 ueber das Interface `JobFactory`.
Hier: Datentyp, Verwaltung veralteter Jobs und Verteilung an die Miner.

Stale-Regeln:
- Jobs mit clean_jobs=True (neuer Block) machen ALLE aelteren Jobs ungueltig, ein spaeter
  eingereichter Share dazu ist 'stale' (kein Blockfund moeglich, der Vorgaenger hat sich geaendert).
- Jobs mit clean_jobs=False (gleicher Tip, neue Transaktionen oder neue ntime) lassen aeltere
  Jobs gueltig, bis sie aus der begrenzten Registry fallen.
"""
from __future__ import annotations

import asyncio
import secrets
import time
from collections import OrderedDict, deque
from dataclasses import dataclass
from typing import Awaitable, Callable, Protocol

from .protocol import prevhash_to_stratum
from .template import BlockTemplate


@dataclass(frozen=True)
class Job:
    job_id: str
    template: BlockTemplate
    coinb1: bytes
    coinb2: bytes
    merkle_branch: tuple[bytes, ...]   # 32-Byte-Hashes in interner Reihenfolge
    version: int
    ntime: int
    clean_jobs: bool
    created_at: float
    payout_script: bytes = b""     # scriptPubKey der Auszahlung (von der JobFactory gesetzt)
    payout_address: str = ""

    @property
    def prevhash_stratum(self) -> str:
        return prevhash_to_stratum(self.template.prev_hash)

    def notify_params(self) -> list:
        return [self.job_id, self.prevhash_stratum, self.coinb1.hex(), self.coinb2.hex(),
                [h.hex() for h in self.merkle_branch], f"{self.version:08x}",
                f"{self.template.bits:08x}", f"{self.ntime:08x}", self.clean_jobs]


class JobFactory(Protocol):
    """Wird in Phase 6/7 implementiert (Coinbase, Merkle-Zweig, Auszahlscript)."""

    def build(self, template: BlockTemplate, job_id: str, clean_jobs: bool, ntime: int) -> Job: ...


class JobRegistry:
    def __init__(self, max_jobs: int = 8, max_stale_ids: int = 512):
        if max_jobs < 1:
            raise ValueError("max_jobs must be >= 1")
        self.max_jobs = max_jobs
        self._jobs: OrderedDict[str, Job] = OrderedDict()
        self._stale: deque[str] = deque(maxlen=max_stale_ids)
        self._stale_set: set[str] = set()

    @property
    def current(self) -> Job | None:
        return next(reversed(self._jobs.values())) if self._jobs else None

    def _mark_stale(self, job_id: str) -> None:
        if len(self._stale) == self._stale.maxlen:
            self._stale_set.discard(self._stale[0])
        self._stale.append(job_id)
        self._stale_set.add(job_id)

    def add(self, job: Job) -> None:
        if job.clean_jobs:
            for jid in list(self._jobs):
                self._mark_stale(jid)
            self._jobs.clear()
        self._jobs[job.job_id] = job
        while len(self._jobs) > self.max_jobs:
            old, _ = self._jobs.popitem(last=False)
            self._mark_stale(old)

    def invalidate_all(self) -> None:
        """Alle Jobs ungueltig machen (z. B. wenn die Auszahladresse entfernt oder geaendert wird)."""
        for jid in list(self._jobs):
            self._mark_stale(jid)
        self._jobs.clear()

    def lookup(self, job_id: str) -> tuple[Job | None, str]:
        """-> (job, 'ok') | (None, 'stale') | (None, 'unknown')"""
        job = self._jobs.get(job_id)
        if job is not None:
            return job, "ok"
        if job_id in self._stale_set:
            return None, "stale"
        return None, "unknown"


class JobDispatcher:
    """Template-Ereignis -> Job bauen -> registrieren -> an alle Miner senden."""

    def __init__(self, factory: JobFactory, broadcast: Callable[[Job], Awaitable[None]],
                 registry: JobRegistry | None = None, *, rebroadcast_interval: float = 30.0,
                 clock: Callable[[], float] = time.time):
        self.factory = factory
        self.broadcast = broadcast
        self.registry = registry or JobRegistry()
        self.rebroadcast_interval = rebroadcast_interval
        self._clock = clock
        self._counter = secrets.randbits(32)
        self._template: BlockTemplate | None = None
        self._template_at = 0.0
        self._task: asyncio.Task | None = None

    def _next_id(self) -> str:
        self._counter = (self._counter + 1) & 0xFFFFFFFF
        return f"{self._counter:08x}"

    def _ntime(self, tpl: BlockTemplate) -> int:
        # Zeitbasis der Node: curtime + vergangene Zeit seit Empfang (kein Vertrauen in die lokale Uhr)
        return max(tpl.mintime, tpl.curtime + int(self._clock() - self._template_at))

    async def on_template(self, tpl: BlockTemplate, kind: str) -> Job:
        self._template, self._template_at = tpl, self._clock()
        return await self._issue(tpl, clean=(kind == "new_block"))

    async def _issue(self, tpl: BlockTemplate, clean: bool) -> Job:
        job = self.factory.build(tpl, self._next_id(), clean, self._ntime(tpl))
        self.registry.add(job)
        await self.broadcast(job)
        return job

    async def rebroadcast(self) -> Job | None:
        """Gleiche Vorlage, neue ntime, clean_jobs=False (haelt Miner-Zeitstempel frisch)."""
        if self._template is None:
            return None
        return await self._issue(self._template, clean=False)

    async def start(self) -> None:
        if self._task is None and self.rebroadcast_interval > 0:
            self._task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None

    async def _loop(self) -> None:
        while True:
            await asyncio.sleep(self.rebroadcast_interval)
            try:
                await self.rebroadcast()
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - Rebroadcast darf den Server nie beenden
                pass
