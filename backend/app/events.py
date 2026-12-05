"""Speicherung von Ereignissen in der Datenbank (Phase 11c).

Grundregel: Die Datenbank darf den Mining-Pfad NIE ausbremsen. Die Callbacks (`on_event`, `on_share`,
`on_block_event`, ...) legen nur Eintraege in begrenzte Warteschlangen; ein Hintergrundlauf schreibt sie
gebuendelt in einer Transaktion. Bloecke und Fehler liegen in einer eigenen Warteschlange und gehen nie
verloren. Bei Ueberlast werden zuerst die aeltesten Shares verworfen (und gezaehlt).
Faellt die Datenbank aus (Platte voll), bleiben die Eintraege im Speicher und werden spaeter erneut versucht.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from collections import deque
from typing import Any, Callable

from xecpool.target import DIFF1_TARGET

from .db import Database, DatabaseError

log = logging.getLogger("xecpool.events")

SHARE_COLUMNS = ("time", "worker", "session", "ip", "job_id", "height", "template_id", "difficulty",
                 "credited_difficulty", "nonce", "extranonce1", "extranonce2", "ntime", "version", "version_bits",
                 "header_hex", "hash", "share_target", "network_target", "meets_share_target", "meets_network_target",
                 "status", "reason")
MINER_COLUMNS = ("worker", "first_seen", "last_seen", "address", "ip", "user_agent", "connects", "disconnects",
                 "abnormal_disconnects", "last_connect_at", "last_disconnect_at", "last_disconnect_reason",
                 "online_seconds", "accepted", "rejected", "stale", "duplicates", "rejected_by_reason",
                 "block_candidates", "blocks_accepted", "last_share_at", "credited_sum", "best_share_difficulty",
                 "share_difficulty")
MAX_JSON = 4000


def _as_dict(obj: Any) -> dict:
    return obj if isinstance(obj, dict) else obj.to_dict()


def _json(data: Any) -> str:
    text = json.dumps(data, default=str, separators=(",", ":"))
    return text if len(text) <= MAX_JSON else text[:MAX_JSON]


class EventSink:
    def __init__(self, db: Database, settings: Callable[[], dict] | None = None, *, clock: Callable[[], float] = time.time,
                 max_shares: int = 50_000, max_events: int = 20_000, node_status_interval: float = 60.0):
        self.db = db
        self._settings = settings or (lambda: {})
        self._clock = clock
        self._shares: deque[dict] = deque(maxlen=max_shares)
        self._events: deque[dict] = deque(maxlen=max_events)
        self._critical: deque[tuple[str, dict]] = deque()        # Bloecke und Fehler, nie verworfen
        self._node: deque[dict] = deque(maxlen=1000)
        self._miners: dict[str, dict] | None = None
        self.node_status_interval = node_status_interval
        self._last_node_write = 0.0
        self._last_node_state: str | None = None
        self.stats = {"written": 0, "dropped_shares": 0, "dropped_events": 0, "flush_errors": 0, "skipped_shares": 0}
        self._task: asyncio.Task | None = None
        # Beste Share-Difficulty seit dem letzten gefundenen Block (der Pool zaehlt nach jedem Fund von vorn).
        self._round: dict = {"since": clock(), "best_difficulty": 0.0, "best_worker": None, "best_time": None,
                             "block_hash": None, "prev_best_difficulty": None, "prev_best_worker": None}
        self._round_dirty = True

    # -- Beste Difficulty seit dem letzten Block ----------------------------------
    def load_round(self) -> None:
        row = self.db.query_one("SELECT * FROM pool_round WHERE id = 1")
        if row:
            self._round = {k: row[k] for k in self._round}
            self._round_dirty = False
            return
        # Erster Start nach dem Update: aus den gespeicherten Shares nachrechnen, damit die Zaehlung nicht bei 0 beginnt.
        last = self.db.query_one("SELECT hash, found_at FROM blocks ORDER BY found_at DESC LIMIT 1")
        since = last["found_at"] if last else 0.0
        if last:
            self._round["block_hash"], self._round["since"] = last["hash"], last["found_at"]
        first = None
        for r in self.db.query("SELECT worker, time, hash FROM shares WHERE status IN ('accepted','block_candidate') "
                               "AND hash IS NOT NULL AND time > ? ORDER BY time", (since,)):
            first = first if first is not None else r["time"]
            self._track_best({"status": "accepted", "hash": r["hash"], "worker": r["worker"], "time": r["time"]})
        if first is not None and not last:
            self._round["since"] = first

    def round_info(self) -> dict:
        return dict(self._round)

    def _track_best(self, d: dict) -> None:
        if d.get("status") not in ("accepted", "block_candidate") or not d.get("hash"):
            return
        try:
            h = int(d["hash"], 16)
        except (TypeError, ValueError):
            return
        if h <= 0:
            return
        diff = DIFF1_TARGET / h
        if diff > self._round["best_difficulty"]:
            self._round.update(best_difficulty=diff, best_worker=d.get("worker"), best_time=d.get("time") or self._clock())
            self._round_dirty = True

    def _new_block(self, block_hash: str | None) -> None:
        """Ein neuer Blockkandidat beendet die Runde: Bestwert merken, von vorn zaehlen."""
        if not block_hash or block_hash == self._round["block_hash"]:
            return
        r = self._round
        self._round = {"since": self._clock(), "best_difficulty": 0.0, "best_worker": None, "best_time": None,
                       "block_hash": block_hash, "prev_best_difficulty": r["best_difficulty"] or None,
                       "prev_best_worker": r["best_worker"]}
        self._round_dirty = True

    # -- Eingang (nie blockierend) ----------------------------------------------
    def on_share(self, rec: Any) -> None:
        d = _as_dict(rec)
        self._track_best(d)
        settings = self._settings()
        status = d.get("status")
        if status == "accepted" and not settings.get("store_accepted_shares", True):
            self.stats["skipped_shares"] += 1
            return
        row = {k: d.get(k) for k in SHARE_COLUMNS}
        if status == "accepted":
            row["header_hex"] = None          # Vollstaendige Diagnose nur fuer Auffaelliges (spart Platz)
        for k in ("meets_share_target", "meets_network_target"):
            if row[k] is not None:
                row[k] = int(bool(row[k]))
        if len(self._shares) == self._shares.maxlen:
            self.stats["dropped_shares"] += 1
        self._shares.append(row)

    def on_event(self, ev: dict) -> None:
        if len(self._events) == self._events.maxlen:
            self.stats["dropped_events"] += 1
        self._events.append(dict(ev))
        if ev.get("type") == "internal_error":
            self._critical.append(("error", {"time": ev.get("time", self._clock()), "source": "stratum",
                                             "message": "internal error while handling a stratum message",
                                             "detail": _json({"session": ev.get("session")})}))

    def on_block_event(self, ev: dict) -> None:
        self._new_block(ev.get("hash"))
        self._critical.append(("block", dict(ev)))

    def log_error(self, source: str, message: str, detail: Any = None) -> None:
        self._critical.append(("error", {"time": self._clock(), "source": source, "message": str(message)[:1000],
                                         "detail": None if detail is None else _json(detail)}))

    def record_node_status(self, status: dict) -> None:
        """Wird oft aufgerufen; geschrieben wird nur bei Zustandswechsel oder alle `node_status_interval` s."""
        now = status.get("updated_at") or self._clock()
        state = status.get("state")
        if state != self._last_node_state or now - self._last_node_write >= self.node_status_interval:
            self._last_node_state, self._last_node_write = state, now
            self._node.append(dict(status, _time=now))

    def save_miners(self, rows: list[dict]) -> None:
        self._miners = {r["worker"]: r for r in rows if isinstance(r, dict) and r.get("worker")}

    # -- Schreiben ----------------------------------------------------------------
    def pending(self) -> int:
        return len(self._shares) + len(self._events) + len(self._critical) + len(self._node) + (1 if self._miners else 0)

    def flush(self) -> int:
        """Schreibt alles Anstehende in EINER Transaktion. Bei einem Datenbankfehler bleibt alles erhalten."""
        shares, events = list(self._shares), list(self._events)
        critical, node = list(self._critical), list(self._node)
        miners = self._miners
        round_dirty, round_row = self._round_dirty, dict(self._round)
        if not (shares or events or critical or node or miners or round_dirty):
            return 0
        self._shares.clear(); self._events.clear(); self._critical.clear(); self._node.clear(); self._miners = None
        self._round_dirty = False
        try:
            with self.db.transaction() as c:
                if shares:
                    c.executemany(f"INSERT INTO shares({','.join(SHARE_COLUMNS)}) VALUES ({','.join('?' * len(SHARE_COLUMNS))})",
                                  [tuple(r[k] for k in SHARE_COLUMNS) for r in shares])
                for ev in events:
                    self._write_event(c, ev)
                for kind, item in critical:
                    (self._write_block if kind == "block" else self._write_error)(c, item)
                for st in node:
                    self._write_node(c, st)
                if miners:
                    self._write_miners(c, list(miners.values()))
                if round_dirty:
                    self._write_round(c, round_row)
        except (DatabaseError, Exception) as exc:  # noqa: BLE001 - alles zurueckstellen, spaeter erneut versuchen
            self.stats["flush_errors"] += 1
            self._round_dirty = self._round_dirty or round_dirty
            log.error("flush failed, keeping %d items: %s", len(shares) + len(events) + len(critical) + len(node), exc)
            self._shares.extendleft(reversed(shares)); self._events.extendleft(reversed(events))
            self._critical.extendleft(reversed(critical)); self._node.extendleft(reversed(node))
            if miners and self._miners is None:
                self._miners = miners
            return 0
        n = len(shares) + len(events) + len(critical) + len(node) + (1 if miners else 0)
        self.stats["written"] += n
        return n

    @staticmethod
    def _write_event(c, ev: dict) -> None:
        t, now = ev.get("type"), ev.get("time", time.time())
        if t == "connected":
            c.execute("INSERT INTO miner_connections(session,ip,port,connected_at) VALUES (?,?,?,?)",
                      (ev.get("session"), ev.get("ip"), ev.get("port"), now))
        elif t == "subscribed":
            c.execute("UPDATE miner_connections SET user_agent=? WHERE session=?", (ev.get("user_agent"), ev.get("session")))
        elif t == "authorized":
            c.execute("UPDATE miner_connections SET worker=COALESCE(worker,?), authorized_at=COALESCE(authorized_at,?) "
                      "WHERE session=?", (ev.get("worker"), now, ev.get("session")))
        elif t == "disconnected":
            cur = c.execute("UPDATE miner_connections SET disconnected_at=?, reason=?, accepted=?, rejected=?, stale=?, "
                            "duration=? WHERE session=?", (now, ev.get("reason"), ev.get("accepted"), ev.get("rejected"),
                                                           ev.get("stale"), ev.get("duration"), ev.get("session")))
            if cur.rowcount == 0:
                c.execute("INSERT INTO miner_connections(session,ip,connected_at,disconnected_at,reason,accepted,rejected,"
                          "stale,duration) VALUES (?,?,?,?,?,?,?,?,?)",
                          (ev.get("session"), ev.get("ip"), now - (ev.get("duration") or 0), now, ev.get("reason"),
                           ev.get("accepted"), ev.get("rejected"), ev.get("stale"), ev.get("duration")))
        elif t == "difficulty_changed":
            c.execute("INSERT INTO difficulty_changes(time,session,worker,ip,old,new,reason,hashrate) VALUES (?,?,?,?,?,?,?,?)",
                      (now, ev.get("session"), ev.get("worker"), ev.get("ip"), ev.get("old"), ev.get("new"),
                       ev.get("reason"), ev.get("hashrate")))
        elif t in ("authorize_failed", "connection_rejected", "internal_error"):
            level = "ERROR" if t == "internal_error" else "WARNING"
            c.execute("INSERT INTO pool_events(time,level,type,message,data) VALUES (?,?,?,?,?)",
                      (now, level, t, ev.get("reason") or t, _json({k: v for k, v in ev.items() if k not in ("type", "time")})))
        else:
            c.execute("INSERT INTO pool_events(time,level,type,message,data) VALUES (?,?,?,?,?)",
                      (now, "INFO", str(t), None, _json({k: v for k, v in ev.items() if k not in ("type", "time")})))

    @staticmethod
    def _write_block(c, ev: dict) -> None:
        now = ev.get("time", time.time())
        history = json.dumps(ev.get("history") or [], default=str)
        c.execute(
            "INSERT INTO blocks(hash,height,prev_hash,found_at,worker,session,template_id,reward_units,payout_script,"
            "payout_address,header_hex,block_hex,status,submit_result,reject_reason,rpc_code,confirmations,submit_attempts,"
            "history,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(hash) DO UPDATE SET status=excluded.status, submit_result=excluded.submit_result, "
            "reject_reason=excluded.reject_reason, rpc_code=excluded.rpc_code, confirmations=excluded.confirmations, "
            "submit_attempts=excluded.submit_attempts, history=excluded.history, updated_at=excluded.updated_at, "
            "block_hex=COALESCE(excluded.block_hex, blocks.block_hex)",
            (ev["hash"], ev["height"], ev.get("prev_hash"), ev.get("found_at", now), ev.get("worker"), ev.get("session"),
             ev.get("template_id"), ev.get("reward_units"), ev.get("payout_script"), ev.get("payout_address"),
             ev.get("header_hex"), ev.get("block_hex"), ev.get("status", "candidate"), ev.get("submit_result"),
             ev.get("reject_reason"), ev.get("rpc_code"), ev.get("confirmations"), ev.get("submit_attempts", 0),
             history, ev.get("updated_at") or now))
        note = (ev.get("history") or [[None, None, None]])[-1][2] if ev.get("history") else None
        c.execute("INSERT INTO block_events(time,hash,type,status,note) VALUES (?,?,?,?,?)",
                  (now, ev["hash"], ev.get("type", "block"), ev.get("status"), note))

    @staticmethod
    def _write_error(c, e: dict) -> None:
        c.execute("INSERT INTO error_log(time,source,message,detail) VALUES (?,?,?,?)",
                  (e["time"], e["source"], e["message"], e.get("detail")))

    @staticmethod
    def _write_node(c, st: dict) -> None:
        data = {k: v for k, v in st.items() if k != "_time"}
        c.execute("INSERT INTO node_status(time,state,chain,blocks,headers,peers,sync_percent,difficulty,"
                  "data) VALUES (?,?,?,?,?,?,?,?,?)",
                  (st["_time"], st.get("state") or "unknown", st.get("chain"), st.get("blocks"), st.get("headers"),
                   st.get("peers"), st.get("sync_percent_estimate"), st.get("difficulty_tip"),
                   _json(data)))

    @staticmethod
    def _write_round(c, r: dict) -> None:
        cols = ("since", "best_difficulty", "best_worker", "best_time", "block_hash", "prev_best_difficulty", "prev_best_worker")
        c.execute(f"INSERT INTO pool_round(id,{','.join(cols)}) VALUES (1,{','.join('?' * len(cols))}) "
                  f"ON CONFLICT(id) DO UPDATE SET {','.join(f'{k}=excluded.{k}' for k in cols)}", [r[k] for k in cols])

    @staticmethod
    def _write_miners(c, rows: list[dict]) -> None:
        cols = ",".join(MINER_COLUMNS)
        updates = ",".join(f"{k}=excluded.{k}" for k in MINER_COLUMNS if k != "worker")
        for r in rows:
            vals = [json.dumps(r.get(k) or {}) if k == "rejected_by_reason" else r.get(k) for k in MINER_COLUMNS]
            c.execute(f"INSERT INTO miners({cols}) VALUES ({','.join('?' * len(MINER_COLUMNS))}) "
                      f"ON CONFLICT(worker) DO UPDATE SET {updates}", vals)

    def load_miners(self) -> list[dict]:
        out = []
        for row in self.db.query("SELECT * FROM miners"):
            try:
                row["rejected_by_reason"] = json.loads(row.get("rejected_by_reason") or "{}")
            except ValueError:
                row["rejected_by_reason"] = {}
            out.append(row)
        return out

    # -- Aufraeumen --------------------------------------------------------------
    def prune(self, now: float | None = None) -> dict[str, int]:
        """Loescht alte Shares/Ereignisse nach den Aufbewahrungsfristen. Bloecke, Miner und Adressverlauf bleiben."""
        now = self._clock() if now is None else now
        s = self._settings()
        share_cut = now - 86400 * s.get("share_retention_days", 7)
        event_cut = now - 86400 * s.get("event_retention_days", 90)
        out = {}
        with self.db.transaction() as c:
            for table, col, cut in (("shares", "time", share_cut), ("pool_events", "time", event_cut),
                                    ("difficulty_changes", "time", event_cut), ("node_status", "time", share_cut),
                                    ("error_log", "time", event_cut), ("miner_connections", "connected_at", event_cut),
                                    ("sessions", "expires_at", now)):
                out[table] = c.execute(f"DELETE FROM {table} WHERE {col} < ?", (cut,)).rowcount
        return out

    # -- Hintergrundlauf ------------------------------------------------------------
    async def run(self, interval: float = 1.0) -> None:
        while True:
            await asyncio.sleep(interval)
            try:
                await asyncio.to_thread(self.flush)
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                log.exception("flush loop error")

    async def start(self, interval: float = 1.0) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self.run(interval))

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None
        await asyncio.to_thread(self.flush)           # Rest noch schreiben
