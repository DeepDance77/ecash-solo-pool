"""Stratum-V1-Protokollhilfen (Phase 5).

Hinweis zur Quellenlage: Stratum V1 ist KEIN Teil von eCash Core und konnte hier nicht
gegen eine Referenzimplementierung geprueft werden. Formate (Prevhash-Wortvertauschung,
Fehlercodes 20-25, BIP310 Version-Rolling) folgen dem allgemein dokumentierten Protokoll.
Verbindliche Pruefung: echte Miner (siehe docs/LIVE-CHECKS.md).
"""
from __future__ import annotations

import json
import math
import re

ERR_OTHER = 20
ERR_JOB_NOT_FOUND = 21   # auch fuer veraltete Jobs ueblich
ERR_DUPLICATE = 22
ERR_LOW_DIFFICULTY = 23
ERR_UNAUTHORIZED = 24
ERR_NOT_SUBSCRIBED = 25

# BIP320: Bits 13..28 duerfen gerollt werden
BIP320_VERSION_MASK = 0x1FFFE000

_USER_RE = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")   # ":" wegen CashAddr ("ecash:q...")
_WORKER_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


class ProtocolError(Exception):
    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code = code
        self.message = message

    def as_error(self) -> list:
        return [self.code, self.message, None]


def parse_message(line: bytes) -> dict:
    """Eine JSON-Zeile -> Objekt. Alles Unerwartete ist ein ProtocolError."""
    try:
        text = line.decode("utf-8", errors="strict")
    except UnicodeDecodeError:
        raise ProtocolError(ERR_OTHER, "invalid UTF-8") from None
    text = text.strip()
    if not text:
        raise ProtocolError(ERR_OTHER, "empty message")
    try:
        msg = json.loads(text)
    except ValueError:
        raise ProtocolError(ERR_OTHER, "invalid JSON") from None
    if not isinstance(msg, dict):
        raise ProtocolError(ERR_OTHER, "message must be a JSON object")
    return msg


def message_id(msg: dict):
    mid = msg.get("id")
    if mid is None or isinstance(mid, (int, str)) and not isinstance(mid, bool):
        return mid
    raise ProtocolError(ERR_OTHER, "invalid id")


def message_params(msg: dict) -> list:
    params = msg.get("params", [])
    if params is None:
        return []
    if not isinstance(params, list):
        raise ProtocolError(ERR_OTHER, "params must be a list")
    return params


def parse_hex(value: object, nbytes: int, name: str) -> bytes:
    if not isinstance(value, str) or len(value) != nbytes * 2 or not re.fullmatch(r"[0-9a-fA-F]+", value):
        raise ProtocolError(ERR_OTHER, f"{name} must be {nbytes * 2} hex chars")
    return bytes.fromhex(value)


def prevhash_to_stratum(display_hex: str) -> str:
    """Anzeige-Hash (Big-Endian, wie im RPC) -> Stratum-Format.

    Header-Bytes = Anzeige-Bytes umgedreht; Stratum dreht dann jedes 4-Byte-Wort nochmals.
    Ergebnis: Die 8 Woerter der Anzeige in umgekehrter Reihenfolge.
    """
    raw = bytes.fromhex(display_hex)
    if len(raw) != 32:
        raise ValueError("hash must be 32 bytes")
    return b"".join(raw[i:i + 4] for i in range(28, -1, -4)).hex()


def stratum_prevhash_to_header_bytes(stratum_hex: str) -> bytes:
    """Stratum-Prevhash -> die 32 Bytes, die so im Block-Header stehen (Rueckrichtung zum Test)."""
    raw = bytes.fromhex(stratum_hex)
    if len(raw) != 32:
        raise ValueError("hash must be 32 bytes")
    return b"".join(raw[i:i + 4][::-1] for i in range(0, 32, 4))


def parse_user(username: object) -> tuple[str | None, str]:
    """'ADRESSE.worker' -> (adresse, worker). Ohne Punkt: (None, username)."""
    if not isinstance(username, str) or not _USER_RE.fullmatch(username):
        raise ProtocolError(ERR_UNAUTHORIZED, "invalid worker name")
    if "." in username:
        addr, _, worker = username.partition(".")
        worker = worker or "default"
        if not addr or not _WORKER_RE.fullmatch(worker):
            raise ProtocolError(ERR_UNAUTHORIZED, "invalid worker name")
        return addr, worker
    return None, username


def negotiate_version_rolling(pool_mask: int, params: list) -> dict:
    """BIP310: Antwort auf mining.configure fuer die Erweiterung version-rolling."""
    ext = params[1] if len(params) > 1 and isinstance(params[1], dict) else {}
    try:
        client_mask = int(str(ext.get("version-rolling.mask", "ffffffff")), 16)
        min_bits = int(ext.get("version-rolling.min-bit-count", 0))
    except (ValueError, TypeError):
        return {"version-rolling": False}
    mask = pool_mask & client_mask & 0xFFFFFFFF
    if bin(mask).count("1") < min_bits or mask == 0:
        return {"version-rolling": False}
    return {"version-rolling": True, "version-rolling.mask": f"{mask:08x}"}


def format_difficulty(diff: float) -> int | float:
    if not isinstance(diff, (int, float)) or isinstance(diff, bool) or not math.isfinite(diff) or diff <= 0:
        raise ValueError("difficulty must be a positive finite number")
    return int(diff) if float(diff).is_integer() else float(diff)
