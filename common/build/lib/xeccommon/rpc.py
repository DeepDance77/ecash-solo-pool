"""Minimaler JSON-RPC-Client fuer die eCash-Node (Bitcoin ABC, nur Standardbibliothek).

Verhalten (Bitcoin-Core-Familie, noch NICHT gegen eine echte eCash-Node gemessen, siehe docs/LIVE-CHECKS.md):
- RPC-Fehler kommen als JSON-Objekt {"error": {"code", "message"}}, meist mit HTTP 500.
- -28 bedeutet: Node startet noch (Warmup).
Zugangsdaten werden nie in repr() oder Fehlermeldungen ausgegeben.
"""
from __future__ import annotations

import asyncio
import base64
import itertools
import json
import socket
import urllib.error
import urllib.request
from typing import Any

RPC_MISC_ERROR = -1
RPC_CLIENT_NOT_CONNECTED = -9
RPC_CLIENT_IN_INITIAL_DOWNLOAD = -10
RPC_IN_WARMUP = -28


class RpcConnectionError(Exception):
    """Node nicht erreichbar oder unbrauchbare Antwort."""


class RpcTimeout(RpcConnectionError):
    """Zeitueberschreitung (bei Long-Poll normal, kein Fehler der Node)."""


class RpcAuthError(Exception):
    """HTTP 401/403: Zugangsdaten falsch."""


class RpcError(Exception):
    """RPC-Fehlerobjekt der Node."""

    def __init__(self, code: int, message: str, method: str | None = None):
        super().__init__(f"RPC error {code} in {method or '?'}: {message}")
        self.code = code
        self.message = message
        self.method = method


class RpcWarmup(RpcError):
    """Fehler -28: Node laeuft noch hoch."""


def load_env_file(path: str) -> dict[str, str]:
    """Liest KEY=VALUE-Zeilen (Kommentare mit # erlaubt)."""
    out: dict[str, str] = {}
    with open(path, encoding="utf-8") as fh:
        for raw in fh:
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            out[key.strip()] = value.strip()
    return out


class RpcClient:
    def __init__(self, url: str, user: str, password: str, timeout: float = 10.0):
        self.url = url
        self.timeout = timeout
        self._user = user
        token = base64.b64encode(f"{user}:{password}".encode()).decode()
        self._auth = f"Basic {token}"
        self._ids = itertools.count(1)
        # Keine Proxy-Umgebungsvariablen verwenden: RPC ist rein intern.
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def __repr__(self) -> str:
        return f"RpcClient(url={self.url!r}, user={self._user!r}, password=***)"

    @classmethod
    def from_env_file(cls, path: str, host: str, timeout: float = 10.0) -> "RpcClient":
        env = load_env_file(path)
        port = env.get("RPC_PORT", "8332")
        return cls(f"http://{host}:{port}/", env["RPC_USER"], env["RPC_PASSWORD"], timeout)

    def call(self, method: str, params: list | dict | None = None, timeout: float | None = None) -> Any:
        body = json.dumps(
            {"jsonrpc": "1.0", "id": next(self._ids), "method": method, "params": params if params is not None else []}
        ).encode()
        req = urllib.request.Request(
            self.url, data=body, method="POST",
            headers={"Content-Type": "application/json", "Authorization": self._auth},
        )
        try:
            with self._opener.open(req, timeout=timeout or self.timeout) as resp:
                raw = resp.read()
                status = resp.status
        except urllib.error.HTTPError as exc:
            status = exc.code
            raw = exc.read()
            if status in (401, 403):
                raise RpcAuthError("RPC authentication failed") from None
        except (urllib.error.URLError, socket.timeout, TimeoutError, ConnectionError, OSError) as exc:
            reason = getattr(exc, "reason", exc)
            if isinstance(reason, (socket.timeout, TimeoutError)):
                raise RpcTimeout("request timed out") from None
            raise RpcConnectionError(f"cannot reach node: {type(reason).__name__}") from None

        try:
            payload = json.loads(raw)
        except (ValueError, UnicodeDecodeError):
            raise RpcConnectionError(f"invalid response (HTTP {status})") from None
        if not isinstance(payload, dict):
            raise RpcConnectionError(f"invalid response (HTTP {status})")

        err = payload.get("error")
        if err:
            code = int(err.get("code", RPC_MISC_ERROR)) if isinstance(err, dict) else RPC_MISC_ERROR
            msg = str(err.get("message", "")) if isinstance(err, dict) else str(err)
            cls = RpcWarmup if code == RPC_IN_WARMUP else RpcError
            raise cls(code, msg, method)
        if "result" not in payload:
            raise RpcConnectionError(f"response without result (HTTP {status})")
        return payload["result"]

    async def acall(self, method: str, params: list | dict | None = None, timeout: float | None = None) -> Any:
        return await asyncio.to_thread(self.call, method, params, timeout)
