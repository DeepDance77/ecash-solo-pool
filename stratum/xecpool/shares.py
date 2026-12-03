"""Share-Validierung (Phase 7).

Grundprinzip (Abschnitt 13 des Auftrags): Ein gueltiger Pool-Share ist NICHT automatisch ein
Block, und ein Block haengt NICHT an der Pool-Difficulty. Deshalb wird jeder Hash gegen das
NETZWERK-Target der Vorlage (aus `bits`) und unabhaengig davon gegen das Share-Target geprueft.
Erreicht der Hash das Netzwerk-Target, ist es ein Blockkandidat, auch wenn die Share-Difficulty
des Miners hoeher (= das Share-Target strenger) ist.

Die Einreichung des Blocks beim Core ist Phase 8 und wird ueber `on_block` angebunden.
"""
from __future__ import annotations

import inspect
import logging
import time
from collections import OrderedDict
from dataclasses import asdict, dataclass
from fractions import Fraction
from typing import Any, Awaitable, Callable

from . import protocol as P
from .header import apply_version_bits, hash_display, hash_to_int, header_hash, pack_header
from .jobs import Job, JobRegistry
from .merkle import dsha256, display_to_internal, root_from_branch
from .session import Session
from .stratum_server import ShareResult, SubmitParams
from .target import DIFF1_TARGET, MASK256, target_hex
from .template import MIN_BLOCK_VERSION

log = logging.getLogger("xecpool.shares")


def share_target(difficulty: float) -> int:
    """Share-Target = Diff-1-Target / Difficulty, exakt (ohne Float-Rundung), auf 256 Bit begrenzt."""
    if not isinstance(difficulty, (int, float)) or isinstance(difficulty, bool) or not (difficulty > 0) \
            or difficulty == float("inf"):
        raise ValueError("difficulty must be a positive finite number")
    frac = Fraction(difficulty)
    return min(DIFF1_TARGET * frac.denominator // frac.numerator, MASK256)


@dataclass(frozen=True)
class ShareRecord:
    """Vollstaendige Diagnosedaten eines eingereichten Shares (Abschnitt 13 des Auftrags)."""
    time: float
    session: str
    ip: str
    worker: str
    job_id: str
    height: int | None
    template_id: str | None
    difficulty: float
    nonce: int
    extranonce1: str
    extranonce2: str
    ntime: int
    version: int | None
    version_bits: int | None
    header_hex: str | None
    hash: str | None                 # Anzeigeformat
    share_target: str | None
    network_target: str | None
    meets_share_target: bool | None
    meets_network_target: bool | None
    status: str                      # accepted | block_candidate | rejected | stale | duplicate
    reason: str
    credited_difficulty: float | None = None   # Difficulty, die der Hash tatsaechlich erfuellt hat (Grundlage VarDiff)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class BlockCandidate:
    """Alles, was Phase 8 braucht, um den Block zu bauen und einzureichen."""
    job: Job
    session_id: str
    worker: str
    extranonce1: bytes
    extranonce2: bytes
    ntime: int
    nonce: int
    version: int
    header: bytes
    hash_digest: bytes
    record: ShareRecord

    @property
    def hash(self) -> str:
        return hash_display(self.hash_digest)


class ValidatorStats:
    def __init__(self) -> None:
        self.checked = 0
        self.accepted = 0
        self.rejected = 0
        self.stale = 0
        self.duplicate = 0
        self.reached_network_target = 0      # Shares, die das Netzwerk-Target erreichen
        self.block_candidates_unhandled = 0  # Kandidaten, fuer die kein Handler konfiguriert war
        self.reasons: dict[str, int] = {}

    def as_dict(self) -> dict:
        d = dict(self.__dict__)
        d["reasons"] = dict(self.reasons)
        return d


ShareCallback = Callable[[ShareRecord], Any]
BlockCallback = Callable[[BlockCandidate], Awaitable[None] | None]


class ShareValidator:
    def __init__(self, registry: JobRegistry, *, on_share: ShareCallback | None = None,
                 on_block: BlockCallback | None = None, max_ntime_roll: int = 600,
                 difficulty_grace: float = 30.0, max_tracked_shares: int = 4096,
                 clock: Callable[[], float] = time.time):
        self.registry = registry
        self.on_share = on_share
        self.on_block = on_block
        self.max_ntime_roll = max_ntime_roll
        self.difficulty_grace = difficulty_grace
        self.max_tracked = max_tracked_shares
        self._clock = clock
        self._seen: dict[str, OrderedDict[tuple, None]] = {}
        self.stats = ValidatorStats()

    # -- Hilfen ------------------------------------------------------------
    def _emit_share(self, rec: ShareRecord) -> None:
        if self.on_share is None:
            return
        try:
            res = self.on_share(rec)
            if inspect.isawaitable(res):
                import asyncio
                asyncio.ensure_future(res)
        except Exception:  # noqa: BLE001
            log.exception("share callback failed")

    def _record(self, session: Session, p: SubmitParams, job: Job | None, status: str, reason: str, *,
                version: int | None = None, header: bytes | None = None, digest: bytes | None = None,
                share_tgt: int | None = None, meets_share: bool | None = None,
                meets_net: bool | None = None, credited: float | None = None) -> ShareRecord:
        rec = ShareRecord(
            time=self._clock(), session=session.session_id, ip=session.peer_ip, worker=p.worker, job_id=p.job_id,
            height=job.template.height if job else None, template_id=job.template.template_id if job else None,
            difficulty=session.difficulty, nonce=p.nonce, extranonce1=session.extranonce1.hex(),
            extranonce2=p.extranonce2.hex(), ntime=p.ntime, version=version, version_bits=p.version_bits,
            header_hex=header.hex() if header else None, hash=hash_display(digest) if digest else None,
            share_target=target_hex(share_tgt) if share_tgt is not None else None,
            network_target=job.template.target_hex if job else None, meets_share_target=meets_share,
            meets_network_target=meets_net, status=status, reason=reason, credited_difficulty=credited)
        self.stats.checked += 1
        self.stats.reasons[reason] = self.stats.reasons.get(reason, 0) + 1
        self._emit_share(rec)
        return rec

    def _is_duplicate(self, session_id: str, key: tuple) -> bool:
        seen = self._seen.setdefault(session_id, OrderedDict())
        if key in seen:
            return True
        seen[key] = None
        while len(seen) > self.max_tracked:
            seen.popitem(last=False)
        return False

    def forget_session(self, session_id: str) -> None:
        self._seen.pop(session_id, None)

    def _effective_targets(self, session: Session) -> list[int]:
        targets = [share_target(session.difficulty)]
        if (session.prev_difficulty and session.difficulty_changed_at is not None
                and self._clock() - session.difficulty_changed_at <= self.difficulty_grace):
            targets.append(share_target(session.prev_difficulty))
        return targets

    # -- Hauptlogik ----------------------------------------------------------
    async def handle_submit(self, session: Session, p: SubmitParams) -> ShareResult:
        job, state = self.registry.lookup(p.job_id)
        if job is None:
            reason = "stale-job" if state == "stale" else "unknown-job"
            self.stats.stale += 1 if state == "stale" else 0
            self.stats.rejected += 0 if state == "stale" else 1
            self._record(session, p, None, "stale" if state == "stale" else "rejected", reason)
            return ShareResult(False, P.ERR_JOB_NOT_FOUND, "Job not found")

        if not job.ntime <= p.ntime <= job.ntime + self.max_ntime_roll:
            self.stats.rejected += 1
            self._record(session, p, job, "rejected", "ntime-out-of-range")
            return ShareResult(False, P.ERR_OTHER, "ntime out of range")

        version = apply_version_bits(job.version, p.version_bits, session.version_mask)
        if not MIN_BLOCK_VERSION <= version <= 2**31 - 1:
            self.stats.rejected += 1
            self._record(session, p, job, "rejected", "bad-version", version=version)
            return ShareResult(False, P.ERR_OTHER, "invalid block version")

        key = (p.job_id, session.extranonce1, p.extranonce2, p.ntime, p.nonce, version)
        if self._is_duplicate(session.session_id, key):
            self.stats.duplicate += 1
            self._record(session, p, job, "duplicate", "duplicate-share", version=version)
            return ShareResult(False, P.ERR_DUPLICATE, "Duplicate share")

        coinbase = job.coinb1 + session.extranonce1 + p.extranonce2 + job.coinb2
        merkle = root_from_branch(dsha256(coinbase), job.merkle_branch)
        header = pack_header(version, display_to_internal(job.template.prev_hash), merkle, p.ntime,
                             job.template.bits, p.nonce)
        digest = header_hash(header)
        value = hash_to_int(digest)

        meets_net = value <= job.template.target
        targets = self._effective_targets(session)
        meets_share = any(value <= t for t in targets)
        # Gutschrift fuer die Hashrate-Schaetzung: Difficulty, deren Ziel der Hash wirklich erreicht hat
        credited = None
        if value <= targets[0]:
            credited = session.difficulty
        elif len(targets) > 1 and value <= targets[1]:
            credited = session.prev_difficulty
        common = dict(version=version, header=header, digest=digest, share_tgt=targets[0],
                      meets_share=meets_share, meets_net=meets_net, credited=credited)

        if meets_net:
            # Blockkandidat: unabhaengig von der Share-Difficulty des Miners
            self.stats.reached_network_target += 1
            self.stats.accepted += 1
            rec = self._record(session, p, job, "block_candidate", "network-target-reached", **common)
            cand = BlockCandidate(job, session.session_id, p.worker, session.extranonce1, p.extranonce2,
                                  p.ntime, p.nonce, version, header, digest, rec)
            await self._dispatch_block(cand)
            return ShareResult(True)

        if meets_share:
            self.stats.accepted += 1
            self._record(session, p, job, "accepted", "share-ok", **common)
            return ShareResult(True)

        self.stats.rejected += 1
        self._record(session, p, job, "rejected", "low-difficulty", **common)
        return ShareResult(False, P.ERR_LOW_DIFFICULTY, "Low difficulty share")

    async def _dispatch_block(self, cand: BlockCandidate) -> None:
        if self.on_block is None:
            self.stats.block_candidates_unhandled += 1
            log.error("BLOCK CANDIDATE %s at height %s has NO handler configured and will not be submitted",
                      cand.hash, cand.job.template.height)
            return
        try:
            res = self.on_block(cand)
            if inspect.isawaitable(res):
                await res
        except Exception:  # noqa: BLE001 - der Share gilt trotzdem; Fehler laut protokollieren
            log.exception("block handler failed for candidate %s", cand.hash)
