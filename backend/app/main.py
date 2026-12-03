"""FastAPI-Transportschicht (Phase 11d).

*** In der Entwicklungsumgebung NICHT mit FastAPI ausgefuehrt ***  (FastAPI ist dort nicht installierbar; der erste echte Lauf auf dem Pi fand den 422-Fehler, siehe unten). Diese Datei enthaelt
absichtlich KEINE Logik: Alle API-Funktionen laufen ueber `routes.handle_request` (getestet). Hier gibt es nur
Transport (HTTP und WebSocket) und das Ausliefern des Frontends. Pruefung bei dir: `python scripts/smoke_api.py`
(siehe docs/LIVE-CHECKS.md).

Sicherheit:
- Kein Passwort (ab 0.2.0). Host-/Origin-Pruefung in routes.check_request_origin; der WebSocket prueft dasselbe.
- Keine OpenAPI-/Swagger-Seiten.
- Hinter einem Proxy (Umbrel) ist die Client-IP die des Proxys. Nur mit TRUST_PROXY=1 wird X-Forwarded-For
  beachtet; das nur setzen, wenn der Proxy es zuverlaessig selbst setzt.
"""
# WICHTIG: KEIN "from __future__ import annotations" in dieser Datei. FastAPI loest die Typen der Endpunkt-Parameter
# (Request, WebSocket) ueber die Modul-Globals auf; sie werden hier erst in create_app importiert. Mit verzoegerten
# Annotationen hielt FastAPI `request` fuer einen Query-Parameter und antwortete auf jeden /api-Aufruf mit HTTP 422
# (auf dem Raspberry Pi gemessen, Version 0.1.1).
import asyncio
import os
from typing import Any, Callable

from urllib.parse import urlsplit

from .routes import MAX_BODY, check_request_origin, handle_request
from .service import ApiError, ApiService
from .ws import Hub


def build_csp(frame_ancestors_extra: str = "") -> str:
    """Content-Security-Policy fuer die ausgelieferten Dateien. Kein fuehrendes/folgendes Leerzeichen: h11 (uvicorn) lehnt
    solche Header-Werte mit "Illegal header value" ab (auf dem Pi gemessen, Version 0.1.2: alle Seiten lieferten Fehler 500)."""
    ancestors = ("'self' " + (frame_ancestors_extra or "").strip()).strip()
    return ("default-src 'self'; connect-src 'self' ws: wss:; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
            f"frame-ancestors {ancestors}")


def client_ip(request: Any, trust_proxy: bool) -> str:
    if trust_proxy:
        fwd = request.headers.get("x-forwarded-for", "")
        if fwd:
            return fwd.split(",")[0].strip()[:64] or "?"
    return request.client.host if request.client else "?"


def create_app(service: ApiService, hub: Hub, *, static_dir: str | None = None, trust_proxy: bool | None = None,
               on_startup: list[Callable] | None = None, on_shutdown: list[Callable] | None = None) -> Any:
    from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect          # noqa: PLC0415 (nur hier benoetigt)
    from fastapi.responses import FileResponse, JSONResponse

    if trust_proxy is None:
        trust_proxy = os.environ.get("TRUST_PROXY") == "1"
    app = FastAPI(title="eCash Solo Pool", docs_url=None, redoc_url=None, openapi_url=None)

    for fn in on_startup or []:
        app.add_event_handler("startup", fn)
    for fn in on_shutdown or []:
        app.add_event_handler("shutdown", fn)

    @app.api_route("/api/{path:path}", methods=["GET", "POST", "PUT", "DELETE", "PATCH", "OPTIONS", "HEAD"])
    async def api(request: Request, path: str) -> Any:
        length = request.headers.get("content-length")
        if length and length.isdigit() and int(length) > MAX_BODY:
            return JSONResponse({"error": "too_large", "message": "request body too large"}, status_code=413)
        raw = await request.body() if request.method in ("POST", "PUT", "PATCH") else None
        status, data, headers = await handle_request(
            service, request.method, "/api/" + path, query=dict(request.query_params), raw_body=raw,
            headers=dict(request.headers), ip=client_ip(request, trust_proxy), host=request.headers.get("host"))
        return JSONResponse(data, status_code=status, headers=headers)

    @app.websocket("/ws")
    async def ws_endpoint(websocket: WebSocket) -> None:
        await websocket.accept()
        try:
            check_request_origin("GET", dict(websocket.headers), websocket.headers.get("host"))
            origin = websocket.headers.get("origin")
            if origin and urlsplit(origin).netloc.lower() != (websocket.headers.get("host") or "").strip().lower():
                raise ApiError(403, "cross_site", "origin mismatch")
            sub = hub.subscribe()
            if sub is None:
                await websocket.close(code=4429)
                return
        except ApiError:
            await websocket.close(code=4403)
            return
        except (WebSocketDisconnect, ValueError, KeyError):
            try:
                await websocket.close(code=4400)
            except RuntimeError:
                pass
            return

        async def sender() -> None:
            while True:
                await websocket.send_json(await sub.get())

        async def receiver() -> None:           # erkennt das Schliessen durch den Browser
            while True:
                await websocket.receive_text()

        tasks = [asyncio.create_task(sender()), asyncio.create_task(receiver())]
        try:
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for t in tasks:
                t.cancel()
            sub.close()

    if static_dir and os.path.isdir(static_dir):
        root = os.path.realpath(static_dir)
        index = os.path.join(root, "index.html")
        csp = build_csp(os.environ.get("FRAME_ANCESTORS", ""))

        @app.get("/{path:path}", include_in_schema=False)
        async def spa(path: str) -> Any:
            candidate = os.path.realpath(os.path.join(root, path))
            target = candidate if (path and candidate.startswith(root + os.sep) and os.path.isfile(candidate)) else index
            return FileResponse(target, headers={"Content-Security-Policy": csp, "X-Content-Type-Options": "nosniff",
                                                 "Referrer-Policy": "no-referrer"})

    return app
