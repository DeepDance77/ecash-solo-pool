"""Stratum-V1-Server (Phase 5): Protokoll, Sessions, Job-Verteilung.

Nicht Teil dieser Phase (kommt spaeter, ueber Schnittstellen angebunden):
- Job-Aufbau mit Coinbase/Auszahladresse (Phase 6), Share-Pruefung (Phase 7),
  Blockeinreichung (Phase 8), VarDiff (Phase 9).
Der Standard-ShareHandler lehnt deshalb JEDEN Share ausdruecklich ab.
"""
from __future__ import annotations

import asyncio
import inspect
import logging
import os
import time
from collections import Counter
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Protocol

from . import protocol as P
from .jobs import Job, JobRegistry
from .session import Session

log = logging.getLogger("xecpool.stratum")


@dataclass
class StratumConfig:
    host: str = "0.0.0.0"
    port: int = 9877
    extranonce2_size: int = 4
    initial_difficulty: float = 1.0
    max_connections: int = 100
    max_connections_per_ip: int = 32
    miner_timeout: float = 900.0
    max_line_bytes: int = 16384
    max_protocol_errors: int = 10
    version_rolling_mask: int = P.BIP320_VERSION_MASK

    def validate(self) -> None:
        if not 2 <= self.extranonce2_size <= 8:
            raise ValueError("extranonce2_size must be 2..8")
        if not 1 <= self.port <= 65535 and self.port != 0:
            raise ValueError("invalid port")
        if not (self.initial_difficulty > 0):
            raise ValueError("initial_difficulty must be > 0")
        if self.max_connections < 1 or self.max_connections_per_ip < 1:
            raise ValueError("connection limits must be >= 1")
        if self.miner_timeout <= 0 or self.max_line_bytes < 256 or self.max_protocol_errors < 1:
            raise ValueError("invalid limits")


@dataclass(frozen=True)
class SubmitParams:
    worker: str
    job_id: str
    extranonce2: bytes
    ntime: int
    nonce: int
    version_bits: int | None


@dataclass(frozen=True)
class ShareResult:
    accepted: bool
    code: int | None = None
    message: str | None = None


@dataclass(frozen=True)
class AuthResult:
    ok: bool
    worker: str = ""
    address: str | None = None
    reason: str = ""


class ShareHandler(Protocol):
    async def handle_submit(self, session: Session, params: SubmitParams) -> ShareResult: ...


class Authorizer(Protocol):
    async def authorize(self, username: str, password: str) -> AuthResult: ...


class RejectAllShares:
    """Standard bis Phase 7: lehnt ausdruecklich ab (kein stilles Akzeptieren)."""

    async def handle_submit(self, session: Session, params: SubmitParams) -> ShareResult:
        return ShareResult(False, P.ERR_OTHER, "share validation not available")


class DefaultAuthorizer:
    """Akzeptiert 'ADRESSE.worker' bzw. 'worker'. Die Auszahlung geht IMMER an die Adresse des
    Betreibers; der Adressteil des Benutzernamens ist nur Anzeige. Mit require_address_match=True
    werden abweichende Adressen abgelehnt."""

    def __init__(self, payout_address: str | None = None, require_address_match: bool = False):
        self.payout_address = payout_address
        self.require_address_match = require_address_match

    async def authorize(self, username: str, password: str) -> AuthResult:
        try:
            addr, worker = P.parse_user(username)
        except P.ProtocolError as exc:
            return AuthResult(False, reason=exc.message)
        if self.require_address_match and self.payout_address and addr != self.payout_address:
            return AuthResult(False, reason="address does not match configured payout address")
        return AuthResult(True, worker=worker, address=addr)


EventCallback = Callable[[dict], Any]


class StratumServer:
    def __init__(self, config: StratumConfig | None = None, *, registry: JobRegistry | None = None,
                 share_handler: ShareHandler | None = None, authorizer: Authorizer | None = None,
                 on_event: EventCallback | None = None, difficulty_policy: Any = None):
        self.config = config or StratumConfig()
        self.config.validate()
        self.registry = registry or JobRegistry()
        self.share_handler: ShareHandler = share_handler or RejectAllShares()
        self.authorizer: Authorizer = authorizer or DefaultAuthorizer()
        self.on_event = on_event
        self.difficulty_policy = difficulty_policy   # z. B. VarDiffManager (initial_difficulty, session_closed)
        self.sessions: dict[str, Session] = {}
        self._per_ip: Counter[str] = Counter()
        self._en1_counter = int.from_bytes(os.urandom(4), "big")
        self._server: asyncio.AbstractServer | None = None
        self.rejected_connections = 0

    # -- Lebenszyklus ------------------------------------------------------
    async def start(self) -> None:
        self._server = await asyncio.start_server(
            self._handle_client, self.config.host, self.config.port, limit=self.config.max_line_bytes)

    @property
    def port(self) -> int:
        assert self._server is not None and self._server.sockets
        return self._server.sockets[0].getsockname()[1]

    async def stop(self) -> None:
        """Erst keine neuen Verbindungen, dann alle Sessions schliessen, dann warten.

        Reihenfolge ist wichtig: Server.wait_closed() wartet ab Python 3.12 auf alle offenen
        Verbindungen und wuerde sonst ewig blockieren."""
        server, self._server = self._server, None
        if server:
            server.close()
        for s in list(self.sessions.values()):
            s.close()
        if server:
            try:
                await asyncio.wait_for(server.wait_closed(), 5.0)
            except asyncio.TimeoutError:
                log.warning("stratum server: connections did not close within 5s")

    # -- Hilfen ------------------------------------------------------------
    def _emit(self, type_: str, **data: Any) -> None:
        if self.on_event is None:
            return
        try:
            res = self.on_event({"type": type_, "time": time.time(), **data})
            if inspect.isawaitable(res):
                asyncio.ensure_future(res)
        except Exception:  # noqa: BLE001 - Ereignisse duerfen den Server nie stoeren
            log.exception("event callback failed")

    def _new_extranonce1(self) -> bytes:
        used = {s.extranonce1 for s in self.sessions.values()}
        for _ in range(1 << 16):
            self._en1_counter = (self._en1_counter + 1) & 0xFFFFFFFF
            en1 = self._en1_counter.to_bytes(4, "big")
            if en1 not in used:
                return en1
        raise RuntimeError("no free extranonce1")

    async def broadcast_job(self, job: Job) -> None:
        targets = [s for s in self.sessions.values() if s.ready]
        msg = {"id": None, "method": "mining.notify", "params": job.notify_params()}
        await asyncio.gather(*(s.send(msg) for s in targets), return_exceptions=True)

    async def resend_job(self, s: Session, clean: bool = False) -> None:
        """Aktuellen Job erneut senden (z. B. damit eine neue Difficulty sofort greift)."""
        job = self.registry.current
        if job is None or not s.ready:
            return
        params = job.notify_params()
        params[-1] = clean
        await s.send({"id": None, "method": "mining.notify", "params": params})

    async def set_session_difficulty(self, s: Session, diff: float, reason: str, *, old: float | None = None,
                                     hashrate: float | None = None) -> None:
        """Difficulty NUR fuer diesen Miner aendern (andere Verbindungen bleiben unberuehrt)."""
        before = s.difficulty if old is None else old
        await s.send_difficulty(diff)
        await self.resend_job(s, clean=False)
        self._emit("difficulty_changed", session=s.session_id, worker=next(iter(s.workers), None), ip=s.peer_ip,
                   old=before, new=diff, reason=reason, hashrate=hashrate)

    async def _send_initial(self, s: Session) -> None:
        if self.difficulty_policy is not None:
            s.difficulty = float(self.difficulty_policy.initial_difficulty(s))   # Startwert je Miner
        await s.send_difficulty(s.difficulty)
        self._emit("difficulty_changed", session=s.session_id, worker=next(iter(s.workers), None), ip=s.peer_ip,
                   old=None, new=s.difficulty, reason="initial", hashrate=None)
        job = self.registry.current
        if job is not None:
            params = job.notify_params()
            params[-1] = True   # neuer Miner: clean_jobs
            await s.send({"id": None, "method": "mining.notify", "params": params})

    # -- Verbindung --------------------------------------------------------
    async def _handle_client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        peer = writer.get_extra_info("peername") or ("?", 0)
        ip, port = str(peer[0]), int(peer[1])
        if len(self.sessions) >= self.config.max_connections or self._per_ip[ip] >= self.config.max_connections_per_ip:
            self.rejected_connections += 1
            self._emit("connection_rejected", ip=ip)
            writer.close()
            return
        sid = os.urandom(4).hex()
        s = Session(sid, ip, port, self._new_extranonce1(), writer, difficulty=self.config.initial_difficulty)
        self.sessions[sid] = s
        self._per_ip[ip] += 1
        self._emit("connected", session=sid, ip=ip, port=port)
        reason = "closed"
        try:
            while not s.closed:
                try:
                    line = await asyncio.wait_for(reader.readuntil(b"\n"), self.config.miner_timeout)
                except asyncio.TimeoutError:
                    reason = "timeout"
                    break
                except asyncio.IncompleteReadError:
                    reason = "eof"
                    break
                except (asyncio.LimitOverrunError, ValueError):
                    reason = "line-too-long"
                    break
                except (ConnectionError, OSError):
                    reason = "connection-error"
                    break
                s.last_activity = time.time()
                if not await self._dispatch(s, line):
                    reason = "too-many-protocol-errors"
                    break
        finally:
            s.close()
            self.sessions.pop(sid, None)
            if self.difficulty_policy is not None:
                try:
                    self.difficulty_policy.session_closed(s)
                except Exception:  # noqa: BLE001
                    log.exception("difficulty policy session_closed failed")
            release = getattr(self.share_handler, "forget_session", None)
            if callable(release):
                try:
                    release(sid)   # z. B. Duplikat-Speicher der Share-Pruefung freigeben
                except Exception:  # noqa: BLE001
                    log.exception("forget_session failed")
            self._per_ip[ip] -= 1
            if self._per_ip[ip] <= 0:
                del self._per_ip[ip]
            self._emit("disconnected", session=sid, ip=ip, reason=reason, workers=list(s.workers),
                       accepted=s.accepted, rejected=s.rejected, stale=s.stale,
                       duration=round(time.time() - s.connected_at, 1))

    async def _reply(self, s: Session, mid: Any, result: Any = None, error: Any = None) -> None:
        await s.send({"id": mid, "result": result, "error": error})

    async def _dispatch(self, s: Session, line: bytes) -> bool:
        """False = Verbindung beenden."""
        mid = None
        try:
            msg = P.parse_message(line)
            mid = P.message_id(msg)
            method = msg.get("method")
            if method is None:
                return True   # Antwort des Miners auf eine Server-Anfrage: ignorieren
            if not isinstance(method, str):
                raise P.ProtocolError(P.ERR_OTHER, "invalid method")
            params = P.message_params(msg)
            handler = {
                "mining.subscribe": self._h_subscribe, "mining.authorize": self._h_authorize,
                "mining.configure": self._h_configure, "mining.submit": self._h_submit,
                "mining.suggest_difficulty": self._h_suggest, "mining.extranonce.subscribe": self._h_noop_true,
            }.get(method)
            if handler is None:
                raise P.ProtocolError(P.ERR_OTHER, "unknown method")
            await handler(s, mid, params)
        except P.ProtocolError as exc:
            s.protocol_errors += 1
            await self._reply(s, mid, None, exc.as_error())
            if s.protocol_errors >= self.config.max_protocol_errors:
                return False
        except Exception:  # noqa: BLE001 - interner Fehler: Anfrage ablehnen, Verbindung behalten
            log.exception("internal error while handling a stratum message")
            self._emit("internal_error", session=s.session_id)
            s.protocol_errors += 1
            await self._reply(s, mid, None, [P.ERR_OTHER, "internal error", None])
            if s.protocol_errors >= self.config.max_protocol_errors:
                return False
        return True

    # -- Methoden ----------------------------------------------------------
    async def _h_subscribe(self, s: Session, mid: Any, params: list) -> None:
        if params and isinstance(params[0], str):
            s.user_agent = "".join(c for c in params[0][:64] if c.isprintable())
        s.subscribed = True
        result = [[["mining.set_difficulty", s.session_id], ["mining.notify", s.session_id]],
                  s.extranonce1.hex(), self.config.extranonce2_size]
        await self._reply(s, mid, result)
        self._emit("subscribed", session=s.session_id, user_agent=s.user_agent)
        if s.authorized:
            await self._send_initial(s)

    async def _h_authorize(self, s: Session, mid: Any, params: list) -> None:
        if not params or not isinstance(params[0], str):
            raise P.ProtocolError(P.ERR_UNAUTHORIZED, "missing username")
        password = params[1] if len(params) > 1 and isinstance(params[1], str) else ""
        res = await self.authorizer.authorize(params[0], password)
        if not res.ok:
            self._emit("authorize_failed", session=s.session_id, reason=res.reason, ip=s.peer_ip,
                       username="".join(c for c in params[0][:64] if c.isprintable()))
            raise P.ProtocolError(P.ERR_UNAUTHORIZED, res.reason or "unauthorized")
        first = not s.authorized
        s.workers[res.worker] = res.address
        await self._reply(s, mid, True)
        self._emit("authorized", session=s.session_id, worker=res.worker, address=res.address, ip=s.peer_ip)
        if first and s.subscribed:
            await self._send_initial(s)

    async def _h_configure(self, s: Session, mid: Any, params: list) -> None:
        names = params[0] if params and isinstance(params[0], list) else []
        result: dict = {}
        for name in names:
            if name == "version-rolling":
                neg = P.negotiate_version_rolling(self.config.version_rolling_mask, params)
                result.update(neg)
                if neg.get("version-rolling"):
                    s.version_mask = int(neg["version-rolling.mask"], 16)
            elif isinstance(name, str):
                result[name] = False   # nicht unterstuetzte Erweiterung
        await self._reply(s, mid, result)

    async def _h_suggest(self, s: Session, mid: Any, params: list) -> None:
        try:
            s.suggested_difficulty = float(P.format_difficulty(params[0])) if params else None
        except (ValueError, TypeError):
            s.suggested_difficulty = None
        await self._reply(s, mid, True)

    async def _h_noop_true(self, s: Session, mid: Any, params: list) -> None:
        await self._reply(s, mid, True)

    async def _h_submit(self, s: Session, mid: Any, params: list) -> None:
        if not s.subscribed:
            raise P.ProtocolError(P.ERR_NOT_SUBSCRIBED, "not subscribed")
        if len(params) not in (5, 6):
            raise P.ProtocolError(P.ERR_OTHER, "mining.submit needs 5 or 6 params")
        worker_full, job_id, en2, ntime, nonce = params[:5]
        if not isinstance(worker_full, str) or not isinstance(job_id, str) or not 1 <= len(job_id) <= 64:
            raise P.ProtocolError(P.ERR_OTHER, "invalid worker or job id")
        try:
            _addr, worker = P.parse_user(worker_full)
        except P.ProtocolError:
            raise P.ProtocolError(P.ERR_UNAUTHORIZED, "unauthorized worker") from None
        if worker not in s.workers:
            raise P.ProtocolError(P.ERR_UNAUTHORIZED, "unauthorized worker")
        en2_b = P.parse_hex(en2, self.config.extranonce2_size, "extranonce2")
        ntime_b = P.parse_hex(ntime, 4, "ntime")
        nonce_b = P.parse_hex(nonce, 4, "nonce")
        vbits = None
        if len(params) == 6:
            if not s.version_mask:
                raise P.ProtocolError(P.ERR_OTHER, "version rolling not negotiated")
            vbits = int.from_bytes(P.parse_hex(params[5], 4, "version_bits"), "big")
            if vbits & ~s.version_mask & 0xFFFFFFFF:
                raise P.ProtocolError(P.ERR_OTHER, "version bits outside negotiated mask")
        sp = SubmitParams(worker, job_id, en2_b, int.from_bytes(ntime_b, "big"), int.from_bytes(nonce_b, "big"), vbits)
        res = await self.share_handler.handle_submit(s, sp)
        s.last_share_at = time.time()
        if res.accepted:
            s.accepted += 1
            await self._reply(s, mid, True)
            return
        if res.code in (P.ERR_JOB_NOT_FOUND,):
            s.stale += 1
        else:
            s.rejected += 1
        await self._reply(s, mid, None if res.code else False,
                          [res.code, res.message or "rejected", None] if res.code else None)
