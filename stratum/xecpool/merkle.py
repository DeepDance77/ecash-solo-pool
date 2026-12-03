"""Merkle-Berechnung (Phase 6/7). eCash nutzt ComputeMerkleRoot wie Bitcoin (consensus/merkle.cpp): Blaetter = txid, bei ungerader Anzahl wird das letzte Element verdoppelt.

Alle Hashes hier in INTERNER Byte-Reihenfolge (so wie im Header). RPC-Anzeigehashes sind
umgedreht und muessen mit display_to_internal() konvertiert werden.
"""
from __future__ import annotations

import hashlib


def dsha256(data: bytes) -> bytes:
    return hashlib.sha256(hashlib.sha256(data).digest()).digest()


def display_to_internal(hex_hash: str) -> bytes:
    raw = bytes.fromhex(hex_hash)
    if len(raw) != 32:
        raise ValueError("hash must be 32 bytes")
    return raw[::-1]


def internal_to_display(raw: bytes) -> str:
    if len(raw) != 32:
        raise ValueError("hash must be 32 bytes")
    return raw[::-1].hex()


def merkle_root(hashes: list[bytes]) -> bytes:
    """Vollstaendiger Baum (Referenz). hashes[0] ist die Coinbase."""
    if not hashes:
        raise ValueError("no hashes")
    level = list(hashes)
    while len(level) > 1:
        if len(level) & 1:
            level.append(level[-1])
        level = [dsha256(level[i] + level[i + 1]) for i in range(0, len(level), 2)]
    return level[0]


def merkle_branch(tx_hashes: list[bytes]) -> list[bytes]:
    """Stratum-Zweig fuer die Coinbase (Index 0). tx_hashes = alle Hashes OHNE Coinbase."""
    steps: list[bytes] = []
    level: list[bytes | None] = [None, *tx_hashes]
    while len(level) > 1:
        steps.append(level[1])  # type: ignore[arg-type]
        if len(level) & 1:
            level.append(level[-1])
        level = [None, *(dsha256(level[i] + level[i + 1]) for i in range(2, len(level), 2))]  # type: ignore[operator]
    return steps


def root_from_branch(coinbase_hash: bytes, branch: list[bytes] | tuple[bytes, ...]) -> bytes:
    h = coinbase_hash
    for step in branch:
        h = dsha256(h + step)
    return h
