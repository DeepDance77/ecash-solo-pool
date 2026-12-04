"""Blockeinreichung und Statusverfolgung (Phase 8).

Status (Auftragsabschnitt 11):
  candidate          moeglicher Blockfund (Hash erreicht das Netzwerk-Target)
  submitted          Block an die Node gesendet, Antwort noch offen
  node_accepted      Node hat angenommen UND der Block liegt in ihrer besten Kette
  network_confirmed  Tiefe >= confirm_depth in der besten Kette
  mature             Belohnung reif (Wallet-Zaehlweise: Tiefe >= COINBASE_MATURITY + 1)
  rejected           Node hat abgelehnt (Grund gespeichert)
  inconclusive       Node meldet 'inconclusive' / Seitenzweig, wird weiter beobachtet
  submit_error       Node nicht erreichbar, Wiederholung folgt
  orphaned           nicht (mehr) in der besten Kette

Regeln:
- Erfolg ist NUR `submitblock == null`. 'duplicate', 'inconclusive' und jeder String sind es nicht.
- Auszahlung gilt erst NACH node_accepted als moeglich und erst bei `mature` als reif.
- Antwortet submitblock nur mit "rejected" (BIP22 ohne Grund), wird der Grund ueber
  getblocktemplate(mode=proposal) nachgeholt.
- Der Kandidat wird vor dem Senden im Journal gesichert (Block-Hex), damit nichts verloren geht.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from xeccommon.rpc import RpcAuthError, RpcClient, RpcConnectionError, RpcError

from .block import BlockBuildError, build_block
from .shares import BlockCandidate
from .template_manager import run_blocking

log = logging.getLogger("xecpool.blocks")

MATURITY = {"main": 100, "test": 100, "regtest": 100}   # COINBASE_MATURITY (Bitcoin-Familie, noch nicht an der eCash-Node gemessen)
RPC_DESERIALIZATION_ERROR = -22
RPC_INVALID_ADDRESS_OR_KEY = -5

ACTIVE = {"submitted", "node_accepted", "network_confirmed", "inconclusive", "submit_error"}


@dataclass
class BlockRecord:
    hash: str
    height: int
    prev_hash: str
    found_at: float
    worker: str
    session: str
    template_id: str
    reward_units: int
    payout_script: str
    payout_address: str
    header_hex: str
    block_hex: str | None
    status: str = "candidate"
    submit_result: str | None = None
    reject_reason: str | None = None
    rpc_code: int | None = None
    confirmations: int | None = None
    submit_attempts: int = 0
    history: list = field(default_factory=list)   # (zeit, status, notiz)
    updated_at: float = 0.0

    def set_status(self, status: str, note: str, now: float) -> bool:
        changed = status != self.status
        self.status = status
        self.updated_at = now
        self.history.append((round(now, 3), status, note))
        return changed

    def payout_status(self, maturity: int) -> str:
        if self.status == "mature":
            return "mature"
        if self.status in ("node_accepted", "network_confirmed"):
            return "immature"
        return "none"

    def to_dict(self, maturity: int = 500, include_block: bool = False) -> dict[str, Any]:
        d = {k: v for k, v in self.__dict__.items() if k != "block_hex" and not k.startswith("_")}
        d["payout_status"] = self.payout_status(maturity)
        conf = self.confirmations
        d["blocks_to_maturity"] = (max(0, maturity + 1 - conf) if conf is not None and conf > 0
                                   and self.status in ("node_accepted", "network_confirmed", "mature") else None)
        if include_block:
            d["block_hex"] = self.block_hex
        return d


class BlockJournal:
    """Append-only JSON-Lines-Datei, jeder Eintrag wird sofort auf Platte gesichert (fsync)."""

    def __init__(self, path: str):
        self.path = path
        self._lock = threading.Lock()
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)

    def append(self, entry: dict) -> None:
        line = json.dumps(entry, separators=(",", ":")) + "\n"
        with self._lock:
            with open(self.path, "a", encoding="utf-8") as fh:
                fh.write(line)
                fh.flush()
                os.fsync(fh.fileno())

    def load(self) -> list[dict]:
        if not os.path.exists(self.path):
            return []
        out = []
        with open(self.path, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if line:
                    try:
                        out.append(json.loads(line))
                    except ValueError:
                        log.error("skipping corrupt journal line")
        return out


def classify_submit_result(result: object) -> tuple[str, str]:
    """submitblock-Ergebnis -> (accepted | duplicate | inconclusive | rejected, Detail)."""
    if result is None:
        return "accepted", ""
    if not isinstance(result, str):
        return "rejected", f"unexpected-result-type:{type(result).__name__}"
    if result == "duplicate":
        return "duplicate", result
    if result == "inconclusive":
        return "inconclusive", result
    if result == "duplicate-invalid":
        return "rejected", "duplicate-invalid"
    return "rejected", result


class BlockSubmitter:
    def __init__(self, rpc: RpcClient, *, chain: str = "main", journal: BlockJournal | None = None,
                 on_event: Callable[[dict], Any] | None = None, on_accepted: Callable[[BlockRecord], Any] | None = None,
                 confirm_depth: int = 6, retry_attempts: int = 5, retry_delay: float = 1.0,
                 inconclusive_timeout: float = 1800.0, submit_timeout: float = 60.0,
                 clock: Callable[[], float] = time.time):
        if chain not in MATURITY:
            raise ValueError(f"unknown chain {chain!r}")
        self.rpc, self.chain, self.journal = rpc, chain, journal
        self.maturity = MATURITY[chain]
        self.on_event, self.on_accepted = on_event, on_accepted
        self.confirm_depth = confirm_depth
        self.retry_attempts, self.retry_delay = retry_attempts, retry_delay
        self.inconclusive_timeout, self.submit_timeout = inconclusive_timeout, submit_timeout
        self._clock = clock
        self.records: dict[str, BlockRecord] = {}
        self._tasks: set[asyncio.Task] = set()
        self.stats = {"candidates": 0, "submitted": 0, "accepted": 0, "rejected": 0, "build_errors": 0}

    # -- Hilfen ----------------------------------------------------------
    def _emit(self, type_: str, rec: BlockRecord) -> None:
        entry = {"type": type_, "time": self._clock(), **rec.to_dict(self.maturity)}
        if self.journal:
            try:
                self.journal.append(entry)
            except OSError:
                log.exception("journal write failed")
        if self.on_event:
            try:
                self.on_event(entry)
            except Exception:  # noqa: BLE001
                log.exception("block event callback failed")

    def _set(self, rec: BlockRecord, status: str, note: str, event: str | None = None) -> bool:
        """Setzt den Status. Ereignis und Rueckgabewert nur bei ECHTEM Wechsel, damit Uebergaenge idempotent sind
        (Statusabfrage und Einreichung koennen denselben Block gleichzeitig als angenommen sehen)."""
        if not rec.set_status(status, note, self._clock()):
            return False
        self._emit(event or f"block_{status}", rec)
        return True

    async def _rpc(self, method: str, params: list | None = None, timeout: float | None = None) -> Any:
        return await run_blocking(lambda: self.rpc.call(method, params, timeout=timeout))

    # -- Eingang: wird als ShareValidator.on_block verwendet ------------------
    async def handle_candidate(self, cand: BlockCandidate) -> BlockRecord:
        tpl = cand.job.template
        self.stats["candidates"] += 1
        rec = BlockRecord(hash=cand.hash, height=tpl.height, prev_hash=tpl.prev_hash, found_at=self._clock(),
                          worker=cand.worker, session=cand.session_id, template_id=tpl.template_id,
                          reward_units=tpl.coinbase_value, payout_script=cand.job.payout_script.hex(),
                          payout_address=cand.job.payout_address,
                          header_hex=cand.header.hex(), block_hex=None)
        self.records[rec.hash] = rec
        log.warning("BLOCK CANDIDATE %s height %s worker %s", rec.hash, rec.height, rec.worker)
        try:
            block = build_block(cand)
        except BlockBuildError as exc:
            self.stats["build_errors"] += 1
            rec.reject_reason = f"build-error: {exc}"
            log.error("block build failed for %s: %s", rec.hash, exc)
            self._set(rec, "rejected", rec.reject_reason, "block_rejected")
            return rec
        rec.block_hex = block.hex()
        rec.set_status("candidate", "block built", self._clock())
        if self.journal:   # VOR dem Senden sichern, inklusive Block-Hex
            try:
                self.journal.append({"type": "block_candidate", "time": self._clock(), "block_hex": rec.block_hex,
                                     **rec.to_dict(self.maturity)})
            except OSError:
                log.exception("journal write failed")
        if self.on_event:
            try:
                self.on_event({"type": "block_candidate", "time": self._clock(), "block_hex": rec.block_hex,
                               **rec.to_dict(self.maturity)})
            except Exception:  # noqa: BLE001
                log.exception("block event callback failed")
        task = asyncio.create_task(self._submit(rec))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return rec

    async def wait_idle(self) -> None:
        while self._tasks:
            pending = [t for t in self._tasks if not t.done()]
            self._tasks.difference_update(t for t in list(self._tasks) if t.done())   # Fertige nicht erneut abwarten (sonst Endlosschleife moeglich)
            if pending:
                await asyncio.gather(*pending, return_exceptions=True)
            else:
                await asyncio.sleep(0)

    # -- Einreichung ------------------------------------------------------
    async def _submit(self, rec: BlockRecord) -> None:
        try:
            await self._submit_inner(rec)
        except Exception:  # noqa: BLE001 - nie still scheitern
            log.exception("submission task crashed for %s", rec.hash)
            self._set(rec, "submit_error", "internal error during submission")

    async def _submit_inner(self, rec: BlockRecord) -> None:
        self._set(rec, "submitted", "sending to node")
        self.stats["submitted"] += 1
        result: Any = None
        for attempt in range(1, self.retry_attempts + 1):
            rec.submit_attempts = attempt
            try:
                result = await self._rpc("submitblock", [rec.block_hex], timeout=self.submit_timeout)
                break
            except (RpcConnectionError, RpcAuthError) as exc:
                log.error("submitblock attempt %d/%d failed: %s", attempt, self.retry_attempts, exc)
                if attempt == self.retry_attempts:
                    self._set(rec, "submit_error", f"node unreachable after {attempt} attempts: {exc}")
                    return
                await asyncio.sleep(self.retry_delay)
            except RpcError as exc:
                await self._on_rpc_error(rec, exc)
                return

        outcome, detail = classify_submit_result(result)
        rec.submit_result = "null" if result is None else str(result)
        if outcome == "rejected":
            if detail == "rejected":      # BIP22: leere Ablehnung ohne Grund -> der proposal-Modus nennt ihn
                detail = f"rejected ({await self._diagnose_with_proposal(rec)})"
            rec.reject_reason = detail
            self.stats["rejected"] += 1
            log.error("block %s REJECTED by node: %s", rec.hash, detail)
            self._set(rec, "rejected", f"node: {detail}", "block_rejected")
            return
        if outcome == "inconclusive":
            self._set(rec, "inconclusive", "node answered inconclusive (side chain or pending)")
            return
        await self._verify_in_chain(rec, from_duplicate=(outcome == "duplicate"))

    async def _on_rpc_error(self, rec: BlockRecord, exc: RpcError) -> None:
        rec.rpc_code = exc.code
        self.stats["rejected"] += 1
        if exc.code == RPC_DESERIALIZATION_ERROR:
            rec.reject_reason = f"node could not decode the block ({exc.message}) - internal bug"
            log.error("block %s could not be decoded by the node: %s", rec.hash, exc.message)
        else:
            rec.reject_reason = f"rpc error {exc.code}: {exc.message}"
        log.error("block %s REJECTED: %s", rec.hash, rec.reject_reason)
        self._set(rec, "rejected", rec.reject_reason, "block_rejected")

    async def _diagnose_with_proposal(self, rec: BlockRecord) -> str:
        """Eine leere Ablehnung nennt keinen Grund. Der proposal-Modus prueft alles ausser dem PoW."""
        try:
            res = await self._rpc("getblocktemplate", [{"mode": "proposal", "data": rec.block_hex}])
        except (RpcError, RpcConnectionError, RpcAuthError) as exc:
            return f"reason unknown (proposal failed: {exc})"
        if res is None:
            return "proposal accepts the block without PoW; the failure is probably the proof of work or time (see node debug.log)"
        return f"proposal says: {res}"

    async def _header(self, block_hash: str) -> dict | None:
        try:
            return await self._rpc("getblockheader", [block_hash, True])
        except RpcError as exc:
            if exc.code == RPC_INVALID_ADDRESS_OR_KEY:
                return None
            raise

    async def _verify_in_chain(self, rec: BlockRecord, from_duplicate: bool) -> None:
        try:
            hdr = await self._header(rec.hash)
        except (RpcError, RpcConnectionError, RpcAuthError) as exc:
            self._set(rec, "submitted", f"accepted answer, chain check failed: {exc}")
            return
        conf = hdr.get("confirmations") if isinstance(hdr, dict) else None
        rec.confirmations = conf if isinstance(conf, int) else None
        if isinstance(conf, int) and conf >= 1:
            note = "node already knew the block, it is in the best chain" if from_duplicate else "accepted by node, in best chain"
            if self._set(rec, "node_accepted", note, "block_accepted"):          # nur beim ersten Mal zaehlen und melden
                self.stats["accepted"] += 1
                await self._notify_accepted(rec)
        elif from_duplicate:
            self._set(rec, "inconclusive", "duplicate, but not in the best chain")
        else:
            self._set(rec, "submitted", "node answered null but the header is not yet in the best chain")

    async def _notify_accepted(self, rec: BlockRecord) -> None:
        if self.on_accepted:
            try:
                r = self.on_accepted(rec)
                if asyncio.iscoroutine(r):
                    await r
            except Exception:  # noqa: BLE001
                log.exception("on_accepted callback failed")

    # -- Laufende Beobachtung ----------------------------------------------
    async def poll_status(self) -> None:
        """Aktualisiert Tiefe und Status aller aktiven Bloecke. Periodisch aufrufen (z. B. alle 30 s)."""
        now = self._clock()
        for rec in list(self.records.values()):
            if rec.status not in ACTIVE:
                continue
            try:
                if rec.status == "submit_error":
                    await self._retry_submit(rec)
                    continue
                hdr = await self._header(rec.hash)
            except (RpcError, RpcConnectionError, RpcAuthError) as exc:
                log.warning("poll for %s failed: %s", rec.hash, exc)
                continue
            if hdr is None:
                if rec.status in ("node_accepted", "network_confirmed"):
                    self._set(rec, "orphaned", "block disappeared from the node (reorganisation)", "block_orphaned")
                elif now - rec.found_at > self.inconclusive_timeout:
                    self._set(rec, "orphaned", "never appeared in the node's chain", "block_orphaned")
                continue
            conf = hdr.get("confirmations")
            if not isinstance(conf, int):
                continue
            rec.confirmations = conf
            if conf == -1:
                if rec.status in ("node_accepted", "network_confirmed"):
                    self._set(rec, "orphaned", "block is no longer in the best chain", "block_orphaned")
                elif now - rec.found_at > self.inconclusive_timeout:
                    self._set(rec, "orphaned", "stayed in a side chain", "block_orphaned")
                continue
            target = ("mature" if conf >= self.maturity + 1
                      else "network_confirmed" if conf >= self.confirm_depth else "node_accepted")
            if target != rec.status:
                first_accept = rec.status in ("inconclusive", "submitted")
                if self._set(rec, target, f"{conf} confirmations",
                             {"mature": "block_mature", "network_confirmed": "block_confirmed",
                              "node_accepted": "block_accepted"}[target]) and first_accept:
                    self.stats["accepted"] += 1
                    await self._notify_accepted(rec)
            else:
                rec.updated_at = now

    async def _retry_submit(self, rec: BlockRecord) -> None:
        if not rec.block_hex:
            return
        best = await self._rpc("getbestblockhash")
        if best != rec.prev_hash:
            self._set(rec, "orphaned", "tip moved on before the block could be submitted", "block_orphaned")
            return
        await self._submit_inner(rec)

    # -- Neustart ----------------------------------------------------------
    def recover(self) -> int:
        """Stellt Datensaetze aus dem Journal wieder her (letzter Eintrag je Block gewinnt)."""
        if not self.journal:
            return 0
        latest: dict[str, dict] = {}
        hexes: dict[str, str] = {}
        for e in self.journal.load():
            h = e.get("hash")
            if not h:
                continue
            latest[h] = e
            if e.get("block_hex"):
                hexes[h] = e["block_hex"]
        for h, e in latest.items():
            rec = BlockRecord(hash=h, height=e["height"], prev_hash=e["prev_hash"], found_at=e["found_at"],
                              worker=e["worker"], session=e["session"], template_id=e["template_id"],
                              reward_units=e["reward_units"], payout_script=e["payout_script"],
                              payout_address=e.get("payout_address", ""),
                              header_hex=e["header_hex"], block_hex=hexes.get(h), status=e["status"],
                              submit_result=e.get("submit_result"), reject_reason=e.get("reject_reason"),
                              rpc_code=e.get("rpc_code"), confirmations=e.get("confirmations"),
                              submit_attempts=e.get("submit_attempts", 0), history=e.get("history", []),
                              updated_at=e.get("updated_at", 0.0))
            # nie abgeschlossene Einreichung: beim naechsten Poll erneut versuchen
            if rec.status in ("candidate", "submitted") and rec.block_hex:
                rec.status = "submit_error"
            self.records[h] = rec
        return len(latest)

    def summary(self) -> dict:
        return {"stats": dict(self.stats), "blocks": [r.to_dict(self.maturity) for r in self.records.values()]}
