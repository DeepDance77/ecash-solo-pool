"""Test-only: unabhaengiger Block-Decoder (Header 80 Byte | Anzahl | Transaktionen), ohne SegWit, ohne Blocksignatur."""
import struct

from tx_decoder import DecodeError, Reader, read_tx, serialize_tx


def decode_block(raw: bytes) -> dict:
    r = Reader(raw)
    header = r.take(80)
    version, prev, merkle, ntime, bits, nonce = struct.unpack("<i32s32sIII", header)
    txs = [read_tx(r) for _ in range(r.compact())]
    if r.i != len(raw):
        raise DecodeError("trailing bytes after block")
    return {"header": header, "version": version, "prev": prev, "merkle": merkle, "ntime": ntime, "bits": bits,
            "nonce": nonce, "vtx": txs}


def txids(block: dict) -> list:
    import hashlib
    d = lambda b: hashlib.sha256(hashlib.sha256(b).digest()).digest()
    return [d(serialize_tx(t)) for t in block["vtx"]]
