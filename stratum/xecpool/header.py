"""Block-Header und SHA256d (Phase 7).

Layout (Bitcoin-Familie, gilt unveraendert fuer eCash): 80 Byte, alles little-endian:
  nVersion(int32) | hashPrevBlock(32) | hashMerkleRoot(32) | nTime(u32) | nBits(u32) | nNonce(u32)
nFlags gehoert NICHT zum Header und nicht zum Hash.

Byte-Reihenfolge (verifiziert gegen die Genesis-Bloecke aus chainparams.cpp, siehe Tests):
- Hashes im Header stehen in INTERNER Reihenfolge (RPC-Anzeigehash = umgedreht).
- Der Block-Hash ist SHA256d des Headers. Fuer den Zielvergleich zaehlt er als 256-Bit-Zahl
  little-endian (Core: UintToArith256), die Anzeige ist die umgedrehte Hex-Darstellung.
Stratum: version/nbits/ntime/nonce kommen als Hex einer Zahl (big-endian) und werden hier
little-endian in den Header geschrieben.
"""
from __future__ import annotations

import struct

from .merkle import dsha256

HEADER_SIZE = 80
_MAX_INT32 = 2**31 - 1


def pack_header(version: int, prev_internal: bytes, merkle_internal: bytes, ntime: int, nbits: int,
                nonce: int) -> bytes:
    if not 0 <= version <= _MAX_INT32:
        raise ValueError("version out of range")
    if len(prev_internal) != 32 or len(merkle_internal) != 32:
        raise ValueError("hashes must be 32 bytes")
    for name, v in (("ntime", ntime), ("nbits", nbits), ("nonce", nonce)):
        if not 0 <= v <= 0xFFFFFFFF:
            raise ValueError(f"{name} out of range")
    return struct.pack("<I32s32sIII", version, prev_internal, merkle_internal, ntime, nbits, nonce)


def header_hash(header: bytes) -> bytes:
    if len(header) != HEADER_SIZE:
        raise ValueError("header must be 80 bytes")
    return dsha256(header)


def hash_to_int(digest: bytes) -> int:
    """Wert, der mit dem Target verglichen wird (Core: UintToArith256)."""
    return int.from_bytes(digest, "little")


def hash_display(digest: bytes) -> str:
    """Darstellung wie im RPC und Explorer (mit fuehrenden Nullen)."""
    return digest[::-1].hex()


def apply_version_bits(job_version: int, version_bits: int | None, mask: int) -> int:
    """BIP310: Bits innerhalb der Maske kommen vom Miner, alle anderen vom Job."""
    if version_bits is None:
        return job_version
    return (job_version & ~mask & 0xFFFFFFFF) | (version_bits & mask)
