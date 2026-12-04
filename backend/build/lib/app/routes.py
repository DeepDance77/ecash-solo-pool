"""Routentabelle und Dispatcher (Phase 11d). Unabhaengig vom Web-Framework.

Die FastAPI-Schicht ruft nur `handle_request` auf. Hier liegt alles, was getestet sein muss:
Pfadzuordnung, Host-/Origin-Schutz, JSON-Pruefung, Fehlerabbildung (nie ein Stacktrace nach aussen) und Sicherheits-Header.
Es gibt KEIN Passwort und keine Anmeldung (ab 0.2.0). Schutz: nur im lokalen Netz erreichbar machen (siehe docs/12)."""
from __future__ import annotations

import inspect
import ipaddress
import json
import logging
import math
import os
import re
from dataclasses import dataclass
from typing import Any, Callable
from urllib.parse import urlsplit

from .service import ApiError, ApiService

log = logging.getLogger("xecpool.api")
MAX_BODY = 1024 * 1024

SECURITY_HEADERS = {"X-Content-Type-Options": "nosniff", "Cache-Control": "no-store", "X-Frame-Options": "DENY",
                    "Referrer-Policy": "no-referrer"}


@dataclass(frozen=True)
class Route:
    method: str
    pattern: str
    handler: str
    args: tuple = ()          # welche Kontextwerte der Handler bekommt: path, query, body, ip, host, user

    @property
    def regex(self) -> re.Pattern:
        return re.compile("^" + re.sub(r"\{(\w+)\}", r"(?P<\1>[^/]+)", self.pattern) + "$")


ROUTES: list[Route] = [
    Route("GET", "/api/health/live", "_live"),
    Route("GET", "/api/overview", "overview"),
    Route("GET", "/api/node", "node"),
    Route("GET", "/api/pool", "pool_info"),
    Route("GET", "/api/miners", "miners"),
    Route("GET", "/api/miners/{worker}", "miner", args=("path:worker",)),
    Route("GET", "/api/attempts", "attempts", args=("query",)),
    Route("GET", "/api/settings", "get_settings"),
    Route("PUT", "/api/settings", "update_settings", args=("body", "user")),
    Route("GET", "/api/payout", "get_payout"),
    Route("PUT", "/api/payout", "set_payout", args=("body", "user")),
    Route("GET", "/api/connection", "connection_info", args=("host",)),
    Route("GET", "/api/blocks", "blocks", args=("query",)),
    Route("GET", "/api/blocks/{hash}", "block", args=("path:hash",)),
    Route("GET", "/api/blocks/{hash}/diagnostics", "block_diagnostics", args=("path:hash", "query")),
    Route("GET", "/api/shares", "shares", args=("query",)),
    Route("GET", "/api/shares/{id}", "share", args=("path:id",)),
    Route("GET", "/api/diagnostics/stats", "diagnostic_stats"),
    Route("GET", "/api/events", "events", args=("query",)),
    Route("GET", "/api/errors", "errors", args=("query",)),
    Route("GET", "/api/difficulty", "difficulty_view"),
    Route("GET", "/api/backups", "list_backups"),
    Route("POST", "/api/backups", "create_backup"),
    Route("POST", "/api/backups/restore", "restore_backup", args=("body",)),
    Route("GET", "/api/config/export", "export_config"),
    Route("POST", "/api/config/import", "import_config", args=("body", "user")),
    Route("GET", "/api/health", "health"),
]
_COMPILED = [(r, r.regex) for r in ROUTES]


def jsonable(obj: Any) -> Any:
    """Macht Daten JSON-tauglich: NaN/Infinity -> null, bytes -> Hex, unbekannte Typen -> Text."""
    if isinstance(obj, float):
        return obj if math.isfinite(obj) else None
    if isinstance(obj, (str, int, bool)) or obj is None:
        return obj
    if isinstance(obj, dict):
        return {str(k): jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple, set)):
        return [jsonable(v) for v in obj]
    if isinstance(obj, (bytes, bytearray, memoryview)):
        return bytes(obj).hex()
    return str(obj)


def parse_body(raw: bytes | None) -> Any:
    if raw is None or raw == b"":
        return None
    if len(raw) > MAX_BODY:
        raise ApiError(413, "too_large", "request body too large")
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise ApiError(400, "bad_json", "request body is not valid JSON") from None


def _hostname(value: str | None) -> str:
    """Host-Header oder Origin-Host -> Hostname ohne Port, klein geschrieben (IPv6 in eckigen Klammern bleibt erkannt)."""
    v = (value or "").strip().lower()
    if v.startswith("["):
        return v[1:v.find("]")] if "]" in v else v
    return v.rsplit(":", 1)[0] if v.count(":") == 1 else v


def host_allowed(value: str | None, extra: tuple[str, ...] = ()) -> bool:
    """Schutz gegen DNS-Rebinding: Das Dashboard hat kein Passwort, deshalb antwortet es nur auf Namen, die im lokalen
    Netz ueblich sind: IP-Adressen, localhost, Namen ohne Punkt (umbrel, raspberrypi), *.local/*.lan/*.home/*.internal,
    sowie Namen aus ALLOWED_HOSTS. Ein Angreifer-Name wie evil.example.com wird abgelehnt."""
    h = _hostname(value)
    if not h:
        return True                      # kein Host-Header (kein Browser): nichts zu pruefen
    if h in extra or h == "localhost":
        return True
    try:
        ipaddress.ip_address(h)
        return True
    except ValueError:
        pass
    return "." not in h or h.endswith((".local", ".lan", ".home", ".internal", ".localdomain", ".localhost"))


def allowed_hosts_from_env(env: dict | None = None) -> tuple[str, ...]:
    raw = (env if env is not None else os.environ).get("ALLOWED_HOSTS", "")
    return tuple(h.strip().lower() for h in raw.split(",") if h.strip())


def check_request_origin(method: str, headers: dict[str, str] | None, host: str | None) -> None:
    """Ohne Passwort ist dies der Schutz vor fremden Webseiten im Browser des Besitzers (CSRF / DNS-Rebinding)."""
    h = {str(k).lower(): v for k, v in (headers or {}).items() if isinstance(v, str)}
    host_header = host or h.get("host")
    if not host_allowed(host_header, allowed_hosts_from_env()):
        raise ApiError(403, "host_not_allowed", "this host name is not allowed (set ALLOWED_HOSTS to add it)")
    if method in ("POST", "PUT", "PATCH", "DELETE"):
        if h.get("sec-fetch-site") == "cross-site":
            raise ApiError(403, "cross_site", "cross-site requests are not allowed")
        origin = h.get("origin")
        if origin and origin != "null" and host_header and urlsplit(origin).netloc.lower() != host_header.strip().lower():
            raise ApiError(403, "cross_site", "request origin does not match the dashboard address")
        if origin == "null":
            raise ApiError(403, "cross_site", "request origin is not allowed")


def match(method: str, path: str) -> tuple[Route | None, dict[str, str], list[str]]:
    """-> (Route, Pfadparameter, erlaubte Methoden fuer diesen Pfad)."""
    path = path.rstrip("/") or "/"
    allowed: list[str] = []
    for route, rx in _COMPILED:
        m = rx.match(path)
        if m:
            allowed.append(route.method)
            if route.method == method:
                return route, m.groupdict(), allowed
    return None, {}, allowed


async def _call(fn: Callable, *a: Any) -> Any:
    res = fn(*a)
    return await res if inspect.isawaitable(res) else res


async def handle_request(service: ApiService, method: str, path: str, *, query: dict[str, str] | None = None,
                         raw_body: bytes | None = None, headers: dict[str, str] | None = None, ip: str = "?",
                         host: str | None = None) -> tuple[int, Any, dict[str, str]]:
    """-> (HTTP-Status, JSON-Daten, Header). Wirft nie."""
    out_headers = dict(SECURITY_HEADERS)
    try:
        method = method.upper()
        route, params, allowed = match(method, path)
        if route is None:
            if allowed:
                out_headers["Allow"] = ", ".join(sorted(set(allowed)))
                raise ApiError(405, "method_not_allowed", f"{method} is not allowed here")
            raise ApiError(404, "not_found", "unknown endpoint")
        check_request_origin(method, headers, host)
        body = parse_body(raw_body) if method in ("POST", "PUT") else None
        ctx = {"body": body, "ip": ip, "host": host, "user": "admin", "query": dict(query or {})}
        args: list[Any] = []
        for a in route.args:
            args.append(params[a.split(":", 1)[1]] if a.startswith("path:") else ctx[a])
        if route.handler == "_live":
            result: Any = {"ok": True}
        else:
            result = await _call(getattr(service, route.handler), *args)
        return 200, jsonable(result), out_headers
    except ApiError as exc:
        return exc.status, jsonable(exc.to_dict()), out_headers
    except Exception:  # noqa: BLE001 - nie Details nach aussen geben
        log.exception("unhandled error in %s %s", method, path)
        return 500, {"error": "internal", "message": "internal error"}, out_headers
