"""Miner-Verwaltung (Phase 10): erkennt Miner automatisch, fuehrt Zaehler und schaetzt die Hashrate.

Identitaet eines Miners = Workername (Teil nach dem Punkt im Benutzernamen). Verbinden sich zwei
Geraete mit demselben Workernamen, werden sie als EIN Miner mit zwei Verbindungen zusammengefasst.

Hashrate (immer ein SCHAETZWERT, `hashrate_is_estimate` ist stets true):
- Grundlage sind nur tatsaechlich akzeptierte Shares, gewichtet mit der Difficulty, die der Hash
  erreicht hat (`credited_difficulty`): H = Summe(Difficulty) * 2^32 / Zeit.
- Fenster: 1 min, 5 min, 15 min, 1 h, 24 h aus zwei Ringpuffern (5-s-Buckets fuer 1 h, 60-s-Buckets
  fuer 24 h), Speicher je Miner unabhaengig von der Share-Rate.
- Schutz vor unrealistischen Werten: Unter 3 Shares im Fenster wird KEINE Hashrate angezeigt
  (None). Jede Angabe nennt Share-Zahl und relative Unsicherheit (1/Wurzel n). Wurde ein Fenster
  noch nicht voll beobachtet, wird nur die beobachtete Zeit herangezogen und `partial` gesetzt.
"""
from __future__ import annotations

import logging
import math
import time
from array import array
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Callable

from .target import DIFF1_TARGET
from .vardiff import HASHES_PER_DIFF1

log = logging.getLogger("xecpool.miners")

WINDOWS = (("1m", 60), ("5m", 300), ("15m", 900), ("1h", 3600), ("24h", 86400))
MIN_SHARES_FOR_RATE = 3
RELIABLE_SHARES = 10
ABNORMAL_REASONS = {"timeout", "connection-error", "line-too-long", "too-many-protocol-errors"}


class RateRings:
    """Summen und Anzahl akzeptierter Shares in Zeit-Buckets (zwei Aufloesungen)."""

    FINE_SIZE, FINE_SLOTS = 5, 720        # 5 s x 720  = 1 h
    COARSE_SIZE, COARSE_SLOTS = 60, 1440  # 60 s x 1440 = 24 h

    def __init__(self) -> None:
        self._rings = {}
        for name, size, slots in (("fine", self.FINE_SIZE, self.FINE_SLOTS), ("coarse", self.COARSE_SIZE, self.COARSE_SLOTS)):
            self._rings[name] = (size, slots, array("q", [-1] * slots), array("d", [0.0] * slots),
                                 array("I", [0] * slots))

    def add(self, t: float, value: float) -> None:
        for size, slots, ids, sums, counts in self._rings.values():
            bid = int(t // size)
            slot = bid % slots
            if ids[slot] != bid:
                ids[slot], sums[slot], counts[slot] = bid, 0.0, 0
            sums[slot] += value
            counts[slot] += 1

    def window(self, now: float, seconds: float) -> tuple[float, int, float]:
        """-> (Summe, Anzahl, Laenge in s). Die Laenge reicht vom Beginn des aeltesten einbezogenen
        Buckets bis jetzt (ganze Buckets, daher bucket-genau)."""
        name = "fine" if seconds <= self.FINE_SIZE * self.FINE_SLOTS else "coarse"
        size, slots, ids, sums, counts = self._rings[name]
        n = min(math.ceil(seconds / size), slots)
        now_id = int(now // size)
        total, count = 0.0, 0
        for bid in range(now_id - n + 1, now_id + 1):
            slot = bid % slots
            if ids[slot] == bid:
                total += sums[slot]
                count += counts[slot]
        return total, count, now - (now_id - n + 1) * size


@dataclass
class SessionInfo:
    session_id: str
    ip: str
    connected_at: float
    difficulty: float | None = None


@dataclass
class MinerStats:
    worker: str
    first_seen: float
    last_seen: float
    address: str | None = None
    ip: str | None = None
    user_agent: str = ""
    sessions: dict[str, SessionInfo] = field(default_factory=dict)
    connects: int = 0
    disconnects: int = 0
    abnormal_disconnects: int = 0
    last_connect_at: float | None = None
    last_disconnect_at: float | None = None
    last_disconnect_reason: str | None = None
    online_since: float | None = None
    online_seconds: float = 0.0
    accepted: int = 0
    rejected: int = 0
    stale: int = 0
    duplicates: int = 0
    rejected_by_reason: dict[str, int] = field(default_factory=dict)
    block_candidates: int = 0
    blocks_accepted: int = 0
    last_share_at: float | None = None
    credited_sum: float = 0.0
    best_share_difficulty: float = 0.0
    share_difficulty: float | None = None
    rings: RateRings = field(default_factory=RateRings, repr=False)

    @property
    def online(self) -> bool:
        return bool(self.sessions)


def _window_entry(m: MinerStats, now: float, seconds: int) -> dict:
    total, n, length = m.rings.window(now, seconds)
    observed = max(now - m.first_seen, 0.0)
    partial = observed < seconds
    if partial:
        length = min(length, max(observed, 1.0))
    if n == 0:
        rate = 0.0 if not partial else None   # volles Fenster ohne Share = 0, sonst noch unbekannt
        return {"window": seconds, "hashrate": rate, "shares": 0, "rel_error": None, "partial": partial, "reliable": False}
    if n < MIN_SHARES_FOR_RATE:
        return {"window": seconds, "hashrate": None, "shares": n, "rel_error": round(1 / math.sqrt(n), 3),
                "partial": partial, "reliable": False}
    return {"window": seconds, "hashrate": total * HASHES_PER_DIFF1 / length, "shares": n,
            "rel_error": round(1 / math.sqrt(n), 3), "partial": partial, "reliable": n >= RELIABLE_SHARES}


class MinerRegistry:
    def __init__(self, *, clock: Callable[[], float] = time.time, silent_after: float = 600.0,
                 max_miners: int = 500, max_attempts: int = 200, cache_seconds: float = 1.0):
        self._clock = clock
        self.silent_after = silent_after
        self.max_miners = max_miners
        self.cache_seconds = cache_seconds
        self.miners: dict[str, MinerStats] = {}
        self._session_worker: dict[str, list[str]] = {}
        self._session_ip: dict[str, str] = {}
        self._session_agent: dict[str, str] = {}
        self._counted_blocks: dict[str, None] = {}
        self.attempts: deque[dict] = deque(maxlen=max_attempts)
        self._ip_last_attempt: dict[str, float] = {}
        self.started_at = clock()
        self.dropped_miners = 0
        self._cache: tuple[float, list[dict]] | None = None

    # -- Miner anlegen / begrenzen ----------------------------------------
    def _get_or_create(self, worker: str, now: float) -> MinerStats | None:
        m = self.miners.get(worker)
        if m is not None:
            return m
        if len(self.miners) >= self.max_miners:
            offline = [x for x in self.miners.values() if not x.online]
            if not offline:
                self.dropped_miners += 1
                return None
            victim = min(offline, key=lambda x: x.last_seen)
            del self.miners[victim.worker]
        m = MinerStats(worker=worker, first_seen=now, last_seen=now)
        self.miners[worker] = m
        return m

    def _attempt(self, ip: str | None, outcome: str, now: float, **extra: Any) -> None:
        self.attempts.append({"time": now, "ip": ip, "outcome": outcome, **extra})
        if ip:
            self._ip_last_attempt[ip] = now
            if len(self._ip_last_attempt) > 2000:
                self._ip_last_attempt.pop(next(iter(self._ip_last_attempt)))

    # -- Ereignisse des Stratum-Servers ------------------------------------
    def on_event(self, ev: dict) -> None:
        t = ev.get("type")
        now = ev.get("time", self._clock())
        self._cache = None
        if t == "connected":
            self._session_ip[ev["session"]] = ev.get("ip")
            self._attempt(ev.get("ip"), "connected", now)
        elif t == "connection_rejected":
            self._attempt(ev.get("ip"), "rejected_limit", now)
        elif t == "authorize_failed":
            self._attempt(ev.get("ip"), "auth_failed", now, username=ev.get("username"), reason=ev.get("reason"))
        elif t == "subscribed":
            self._session_agent[ev["session"]] = ev.get("user_agent", "")
        elif t == "authorized":
            self._on_authorized(ev, now)
        elif t == "disconnected":
            self._on_disconnected(ev, now)
        elif t == "difficulty_changed":
            self._on_difficulty(ev)

    def _on_authorized(self, ev: dict, now: float) -> None:
        worker, sid = ev.get("worker"), ev.get("session")
        if not worker or not sid:
            return
        m = self._get_or_create(worker, now)
        if m is None:
            return
        ip = ev.get("ip") or self._session_ip.get(sid)
        if sid in m.sessions:
            return
        if not m.online:
            m.online_since = now
        m.sessions[sid] = SessionInfo(sid, ip or "?", now)
        self._session_worker.setdefault(sid, []).append(worker)
        m.connects += 1
        m.last_connect_at = m.last_seen = now
        m.ip, m.address = ip or m.ip, ev.get("address") or m.address
        agent = self._session_agent.get(sid)
        if agent:
            m.user_agent = agent
        self._attempt(ip, "authorized", now, worker=worker)

    def _on_disconnected(self, ev: dict, now: float) -> None:
        sid, reason = ev.get("session"), ev.get("reason", "closed")
        self._session_ip.pop(sid, None)
        self._session_agent.pop(sid, None)
        for worker in self._session_worker.pop(sid, []):
            m = self.miners.get(worker)
            if m is None or sid not in m.sessions:
                continue
            del m.sessions[sid]
            m.disconnects += 1
            if reason in ABNORMAL_REASONS:
                m.abnormal_disconnects += 1
            m.last_disconnect_at, m.last_disconnect_reason, m.last_seen = now, reason, now
            if not m.sessions and m.online_since is not None:
                m.online_seconds += max(now - m.online_since, 0.0)
                m.online_since = None

    def _on_difficulty(self, ev: dict) -> None:
        sid, new = ev.get("session"), ev.get("new")
        workers = self._session_worker.get(sid) or [ev.get("worker")]
        for worker in workers:
            m = self.miners.get(worker)
            if m is None:
                continue
            m.share_difficulty = new
            if sid in m.sessions:
                m.sessions[sid].difficulty = new

    # -- Shares ---------------------------------------------------------------
    def on_share(self, rec: Any) -> None:
        now = rec.time
        m = self._get_or_create(rec.worker, now)
        if m is None:
            return
        self._cache = None
        m.last_seen = max(m.last_seen, now)
        m.last_share_at = now
        status = rec.status
        if status in ("accepted", "block_candidate"):
            m.accepted += 1
            credit = rec.credited_difficulty
            if credit and credit > 0:
                m.credited_sum += credit
                m.rings.add(now, credit)
            if status == "block_candidate":
                m.block_candidates += 1
            if rec.hash:
                try:
                    h = int(rec.hash, 16)
                    if h > 0:
                        m.best_share_difficulty = max(m.best_share_difficulty, DIFF1_TARGET / h)
                except ValueError:
                    pass
        else:
            m.rejected += 1
            if status == "stale":
                m.stale += 1
            elif status == "duplicate":
                m.duplicates += 1
            m.rejected_by_reason[rec.reason] = m.rejected_by_reason.get(rec.reason, 0) + 1

    def on_block_event(self, ev: dict) -> None:
        """Ereignisse des BlockSubmitter: zaehlt tatsaechlich von der Node angenommene Bloecke."""
        if ev.get("type") == "block_accepted":
            h = ev.get("hash")
            if h in self._counted_blocks:
                return                                  # derselbe Block wird nie zweimal gezaehlt
            m = self.miners.get(ev.get("worker"))
            if m is not None:
                if h:
                    self._counted_blocks[h] = None
                    while len(self._counted_blocks) > 1000:
                        self._counted_blocks.pop(next(iter(self._counted_blocks)))
                m.blocks_accepted += 1
                self._cache = None

    # -- Auswertung -------------------------------------------------------------
    def _online_seconds(self, m: MinerStats, now: float) -> float:
        return m.online_seconds + (max(now - m.online_since, 0.0) if m.online_since is not None else 0.0)

    def _miner_dict(self, m: MinerStats, now: float) -> dict:
        windows = {label: _window_entry(m, now, sec) for label, sec in WINDOWS}
        online_s = self._online_seconds(m, now)
        average = (m.credited_sum * HASHES_PER_DIFF1 / online_s
                   if online_s >= 60 and m.accepted >= MIN_SHARES_FOR_RATE else None)
        if not m.online:
            status = "offline"
        elif m.last_share_at is None:
            status = "silent" if now - (m.online_since or now) > self.silent_after else "online"
        else:
            status = "silent" if now - m.last_share_at > self.silent_after else "online"
        latest = max(m.sessions.values(), key=lambda s: s.connected_at) if m.sessions else None
        ip_attempt = self._ip_last_attempt.get(m.ip) if m.ip else None
        attempts = [x for x in (m.last_connect_at, ip_attempt) if x is not None]
        return {
            "worker": m.worker, "address": m.address, "ip": m.ip, "ips": sorted({s.ip for s in m.sessions.values()}),
            "status": status, "online": m.online, "sessions": len(m.sessions), "user_agent": m.user_agent,
            "connected_for": None if latest is None else round(now - latest.connected_at, 1),
            "online_seconds": round(online_s, 1), "first_seen": m.first_seen, "last_seen": m.last_seen,
            "connects": m.connects, "disconnects": m.disconnects, "abnormal_disconnects": m.abnormal_disconnects,
            "last_connect_at": m.last_connect_at, "last_disconnect_at": m.last_disconnect_at,
            "last_disconnect_reason": m.last_disconnect_reason, "last_attempt_at": max(attempts) if attempts else None,
            "accepted": m.accepted, "rejected": m.rejected, "stale": m.stale, "duplicates": m.duplicates,
            "rejected_by_reason": dict(m.rejected_by_reason), "block_candidates": m.block_candidates,
            "blocks_accepted": m.blocks_accepted, "last_share_at": m.last_share_at,
            "last_share_ago": None if m.last_share_at is None else round(now - m.last_share_at, 1),
            "best_share_difficulty": m.best_share_difficulty, "share_difficulty": m.share_difficulty,
            "hashrate": windows, "hashrate_current": windows["5m"]["hashrate"], "hashrate_average": average,
            "hashrate_is_estimate": True,
        }

    def snapshot(self, now: float | None = None) -> list[dict]:
        now = self._clock() if now is None else now
        if self._cache is not None and self.cache_seconds > 0 and abs(now - self._cache[0]) < self.cache_seconds:
            return self._cache[1]
        rows = [self._miner_dict(m, now) for m in self.miners.values()]
        rows.sort(key=lambda r: (not r["online"], r["worker"]))
        self._cache = (now, rows)
        return rows

    def get(self, worker: str, now: float | None = None) -> dict | None:
        m = self.miners.get(worker)
        return None if m is None else self._miner_dict(m, self._clock() if now is None else now)

    def totals(self, now: float | None = None) -> dict:
        now = self._clock() if now is None else now
        windows = {}
        for label, sec in WINDOWS:
            total = count = 0
            length = 0.0
            for m in self.miners.values():
                s, n, ln = m.rings.window(now, sec)
                total, count, length = total + s, count + n, max(length, ln)
            observed = max(now - self.started_at, 0.0)
            partial = observed < sec
            if partial:
                length = min(length, max(observed, 1.0))
            if count == 0:
                rate = 0.0 if not partial else None
            elif count < MIN_SHARES_FOR_RATE:
                rate = None
            else:
                rate = total * HASHES_PER_DIFF1 / length
            windows[label] = {"window": sec, "hashrate": rate, "shares": count, "partial": partial,
                              "rel_error": round(1 / math.sqrt(count), 3) if count else None}
        rows = self.snapshot(now)
        return {
            "miners_total": len(rows), "miners_online": sum(1 for r in rows if r["online"]),
            "miners_offline": sum(1 for r in rows if not r["online"]),
            "miners_silent": sum(1 for r in rows if r["status"] == "silent"),
            "accepted": sum(r["accepted"] for r in rows), "rejected": sum(r["rejected"] for r in rows),
            "stale": sum(r["stale"] for r in rows), "block_candidates": sum(r["block_candidates"] for r in rows),
            "blocks_accepted": sum(r["blocks_accepted"] for r in rows),
            "hashrate": windows, "hashrate_is_estimate": True, "dropped_miners": self.dropped_miners,
        }

    def recent_attempts(self, limit: int = 50) -> list[dict]:
        return list(self.attempts)[-limit:][::-1]

    # -- Persistenz-Schnittstelle (Datenbank folgt in Phase 11) ---------------------
    _STATE_KEYS = ("worker", "first_seen", "last_seen", "address", "ip", "user_agent", "connects", "disconnects",
                   "abnormal_disconnects", "last_connect_at", "last_disconnect_at", "last_disconnect_reason",
                   "online_seconds", "accepted", "rejected", "stale", "duplicates", "rejected_by_reason",
                   "block_candidates", "blocks_accepted", "last_share_at", "credited_sum", "best_share_difficulty",
                   "share_difficulty")

    def export_state(self, now: float | None = None) -> list[dict]:
        now = self._clock() if now is None else now
        out = []
        for m in self.miners.values():
            d = {k: getattr(m, k) for k in self._STATE_KEYS}
            d["online_seconds"] = self._online_seconds(m, now)
            d["rejected_by_reason"] = dict(m.rejected_by_reason)
            out.append(d)
        return out

    _NUMERIC = ("first_seen", "last_seen", "connects", "disconnects", "abnormal_disconnects", "last_connect_at",
                "last_disconnect_at", "online_seconds", "accepted", "rejected", "stale", "duplicates",
                "block_candidates", "blocks_accepted", "last_share_at", "credited_sum", "best_share_difficulty",
                "share_difficulty")
    _TEXT = ("address", "ip", "user_agent", "last_disconnect_reason")

    def import_state(self, rows: list[dict], now: float | None = None) -> int:
        """Stellt Zaehler wieder her. Die Hashrate-Fenster beginnen nach einem Neustart leer.

        Tolerant gegenueber unvollstaendigen oder fehlerhaften Datensaetzen: fehlende Felder erhalten
        Standardwerte, Felder mit falschem Typ werden ignoriert, unbrauchbare Zeilen uebersprungen."""
        now = self._clock() if now is None else now
        n = 0
        for d in rows:
            if not isinstance(d, dict) or not isinstance(d.get("worker"), str) or not d["worker"]:
                continue
            kwargs: dict[str, Any] = {}
            for key in self._NUMERIC:
                v = d.get(key)
                if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and v >= 0:
                    kwargs[key] = v
            for key in self._TEXT:
                if isinstance(d.get(key), str):
                    kwargs[key] = d[key]
            reasons = d.get("rejected_by_reason")
            kwargs["rejected_by_reason"] = ({k: v for k, v in reasons.items() if isinstance(k, str)
                                             and isinstance(v, int) and not isinstance(v, bool) and v >= 0}
                                            if isinstance(reasons, dict) else {})
            for key in ("connects", "disconnects", "abnormal_disconnects", "accepted", "rejected", "stale",
                        "duplicates", "block_candidates", "blocks_accepted"):
                if key in kwargs:
                    kwargs[key] = int(kwargs[key])
            kwargs.setdefault("first_seen", kwargs.get("last_seen", now))
            kwargs.setdefault("last_seen", kwargs["first_seen"])
            if d["worker"] not in self.miners and len(self.miners) >= self.max_miners:
                break
            self.miners[d["worker"]] = MinerStats(worker=d["worker"], **kwargs)
            n += 1
        self._cache = None
        return n


def fanout(*callbacks: Callable[[Any], Any]) -> Callable[[Any], None]:
    """Ruft mehrere Callbacks nacheinander auf; ein Fehler in einem stoert die anderen nie."""
    def call(arg: Any) -> None:
        for cb in callbacks:
            try:
                cb(arg)
            except Exception:  # noqa: BLE001
                log.exception("callback failed")
    return call
