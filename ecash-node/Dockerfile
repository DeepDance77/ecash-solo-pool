# eCash-Node = Bitcoin ABC (MIT), aus dem offiziellen Quelltext gebaut, OHNE jemalloc.
# Grund: Das offizielle arm64-Binary enthaelt jemalloc fuer 4-KB-Speicherseiten und bricht auf dem Raspberry Pi 5
# (16-KB-Seiten) mit "Unsupported system page size" ab. Ohne jemalloc nutzt die Node die System-Speicherverwaltung.
# Quell-URL und SHA256 sind PFLICHT-Build-Argumente (siehe ecash-node/versions.env). Falsche Pruefsumme = Abbruch.
# UNGETESTET: der Build dauert lange (mehrere Stunden auf einem Pi, ca. 30-90 Minuten auf einem GitHub-Runner).
FROM debian:trixie-slim AS build

ARG ECASH_SRC_URL
ARG ECASH_SRC_SHA256

RUN set -eux; \
    apt-get update; \
    apt-get install -y --no-install-recommends ca-certificates curl bsdextrautils build-essential cmake ninja-build \
        libssl-dev libevent-dev libboost-dev lld python3 pkgconf; \
    test -n "${ECASH_SRC_URL}" && test -n "${ECASH_SRC_SHA256}"; \
    curl -fsSL "${ECASH_SRC_URL}" -o /tmp/src.tgz; \
    echo "${ECASH_SRC_SHA256}  /tmp/src.tgz" | sha256sum -c -; \
    mkdir /src; tar -xzf /tmp/src.tgz -C /src --strip-components=1

WORKDIR /src
RUN set -eux; \
    cmake -GNinja -B build -DCMAKE_BUILD_TYPE=Release \
        -DBUILD_WALLET=OFF -DBUILD_QT=OFF -DBUILD_ZMQ=OFF -DUSE_JEMALLOC=OFF -DBUILD_CHRONIK=OFF -DENABLE_UPNP=OFF; \
    (cd build && (ninja bitcoind bitcoin-cli || ninja)); \
    for b in bitcoind bitcoin-cli; do \
      p="$(find build -type f -name "$b" -perm -u+x | head -n 1)"; test -n "$p"; \
      strip "$p"; install -m 0755 "$p" "/usr/local/bin/$b"; \
    done; \
    if ldd /usr/local/bin/bitcoind | grep -qi jemalloc; then echo "FEHLER: bitcoind nutzt noch jemalloc" >&2; exit 1; fi

FROM debian:trixie-slim
RUN set -eux; \
    apt-get update; \
    apt-get install -y --no-install-recommends ca-certificates tini openssl 'libevent-2.1-*' 'libevent-pthreads-2.1-*' 'libssl3*'; \
    rm -rf /var/lib/apt/lists/*
COPY --from=build /usr/local/bin/bitcoind /usr/local/bin/bitcoin-cli /usr/local/bin/
RUN ldd /usr/local/bin/bitcoind | grep -i "not found" && exit 1 || true

# Gleiche UID/GID in allen Containern, damit /secrets (0600) gemeinsam lesbar ist.
RUN groupadd -g 1500 xec && useradd -u 1500 -g 1500 -m xec \
    && mkdir -p /data /secrets && chown 1500:1500 /data /secrets

COPY --chmod=0755 entrypoint.sh /usr/local/bin/entrypoint.sh
COPY --chmod=0755 healthcheck.sh /usr/local/bin/healthcheck.sh

USER xec
VOLUME ["/data", "/secrets"]
# P2P 8333 (Mainnet). RPC 8332 wird NIE veroeffentlicht.
EXPOSE 8333
HEALTHCHECK --interval=60s --timeout=20s --start-period=600s --retries=5 CMD ["/usr/local/bin/healthcheck.sh"]
ENTRYPOINT ["/usr/bin/tini", "--", "/usr/local/bin/entrypoint.sh"]
