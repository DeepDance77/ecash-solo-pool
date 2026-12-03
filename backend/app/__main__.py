"""Produktiver Einstiegspunkt: `python -m app` (Phase 11).

*** NICHT AUSGEFUEHRT ***  uvicorn/FastAPI sind in der Entwicklungsumgebung nicht installierbar. Die gesamte
Logik (PoolRuntime, API-Dienst) ist getestet; dieser Einstieg setzt nur Umgebungsvariablen um und startet uvicorn.

Umgebungsvariablen (mit Standardwerten):
  DATA_DIR=/data              Datenbank, Journal, Sicherungen
  SECRETS_DIR=/secrets        RPC-Zugangsdaten der Node (node-rpc.env), Einrichtungscode
  NODE_HOST=node              Hostname des Node-Containers (RPC-Port steht in node-rpc.env)
  DASHBOARD_PORT=8781         Port des Dashboards
  FRONTEND_DIR=/app/frontend  gebautes Frontend (optional)
  TRUST_PROXY=0               1 = X-Forwarded-For beachten (nur hinter einem vertrauenswuerdigen Proxy)
  FRAME_ANCESTORS=            zusaetzliche erlaubte Einbettungs-Urspruenge (z. B. fuer Umbrel)
  LOG_LEVEL=INFO
"""
from __future__ import annotations

import asyncio
import logging
import os
import sys
import time

from xeccommon.rpc import RpcClient

from .main import create_app
from .runtime import PoolRuntime

log = logging.getLogger("xecpool")


def wait_for_credentials(path: str, timeout: float = 300.0) -> None:
    """Der Node-Container legt die Zugangsdaten beim ersten Start an; der Pool kann frueher starten."""
    deadline = time.time() + timeout
    announced = False
    while not os.path.exists(path):
        if time.time() > deadline:
            raise SystemExit(f"RPC credentials {path} did not appear within {int(timeout)} s - is the node container running?")
        if not announced:
            log.warning("waiting for the node's RPC credentials at %s ...", path)
            announced = True
        time.sleep(2)


async def run() -> None:
    import uvicorn                                      # noqa: PLC0415

    data_dir = os.environ.get("DATA_DIR", "/data")
    secrets_dir = os.environ.get("SECRETS_DIR", "/secrets")
    node_host = os.environ.get("NODE_HOST", "node")
    port = int(os.environ.get("DASHBOARD_PORT", "8781"))
    creds = os.path.join(secrets_dir, "node-rpc.env")
    wait_for_credentials(creds)
    rpc = RpcClient.from_env_file(creds, node_host, timeout=15.0)

    runtime = PoolRuntime(data_dir, rpc, secrets_dir=secrets_dir, listen_host="0.0.0.0")
    await runtime.start()
    app = create_app(runtime.service, runtime.hub, static_dir=os.environ.get("FRONTEND_DIR", "/app/frontend"))
    server = uvicorn.Server(uvicorn.Config(app, host="0.0.0.0", port=port, log_level="warning", access_log=False))
    try:
        await server.serve()                            # uvicorn faengt SIGINT/SIGTERM selbst ab und kehrt dann zurueck
    finally:
        await runtime.stop()                            # schreibt Rest, laesst laufende Block-Einreichungen fertig


def main() -> None:
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"), format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        pass
    sys.exit(0)


if __name__ == "__main__":
    main()
