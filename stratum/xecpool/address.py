"""eCash-Adressen -> Auszahlscript.

Unterstuetzt werden ausschliesslich Adressen, deren Script der Pool selbst sicher ableiten kann:
- CashAddr (Standard bei eCash): `ecash:q...` (P2PKH) und `ecash:p...` (P2SH), Hash 160 Bit.
  Praefixe: main "ecash", test "ectest", regtest "ecregtest" (Bitcoin ABC chainparams, noch nicht an der Node gemessen).
- Legacy-Base58 (Version 0 = P2PKH, 5 = P2SH), die gleichen Hashes in altem Format.
Die CashAddr-Pruefsumme wird gegen den Beispielvektor der CashAddr-Spezifikation getestet (tests/test_address.py).
Zusaetzlich gleicht der Pool die Adresse beim Speichern mit der Node ab (`validateaddress`).
Es werden NIE private Schluessel verarbeitet. Token-Adressen (`etoken:`) sind KEINE Auszahladressen und werden abgelehnt.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass

from xeccommon.rpc import RpcClient, RpcError

NETWORKS = {
    "main": {"prefix": "ecash", "p2pkh": 0, "p2sh": 5},
    "test": {"prefix": "ectest", "p2pkh": 111, "p2sh": 196},
    "regtest": {"prefix": "ecregtest", "p2pkh": 111, "p2sh": 196},
}

_B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
_B58_INDEX = {c: i for i, c in enumerate(_B58)}
_CHARSET = "qpzry9x8gf2tvdw0s3jn54khce6mua7l"
_CASHADDR_TYPES = {0: "p2pkh", 1: "p2sh"}
_CASHADDR_GEN = (0x98F2BC8E61, 0x79B76D99E2, 0xF33E5FB3C4, 0xAE2EABE2A8, 0x1E4F43E470)


class AddressError(Exception):
    pass


@dataclass(frozen=True)
class PayoutTarget:
    address: str
    network: str
    kind: str          # p2pkh | p2sh
    script: bytes      # scriptPubKey

    @property
    def script_hex(self) -> str:
        return self.script.hex()


def script_for(kind: str, hash160: bytes) -> bytes:
    if len(hash160) != 20:
        raise AddressError("hash must be 20 bytes")
    if kind == "p2pkh":
        return b"\x76\xa9\x14" + hash160 + b"\x88\xac"
    if kind == "p2sh":
        return b"\xa9\x14" + hash160 + b"\x87"
    raise AddressError(f"unsupported address kind {kind!r}")


# -- Base58Check (Legacy) -----------------------------------------------------
def base58check_decode(text: str) -> tuple[int, bytes]:
    """-> (Versionsbyte, Nutzdaten). Prueft die Pruefsumme (doppeltes SHA256)."""
    num = 0
    for ch in text:
        if ch not in _B58_INDEX:
            raise AddressError("invalid character in Base58 address")
        num = num * 58 + _B58_INDEX[ch]
    body = num.to_bytes((num.bit_length() + 7) // 8, "big")
    pad = len(text) - len(text.lstrip("1"))
    raw = b"\x00" * pad + body
    if len(raw) < 5:
        raise AddressError("address too short")
    payload, checksum = raw[:-4], raw[-4:]
    if hashlib.sha256(hashlib.sha256(payload).digest()).digest()[:4] != checksum:
        raise AddressError("bad Base58 checksum")
    return payload[0], payload[1:]


# -- CashAddr -------------------------------------------------------------------
def _polymod(values: list[int]) -> int:
    c = 1
    for d in values:
        c0 = c >> 35
        c = ((c & 0x07FFFFFFFF) << 5) ^ d
        for i in range(5):
            if (c0 >> i) & 1:
                c ^= _CASHADDR_GEN[i]
    return c ^ 1


def _prefix_expand(prefix: str) -> list[int]:
    return [ord(ch) & 31 for ch in prefix] + [0]


def _convert_bits(data: list[int], frm: int, to: int, pad: bool) -> list[int] | None:
    acc = bits = 0
    out: list[int] = []
    maxv = (1 << to) - 1
    for v in data:
        if v < 0 or v >> frm:
            return None
        acc = (acc << frm) | v
        bits += frm
        while bits >= to:
            bits -= to
            out.append((acc >> bits) & maxv)
        acc &= (1 << bits) - 1
    if pad:
        if bits:
            out.append((acc << (to - bits)) & maxv)
    elif bits >= frm or acc:
        return None
    return out


def cashaddr_encode(prefix: str, kind: str, hash160: bytes) -> str:
    """Erzeugt eine CashAddr (fuer Tests und die Anzeige). Nur 160-Bit-Hashes."""
    type_bits = {"p2pkh": 0, "p2sh": 1}[kind]
    if len(hash160) != 20:
        raise AddressError("hash must be 20 bytes")
    payload = _convert_bits([type_bits << 3] + list(hash160), 8, 5, True)
    assert payload is not None
    checksum = _polymod(_prefix_expand(prefix) + payload + [0] * 8)
    check5 = [(checksum >> (5 * (7 - i))) & 31 for i in range(8)]
    return prefix + ":" + "".join(_CHARSET[v] for v in payload + check5)


def cashaddr_decode(text: str, default_prefix: str) -> tuple[str, str, bytes]:
    """-> (Praefix, Art, 20-Byte-Hash). Der Praefix darf fehlen (dann gilt default_prefix)."""
    if text.lower() != text and text.upper() != text:
        raise AddressError("mixed-case CashAddr")
    text = text.lower()
    if ":" in text:
        prefix, _, body = text.partition(":")
    else:
        prefix, body = default_prefix, text
    if not prefix or ":" in body:
        raise AddressError("invalid CashAddr prefix")
    if any(c not in _CHARSET for c in body):
        raise AddressError("invalid CashAddr character")
    if len(body) < 9:
        raise AddressError("CashAddr too short")
    values = [_CHARSET.index(c) for c in body]
    if _polymod(_prefix_expand(prefix) + values) != 0:
        raise AddressError("bad CashAddr checksum")
    data = _convert_bits(values[:-8], 5, 8, False)
    if not data:
        raise AddressError("invalid CashAddr payload")
    version, hashbytes = data[0], bytes(data[1:])
    if version & 0x80:
        raise AddressError("reserved CashAddr version bit set")
    if version & 0x07 != 0:
        raise AddressError("only 160-bit CashAddr hashes are supported")
    kind = _CASHADDR_TYPES.get(version >> 3)
    if kind is None:
        raise AddressError(f"unsupported CashAddr type {version >> 3}")
    if len(hashbytes) != 20:
        raise AddressError("CashAddr hash length does not match the size field")
    return prefix, kind, hashbytes


# -- Oeffentliche API -------------------------------------------------------------
def decode_address(address: str, network: str = "main") -> PayoutTarget:
    if network not in NETWORKS:
        raise AddressError(f"unknown network {network!r}")
    if not isinstance(address, str):
        raise AddressError("address must be text")
    addr = address.strip()
    if not addr or any(c.isspace() for c in addr):
        raise AddressError("address is empty or contains whitespace")
    params = NETWORKS[network]

    low = addr.lower()
    if low.startswith("etoken:"):
        raise AddressError("eToken addresses cannot receive mining rewards, use an ecash: address")
    if ":" in low or low[:1] in "qp":
        prefix, kind, h = cashaddr_decode(addr, params["prefix"])
        if prefix != params["prefix"]:
            for net, p in NETWORKS.items():
                if p["prefix"] == prefix:
                    raise AddressError(f"address belongs to network '{net}', not '{network}'")
            raise AddressError(f"unknown CashAddr prefix {prefix!r}")
        return PayoutTarget(cashaddr_encode(prefix, kind, h), network, kind, script_for(kind, h))

    version, payload = base58check_decode(addr)
    if len(payload) != 20:
        raise AddressError("Base58 payload must be 20 bytes")
    if version == params["p2pkh"]:
        return PayoutTarget(addr, network, "p2pkh", script_for("p2pkh", payload))
    if version == params["p2sh"]:
        return PayoutTarget(addr, network, "p2sh", script_for("p2sh", payload))
    for net, p in NETWORKS.items():
        if net != network and version in (p["p2pkh"], p["p2sh"]):
            raise AddressError(f"address belongs to network '{net}', not '{network}'")
    raise AddressError(f"unknown address version byte {version}")


def script_from_cashaddr(text: str) -> bytes:
    """Script einer CashAddr MIT Praefix (z. B. die Miner-Fund-Adresse aus der Blockvorlage)."""
    if ":" not in text:
        raise AddressError("CashAddr without prefix")
    prefix, kind, h = cashaddr_decode(text, "")
    if prefix not in {p["prefix"] for p in NETWORKS.values()}:
        raise AddressError(f"unknown CashAddr prefix {prefix!r}")
    return script_for(kind, h)


def script_to_address(script: bytes, network: str = "main") -> str | None:
    """Rueckrichtung fuer die Anzeige (z. B. Miner-Fund-Adresse). None, wenn kein P2PKH/P2SH."""
    prefix = NETWORKS[network]["prefix"]
    if len(script) == 25 and script[:3] == b"\x76\xa9\x14" and script[23:] == b"\x88\xac":
        return cashaddr_encode(prefix, "p2pkh", script[3:23])
    if len(script) == 23 and script[:2] == b"\xa9\x14" and script[22:] == b"\x87":
        return cashaddr_encode(prefix, "p2sh", script[2:22])
    return None


def verify_with_node(rpc: RpcClient, target: PayoutTarget) -> tuple[bool, str]:
    """Gegenpruefung mit der Node (`validateaddress`). Nur ein exakt gleiches scriptPubKey zaehlt.

    Wichtig, weil die Auszahlung an genau dieses Script geht. Bei jedem Zweifel: nicht bestaetigt.
    """
    try:
        res = rpc.call("validateaddress", [target.address])
    except RpcError as exc:
        return False, f"node error {exc.code}: {exc.message}"
    if not isinstance(res, dict) or res.get("isvalid") is not True:
        return False, "node says the address is invalid"
    spk = res.get("scriptPubKey")
    if not isinstance(spk, str):
        return False, "node response has no scriptPubKey (inconclusive)"
    if spk.lower() != target.script_hex:
        return False, "scriptPubKey from node differs from locally derived script"
    return True, "confirmed by node"
