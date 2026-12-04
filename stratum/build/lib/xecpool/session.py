"""Eine Miner-Verbindung (Phase 5)."""
from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass, field

from .protocol import format_difficulty


@dataclass
class Session:
    session_id: str
    peer_ip: str
    peer_port: int
    extranonce1: bytes
    writer: asyncio.StreamWriter
    connected_at: float = field(default_factory=time.time)
    last_activity: float = field(default_factory=time.time)
    last_share_at: float | None = None
    user_agent: str = ""
    subscribed: bool = False
    workers: dict[str, str | None] = field(default_factory=dict)   # worker -> Adressteil
    version_mask: int = 0
    difficulty: float = 1.0
    prev_difficulty: float | None = None   # fuer Shares, die noch zum alten Wert berechnet wurden
    difficulty_changed_at: float | None = None
    suggested_difficulty: float | None = None
    accepted: int = 0
    rejected: int = 0
    stale: int = 0
    protocol_errors: int = 0
    closed: bool = False
    _lock: asyncio.Lock = field(default_factory=asyncio.Lock, repr=False)

    @property
    def authorized(self) -> bool:
        return bool(self.workers)

    @property
    def ready(self) -> bool:
        return self.subscribed and self.authorized and not self.closed

    async def send(self, obj: dict, timeout: float = 10.0) -> None:
        """Eine JSON-Zeile senden. Langsame/tote Gegenstelle -> Verbindung schliessen."""
        if self.closed:
            return
        data = (json.dumps(obj, separators=(",", ":")) + "\n").encode()
        async with self._lock:
            try:
                self.writer.write(data)
                await asyncio.wait_for(self.writer.drain(), timeout)
            except (ConnectionError, OSError, asyncio.TimeoutError):
                self.close()

    async def send_difficulty(self, diff: float) -> None:
        value = format_difficulty(diff)
        if self.difficulty != diff:
            self.prev_difficulty, self.difficulty_changed_at = self.difficulty, time.time()
        self.difficulty = float(diff)
        await self.send({"id": None, "method": "mining.set_difficulty", "params": [value]})

    def close(self) -> None:
        if not self.closed:
            self.closed = True
            try:
                self.writer.close()
            except Exception:  # noqa: BLE001
                pass
