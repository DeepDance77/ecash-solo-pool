#!/usr/bin/env python3
"""Rauchtest der FastAPI-Schicht (backend/app/main.py). Diese Schicht konnte in der Entwicklungsumgebung nicht
ausgefuehrt werden. Vorbereitung bei dir:   pip install fastapi httpx uvicorn
Aufruf (im Projektordner):                  python scripts/smoke_api.py
Er startet die Anwendung im Speicher (mit Attrappen fuer Node und Pool), spricht sie ueber HTTP und WebSocket an
und beendet sich mit Fehlercode, wenn etwas nicht stimmt."""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for p in ("common", "backend", "stratum", "tests"):
    sys.path.insert(0, os.path.join(ROOT, p))

try:
    from fastapi.testclient import TestClient
except ImportError:
    sys.exit("fastapi/httpx fehlen: pip install fastapi httpx uvicorn")

from api_env import Env          # noqa: E402
from app.main import create_app      # noqa: E402
from app.ws import Hub               # noqa: E402

failures = []


def check(name, cond, info=""):
    print(("OK    " if cond else "FEHLER"), name, info if not cond else "")
    if not cond:
        failures.append(name)


env = Env()
hub = Hub()
app = create_app(env.service, hub, static_dir=None)
client = TestClient(app)

check("Lebenszeichen ohne Anmeldung", client.get("/api/health/live").json() == {"ok": True})
check("Uebersicht ohne Anmeldung", client.get("/api/overview").status_code == 200)
check("keine Login-Routen mehr", client.post("/api/auth/login", json={"password": "x"}).status_code in (404, 405))
check("Sicherheits-Header", client.get("/api/overview").headers.get("x-content-type-options") == "nosniff")
check("fremder Host abgewiesen", client.get("/api/overview", headers={"host": "evil.example.com"}).status_code == 403)
check("fremde Herkunft abgewiesen", client.put("/api/settings", json={"settings": {"stratum_port": 4000}},
                                              headers={"origin": "http://evil.example.com"}).status_code == 403)
check("unbekannter Pfad 404", client.get("/api/gibtsnicht").status_code == 404)
check("falsche Methode 405", client.delete("/api/settings").status_code == 405)
check("kaputtes JSON 400", client.put("/api/settings", content=b"{kaputt").status_code == 400)
check("Einstellung aendern", client.put("/api/settings", json={"settings": {"stratum_port": 4000}}).status_code == 200)
check("ueberlanger Body 413", client.put("/api/settings", content=b"x" * 1_200_000, headers={"content-length": "1200000"}).status_code == 413)
check("keine Swagger-Seite", client.get("/docs").status_code in (404, 405))

with client.websocket_connect("/ws") as ws:
    hub.publish("overview", {"hello": "world"})
    msg = ws.receive_json()
    check("WebSocket liefert Nachrichten", msg == {"topic": "overview", "data": {"hello": "world"}}, msg)
try:
    with client.websocket_connect("/ws", headers={"origin": "http://evil.example.com"}) as ws:
        ws.receive_json()
    check("WebSocket mit fremder Herkunft abgewiesen", False)
except Exception:
    check("WebSocket mit fremder Herkunft abgewiesen", True)

env.close()
print("\n%d Fehler" % len(failures) if failures else "\nAlles in Ordnung")
sys.exit(1 if failures else 0)
