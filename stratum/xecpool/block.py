"""Kompletten Block aus einem Blockkandidaten bauen.

Serialisierung (Bitcoin-Familie, kein SegWit, keine Blocksignatur):
  Header (80 Byte) | Anzahl Transaktionen (Varint) | Coinbase | Transaktionen der Vorlage
Die Transaktionen der Vorlage (`data`) sind bereits vollstaendig serialisiert und werden unveraendert
uebernommen, in der Reihenfolge der Vorlage (== Reihenfolge im Merkle-Baum; eCash verlangt die kanonische
Reihenfolge, die die Node selbst liefert).

Vor der Ausgabe wird der Block mit einem ZWEITEN, unabhaengigen Weg gegengeprueft
(naiver Merkle-Baum statt Zweig, Hash erneut gegen das Netzwerk-Target).
"""
from __future__ import annotations

from .coinbase import varint
from .header import hash_to_int, header_hash
from .merkle import dsha256, display_to_internal, merkle_root
from .shares import BlockCandidate


class BlockBuildError(Exception):
    pass


def build_block(cand: BlockCandidate) -> bytes:
    job, tpl = cand.job, cand.job.template
    coinbase = assemble_coinbase_from_job(cand)

    # --- Gegenpruefung auf unabhaengigem Weg ---
    ids = [dsha256(coinbase)] + [display_to_internal(t.txid) for t in tpl.transactions]
    if merkle_root(ids) != cand.header[36:68]:
        raise BlockBuildError("merkle root in header does not match coinbase and template transactions")
    if cand.header[4:36] != display_to_internal(tpl.prev_hash):
        raise BlockBuildError("previous block hash in header does not match the template")
    if header_hash(cand.header) != cand.hash_digest:
        raise BlockBuildError("hash digest does not match header")
    if hash_to_int(cand.hash_digest) > tpl.target:
        raise BlockBuildError("hash does not reach the network target")

    try:
        txs = b"".join(bytes.fromhex(t.data) for t in tpl.transactions)
    except ValueError:
        raise BlockBuildError("invalid transaction data in template") from None
    return cand.header + varint(1 + len(tpl.transactions)) + coinbase + txs


def assemble_coinbase_from_job(cand: BlockCandidate) -> bytes:
    job = cand.job
    expected = len(cand.extranonce1) + len(cand.extranonce2)
    if expected < 3:
        raise BlockBuildError("extranonce too short")
    return job.coinb1 + cand.extranonce1 + cand.extranonce2 + job.coinb2
