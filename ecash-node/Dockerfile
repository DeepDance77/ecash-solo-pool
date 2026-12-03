# eCash-Node = Bitcoin ABC (offizielles Release-Binary, MIT).
# URL und SHA256 sind PFLICHT-Build-Argumente und haben absichtlich keine Standardwerte. Werte siehe ecash-node/versions.env. Der Build bricht bei falscher Pruefsumme ab.
FROM debian:bookworm-slim

ARG TARGETARCH
ARG ECASH_URL_AMD64
ARG ECASH_URL_ARM64
ARG ECASH_SHA256_AMD64
ARG ECASH_SHA256_ARM64

RUN set -eux; \
    apt-get update; \
    apt-get install -y --no-install-recommends ca-certificates curl tini openssl; \
    case "${TARGETARCH}" in \
      amd64) url="${ECASH_URL_AMD64}"; sum="${ECASH_SHA256_AMD64}" ;; \
      arm64) url="${ECASH_URL_ARM64}"; sum="${ECASH_SHA256_ARM64}" ;; \
      *) echo "Unsupported TARGETARCH=${TARGETARCH}" >&2; exit 1 ;; \
    esac; \
    test -n "${url}" && test -n "${sum}"; \
    curl -fsSL "${url}" -o /tmp/ecash.tgz; \
    echo "${sum}  /tmp/ecash.tgz" | sha256sum -c -; \
    mkdir -p /opt/ecash; \
    tar -xzf /tmp/ecash.tgz -C /opt/ecash; \
    rm -f /tmp/ecash.tgz; \
    for b in bitcoind bitcoin-cli; do \
      p="$(find /opt/ecash -type f -name "$b" | head -n 1)"; \
      test -n "$p"; \
      ln -sf "$p" "/usr/local/bin/$b"; \
    done; \
    apt-get purge -y curl; apt-get autoremove -y; \
    rm -rf /var/lib/apt/lists/*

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
