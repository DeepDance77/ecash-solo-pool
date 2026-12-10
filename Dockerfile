# Pool-Image: Stratum-Server + Backend + Dashboard in EINEM Prozess (siehe docs/11-backend.md).
# Mehrstufig und fuer linux/amd64 und linux/arm64 baubar (reines Python, Frontend wird mit Node gebaut und nur als Dateien kopiert).
#   docker buildx build --platform linux/amd64,linux/arm64 -t ecash-solo-pool:dev .
# Der eCash-Node hat ein eigenes Image: ecash-node/Dockerfile.
# NICHT AUSGEFUEHRT in der Entwicklungsumgebung (kein Docker-Daemon, kein Netzwerk): siehe docs/15-docker.md.

# ---------- Stufe 1: Frontend bauen ----------
FROM node:22-bookworm-slim AS frontend
WORKDIR /src
COPY frontend/package.json ./
RUN npm install --no-audit --no-fund --loglevel=error
COPY frontend/ ./
RUN node build.mjs && test -f dist/index.html

# ---------- Stufe 2: Laufzeit ----------
FROM python:3.13-slim-bookworm AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
RUN apt-get update \
    && apt-get install -y --no-install-recommends tini \
    && rm -rf /var/lib/apt/lists/*

COPY common /build/common
COPY stratum /build/stratum
COPY backend /build/backend
RUN pip install /build/common /build/stratum /build/backend && rm -rf /build

# Gleiche UID/GID wie im Node-Container, damit das gemeinsame Volume /secrets (Modus 0600) lesbar ist.
RUN groupadd -g 1500 xec && useradd -u 1500 -g 1500 -m xec \
    && mkdir -p /data /secrets /app/frontend && chown -R 1500:1500 /data /secrets
COPY --from=frontend /src/dist /app/frontend

ENV DATA_DIR=/data SECRETS_DIR=/secrets NODE_HOST=node DASHBOARD_PORT=8781 FRONTEND_DIR=/app/frontend LOG_LEVEL=INFO
USER xec
VOLUME ["/data", "/secrets"]
# 9877 = Stratum (Miner), 8781 = Dashboard
EXPOSE 9877 8781
# Lebenszeichen der API (ohne Anmeldung): antwortet nur, wenn Prozess, Datenbank und HTTP-Schicht arbeiten.
HEALTHCHECK --interval=30s --timeout=10s --start-period=120s --retries=3 \
  CMD ["python", "-c", "import os,sys,urllib.request as u; sys.exit(0 if u.urlopen('http://127.0.0.1:%s/api/health/live' % os.environ.get('DASHBOARD_PORT','8781'), timeout=5).status == 200 else 1)"]
ENTRYPOINT ["/usr/bin/tini", "--", "python", "-m", "app"]
