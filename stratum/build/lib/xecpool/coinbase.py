"""Coinbase-Konstruktion fuer eCash (Bitcoin ABC).

Aufbau (NOCH NICHT gegen eine echte eCash-Node bestaetigt, siehe docs/LIVE-CHECKS.md; die Probe
`scripts/mainnet_proposal_check.py` zeigt, ob die Node den Block akzeptiert):
- Transaktionsversion 2, kein Witness (eCash hat kein SegWit), nLockTime 0.
- Eingang: prevout null (32 Nullbytes, Index 0xffffffff), Sequence 0xffffffff.
- scriptSig beginnt mit der Hoehe (BIP34) und ist 2..100 Byte lang (Fehler bad-cb-length).
- Ausgaben: vout[0] = Anteil des Miners, danach die PFLICHTAUSGABEN der Blockvorlage (Miner Fund und Staking-
  Belohnung, siehe template.py). Der Anteil des Miners ist `coinbasevalue` minus die Mindestbetraege der Pflichtausgaben.
  `coinbasevalue` enthaelt bei eCash (wie bei Bitcoin) Subvention PLUS Transaktionsgebuehren.
- Die Transaktion muss mindestens 100 Byte lang sein (bad-txns-undersize); mit Extranonce ist sie weit darueber.
Die txid (Merkle-Blatt) ist der doppelte SHA-256 der Serialisierung.
"""
from __future__ import annotations

from dataclasses import dataclass

from .merkle import dsha256

TX_VERSION = 2
SEQUENCE_FINAL = 0xFFFFFFFF
MAX_SCRIPTSIG = 100
MIN_SCRIPTSIG = 2
MIN_TX_BYTES = 100
MAX_PUSH = 75                  # einfacher Push-Opcode
DEFAULT_TAG = b"/xec-solo/"


class CoinbaseError(Exception):
    pass


@dataclass(frozen=True)
class RequiredOutput:
    """Eine Ausgabe, die die Blockvorlage der Node in der Coinbase verlangt."""
    kind: str          # minerfund | stakingrewards
    script: bytes
    min_value: int     # Satoshi


def varint(n: int) -> bytes:
    if n < 0xFD:
        return bytes([n])
    if n <= 0xFFFF:
        return b"\xfd" + n.to_bytes(2, "little")
    if n <= 0xFFFFFFFF:
        return b"\xfe" + n.to_bytes(4, "little")
    return b"\xff" + n.to_bytes(8, "little")


def scriptnum_serialize(n: int) -> bytes:
    """CScriptNum::serialize (little-endian, Vorzeichenbit im hoechsten Byte)."""
    if n == 0:
        return b""
    neg = n < 0
    absv = -n if neg else n
    out = bytearray()
    while absv:
        out.append(absv & 0xFF)
        absv >>= 8
    if out[-1] & 0x80:
        out.append(0x80 if neg else 0x00)
    elif neg:
        out[-1] |= 0x80
    return bytes(out)


def script_push_int(n: int) -> bytes:
    """CScript::push_int64: OP_1NEGATE, OP_1..OP_16, OP_0, sonst Daten-Push."""
    if n == -1 or 1 <= n <= 16:
        return bytes([n + 0x50])
    if n == 0:
        return b"\x00"
    data = scriptnum_serialize(n)
    return bytes([len(data)]) + data


@dataclass(frozen=True)
class CoinbaseParts:
    coinb1: bytes
    coinb2: bytes
    extranonce1_size: int
    extranonce2_size: int
    height: int
    value: int                              # coinbasevalue der Vorlage
    miner_value: int                        # Anteil des Miners (vout[0])
    outputs: tuple[tuple[int, bytes], ...]  # alle Ausgaben (Wert, Script) in Reihenfolge

    @property
    def extranonce_size(self) -> int:
        return self.extranonce1_size + self.extranonce2_size


def _validate_tag(tag: bytes) -> bytes:
    if not isinstance(tag, (bytes, bytearray)) or any(b < 0x20 or b > 0x7E for b in tag) or len(tag) > 40:
        raise CoinbaseError("tag must be printable ASCII, max 40 bytes")
    return bytes(tag)


def build_coinbase_parts(*, height: int, coinbase_value: int, payout_script: bytes,
                         required_outputs: tuple[RequiredOutput, ...] = (), extranonce1_size: int = 4,
                         extranonce2_size: int = 4, tag: bytes = DEFAULT_TAG) -> CoinbaseParts:
    if not isinstance(height, int) or height < 1:
        raise CoinbaseError("height must be >= 1")
    if not isinstance(coinbase_value, int) or isinstance(coinbase_value, bool) or not 0 < coinbase_value < 2**63:
        raise CoinbaseError("coinbase value out of range")
    if not payout_script or len(payout_script) > 100:
        raise CoinbaseError("invalid payout script")
    if not 1 <= extranonce1_size <= 8 or not 2 <= extranonce2_size <= 8:
        raise CoinbaseError("invalid extranonce sizes")
    tag = _validate_tag(tag)

    reserved = 0
    for ro in required_outputs:
        if not isinstance(ro.min_value, int) or isinstance(ro.min_value, bool) or ro.min_value < 0 or not ro.script:
            raise CoinbaseError(f"invalid required output ({ro.kind})")
        reserved += ro.min_value
    miner_value = coinbase_value - reserved
    if miner_value <= 0:
        raise CoinbaseError(f"required outputs ({reserved}) leave nothing for the miner (coinbasevalue {coinbase_value})")

    pushed = len(tag) + extranonce1_size + extranonce2_size
    if pushed > MAX_PUSH:
        raise CoinbaseError("tag plus extranonce too long for a single push")
    height_push = script_push_int(height)
    script_sig_len = len(height_push) + 1 + pushed
    if not MIN_SCRIPTSIG <= script_sig_len <= MAX_SCRIPTSIG:
        raise CoinbaseError(f"scriptSig length {script_sig_len} outside {MIN_SCRIPTSIG}..{MAX_SCRIPTSIG}")

    coinb1 = (TX_VERSION.to_bytes(4, "little") + b"\x01" + b"\x00" * 32 + b"\xff\xff\xff\xff"
              + varint(script_sig_len) + height_push + bytes([pushed]) + tag)
    outputs: list[tuple[int, bytes]] = [(miner_value, payout_script)]
    outputs += [(ro.min_value, ro.script) for ro in required_outputs]
    coinb2 = SEQUENCE_FINAL.to_bytes(4, "little") + varint(len(outputs))
    for value, script in outputs:
        coinb2 += value.to_bytes(8, "little") + varint(len(script)) + script
    coinb2 += b"\x00\x00\x00\x00"

    parts = CoinbaseParts(coinb1, coinb2, extranonce1_size, extranonce2_size, height, coinbase_value,
                          miner_value, tuple(outputs))
    total = len(coinb1) + parts.extranonce_size + len(coinb2)
    if total < MIN_TX_BYTES:
        raise CoinbaseError(f"coinbase {total} bytes is below the {MIN_TX_BYTES} byte minimum (bad-txns-undersize)")
    return parts


def assemble_coinbase(parts: CoinbaseParts, extranonce1: bytes, extranonce2: bytes) -> bytes:
    """Komplette Coinbase-Transaktion (so steht sie im Block, ohne Witness)."""
    if len(extranonce1) != parts.extranonce1_size or len(extranonce2) != parts.extranonce2_size:
        raise CoinbaseError("extranonce size mismatch")
    return parts.coinb1 + extranonce1 + extranonce2 + parts.coinb2


def coinbase_txid(tx: bytes) -> bytes:
    """txid in interner Byte-Reihenfolge."""
    return dsha256(tx)
