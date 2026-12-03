#!/usr/bin/env python3
"""Testserver fuer den Browser-Test des Dashboards (Phase 12).
Startet den ECHTEN Pool (Backend, Stratum, SQLite) gegen einen simulierte Node, legt Beispieldaten an (Blockfund, abgelehnte
Shares, zwei Miner) und liefert das gebaute Frontend (frontend/dist) plus /api/* ueber dieselbe Anfrage-Logik wie die
FastAPI-Schicht (routes.handle_request). Die FastAPI-/uvicorn-Schicht selbst wird hier NICHT ausgefuehrt.
Aufruf:  python scripts/e2e_server.py [dist-Ordner]     Ausgabe: 'READY <port> ok' sobald bereit."""
import asyncio
import json
import logging
import mimetypes
import os
import sys
from urllib.parse import parse_qsl, urlsplit

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for p in ("common", "backend", "stratum", "tests"):
    sys.path.insert(0, os.path.join(ROOT, p))

from app.routes import handle_request            # noqa: E402
from test_runtime import ADDR_A, Harness, wait_for   # noqa: E402


async def seed(h: Harness) -> None:
    await h.api("PUT", "/api/payout", {"address": ADDR_A})
    await wait_for(lambda: h.rt.manager.current is not None)
    c = await h.miner("Paddr.rig1")
    await h.next_msg(c, "mining.set_difficulty")
    note = await h.next_msg(c, "mining.notify")
    await h.submit(c, note["params"])
    await h.rt.submitter.wait_idle()
    for i in range(3):
        await c.call("mining.submit", [c.worker, "deadbeef", f"{i:08x}", note["params"][7], f"{i:08x}"], 90 + i)
    c2 = await h.miner("Paddr.rig2")
    await h.next_msg(c2, "mining.set_difficulty")
    c2.w.close()
    await wait_for(lambda: h.rt.miners.get("rig2") and not h.rt.miners.get("rig2")["online"])
    await h.api("POST", "/api/backups")
    await wait_for(lambda: (h.rt.db.query_one("SELECT status FROM blocks") or {}).get("status") == "node_accepted")
    await asyncio.sleep(0.4)
    h.rt.sink.flush()


def make_handler(h: Harness, dist: str):
    root = os.path.realpath(dist)

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            head = await reader.readuntil(b"\r\n\r\n")
            lines = head.decode("latin-1").split("\r\n")
            method, target, _ = lines[0].split(" ", 2)
            headers = {k.strip().lower(): v.strip() for k, v in (ln.split(":", 1) for ln in lines[1:] if ":" in ln)}
            body = await reader.readexactly(int(headers.get("content-length", "0"))) if headers.get("content-length") else b""
            u = urlsplit(target)
            if u.path.startswith("/api/"):
                st, data, hdrs = await handle_request(h.rt.service, method, u.path, query=dict(parse_qsl(u.query)), raw_body=body or None,
                                                      headers=headers,
                                                      ip="127.0.0.1", host=headers.get("host"))
                payload = json.dumps(data).encode()
                ctype = "application/json"
            else:
                rel = u.path.lstrip("/") or "index.html"
                path = os.path.realpath(os.path.join(root, rel))
                if not path.startswith(root + os.sep) or not os.path.isfile(path):
                    path = os.path.join(root, "index.html") if "." not in os.path.basename(rel) else ""
                if path and os.path.isfile(path):
                    st, hdrs, ctype = 200, {}, mimetypes.guess_type(path)[0] or "application/octet-stream"
                    with open(path, "rb") as fh:
                        payload = fh.read()
                else:
                    st, hdrs, ctype, payload = 404, {}, "text/plain", b"not found"
            out = [f"HTTP/1.1 {st} X", f"Content-Type: {ctype}", f"Content-Length: {len(payload)}", "Connection: close"]
            out += [f"{k}: {v}" for k, v in hdrs.items() if k.lower() not in ("content-length", "content-type")]
            writer.write(("\r\n".join(out) + "\r\n\r\n").encode() + payload)
            await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            writer.close()

    return handle


async def main() -> None:
    logging.getLogger("xecpool").setLevel(logging.CRITICAL)
    dist = sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, "frontend", "dist")
    h = Harness()
    await h.start()
    try:
        await seed(h)
        srv = await asyncio.start_server(make_handler(h, dist), "127.0.0.1", 0)
        print(f"READY {srv.sockets[0].getsockname()[1]} ok", flush=True)
        async with srv:
            await asyncio.get_running_loop().run_in_executor(None, sys.stdin.readline)   # Ende, wenn stdin schliesst
    finally:
        await h.stop()


if __name__ == "__main__":
    asyncio.run(main())
