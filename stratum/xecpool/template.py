"""getblocktemplate lesen, pruefen und typisieren.

Verhalten der eCash-Node (Bitcoin ABC). NOCH NICHT gegen eine echte Node gemessen: die Feldnamen stammen aus der
oeffentlichen Dokumentation (bitcoinabc.org/doc/.../getblocktemplate). `scripts/gbt_dump.py` zeigt die echte Antwort
einer laufenden Node, damit dieser Parser gegen sie geprueft werden kann (docs/LIVE-CHECKS.md).
- Aufruf ohne `rules` (eCash hat kein SegWit). Long-Poll ueber `longpollid`.
- `coinbasevalue` = Subvention PLUS Gebuehren (hoechster erlaubter Wert der Coinbase, alles in Satoshi).
- PFLICHTAUSGABEN der Coinbase (eCash-Konsens):
    * Miner Fund: ein P2SH-Script (Entwicklungsfonds) mit Mindestbetrag.
    * Staking-Belohnung (Avalanche): ein Script, das sich pro Block aendert, mit Mindestbetrag. Nur vorhanden, wenn die Node
      mit -avalanchestakingrewards laeuft und einen Gewinner kennt.
  Die Vorlage liefert sie entweder unter `coinbasetxn` (Standard) oder, mit der Node-Option -simplegbt, auf oberster Ebene
  (`minerfund`/`stakingrewards` mit `script` und `amount`). Beide Formen werden gelesen.
- Auf Mainnet liefert die Node Fehler -9 (keine Peers) bzw. -10 (Initial Block Download).
"""
from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass, field

from xeccommon.rpc import (RPC_CLIENT_IN_INITIAL_DOWNLOAD, RPC_CLIENT_NOT_CONNECTED, RpcClient,
                           RpcError, RpcWarmup)

from .address import AddressError, script_from_cashaddr
from .coinbase import RequiredOutput
from .target import check_pow_bits, compact_to_target, target_hex

MIN_BLOCK_VERSION = 4  # BIP65 (Bitcoin-Familie)


class TemplateError(Exception):
    """Vorlage unbrauchbar. `code` ist ein stabiler, maschinenlesbarer Grund."""

    def __init__(self, code: str, message: str = ""):
        super().__init__(f"{code}: {message}" if message else code)
        self.code = code


class TemplateNotReady(Exception):
    """Node kann (noch) keine Vorlage liefern: Warmup, keine Peers oder IBD."""


@dataclass(frozen=True)
class TemplateTx:
    data: str   # komplette Transaktion als Hex
    txid: str   # Anzeigeformat (Big-Endian-Hex)
    wtxid: str
    fee: int
    weight: int
    sigops: int


@dataclass(frozen=True)
class BlockTemplate:
    version: int
    prev_hash: str          # Anzeigeformat
    height: int
    bits: int
    bits_hex: str
    target: int
    coinbase_value: int     # Satoshi (1 XEC = 100), Subvention plus Gebuehren
    curtime: int
    mintime: int
    longpollid: str
    transactions: tuple[TemplateTx, ...]
    required_outputs: tuple[RequiredOutput, ...]
    template_id: str
    noncerange: str = "00000000ffffffff"
    sigoplimit: int | None = None
    sizelimit: int | None = None
    mutable: tuple[str, ...] = ()
    rules: tuple[str, ...] = ()
    warnings: tuple[str, ...] = field(default_factory=tuple)

    @property
    def target_hex(self) -> str:
        return target_hex(self.target)

    @property
    def total_fees(self) -> int:
        """Nur zur Anzeige (Teil von coinbase_value)."""
        return sum(t.fee for t in self.transactions)

    @property
    def minerfund_value(self) -> int:
        return sum(o.min_value for o in self.required_outputs if o.kind == "minerfund")

    @property
    def staking_value(self) -> int:
        return sum(o.min_value for o in self.required_outputs if o.kind == "stakingrewards")

    @property
    def miner_value(self) -> int:
        """Was nach Abzug der Pflichtausgaben an die Auszahladresse geht."""
        return self.coinbase_value - sum(o.min_value for o in self.required_outputs)


def _is_hex(s: object, nbytes: int | None = None) -> bool:
    if not isinstance(s, str) or len(s) % 2:
        return False
    try:
        raw = bytes.fromhex(s)
    except ValueError:
        return False
    return nbytes is None or len(raw) == nbytes


def _int(raw: dict, key: str, *, minimum: int | None = None) -> int:
    v = raw.get(key)
    if isinstance(v, bool) or not isinstance(v, int):
        raise TemplateError("bad-field", f"{key} missing or not an integer")
    if minimum is not None and v < minimum:
        raise TemplateError("bad-field", f"{key} below {minimum}")
    return v


def _amount(obj: dict, *keys: str) -> int:
    """Betrag in Satoshi. Nur ganze Zahlen: ein Dezimalbetrag koennte XEC statt Satoshi sein und wird nicht geraten."""
    for k in keys:
        if k in obj:
            v = obj[k]
            if isinstance(v, bool) or not isinstance(v, int) or v < 0:
                raise TemplateError("bad-required-output", f"{k} must be a non-negative integer (satoshi), got {v!r}")
            return v
    raise TemplateError("bad-required-output", f"none of {', '.join(keys)} present")


def _script_hex(value: object) -> bytes:
    if not _is_hex(value) or not value:
        raise TemplateError("bad-required-output", "script is not hex")
    return bytes.fromhex(value)  # type: ignore[arg-type]


def _one(entry: object) -> dict:
    if isinstance(entry, list):
        if len(entry) != 1:
            raise TemplateError("bad-required-output", "expected exactly one entry")
        entry = entry[0]
    if not isinstance(entry, dict):
        raise TemplateError("bad-required-output", "not an object")
    return entry


def parse_required_outputs(raw: dict, *, allow_empty_minerfund: bool = False) -> list[RequiredOutput]:
    """Pflichtausgaben aus der Vorlage (siehe Modul-Docstring). Leere Liste, wenn keine genannt sind.
    allow_empty_minerfund: NUR fuer den Regtest. Dort nennt die echte Node (im CI gemessen, Bitcoin ABC 0.34.6) den Miner Fund ohne
    Adressen; dann gibt es keine Pflichtausgabe. Im Mainnet bleibt eine leere Adressliste ein Fehler."""
    out: list[RequiredOutput] = []
    cbt = raw.get("coinbasetxn")
    cbt = cbt if isinstance(cbt, dict) else {}

    # -- Miner Fund
    mf = raw.get("minerfund")
    if mf is not None:                                   # -simplegbt: oberste Ebene mit Script
        mf = _one(mf)
        out.append(RequiredOutput("minerfund", _script_hex(mf.get("script")), _amount(mf, "amount", "minimumvalue")))
    elif isinstance(cbt.get("minerfund"), dict):
        mf = cbt["minerfund"]
        if "script" in mf:
            script = _script_hex(mf["script"])
        else:
            addrs = mf.get("addresses")
            if allow_empty_minerfund and isinstance(addrs, list) and not addrs:
                script = None
            elif not isinstance(addrs, list) or not addrs or not isinstance(addrs[0], str):
                raise TemplateError("bad-required-output", "minerfund has no addresses")
            else:
                try:
                    script = script_from_cashaddr(addrs[0])  # jede der genannten Adressen waere gueltig, die erste genuegt
                except AddressError as exc:
                    raise TemplateError("bad-required-output", f"minerfund address: {exc}") from None
        if script is not None:
            out.append(RequiredOutput("minerfund", script, _amount(mf, "minimumvalue", "amount")))

    # -- Staking-Belohnung
    sr = raw.get("stakingrewards")
    if sr is not None:
        sr = _one(sr)
        out.append(RequiredOutput("stakingrewards", _script_hex(sr.get("script")), _amount(sr, "amount", "minimumvalue")))
    elif isinstance(cbt.get("stakingrewards"), dict):
        sr = cbt["stakingrewards"]
        ps = sr.get("payoutscript")
        script_hex = ps.get("hex") if isinstance(ps, dict) else sr.get("script")
        out.append(RequiredOutput("stakingrewards", _script_hex(script_hex), _amount(sr, "minimumvalue", "amount")))
    return out


def parse_template(raw: dict, *, pow_limit: int | None = None, regtest: bool = False) -> BlockTemplate:
    if not isinstance(raw, dict):
        raise TemplateError("bad-template", "not an object")
    warnings: list[str] = []

    version = _int(raw, "version")
    if version < MIN_BLOCK_VERSION:
        raise TemplateError("bad-version", f"version {version} < {MIN_BLOCK_VERSION}; the node would reject the block")
    height = _int(raw, "height", minimum=1)
    coinbase_value = _int(raw, "coinbasevalue", minimum=1)
    curtime = _int(raw, "curtime", minimum=1)
    mintime = _int(raw, "mintime", minimum=1)
    if curtime < mintime:
        raise TemplateError("bad-time", "curtime below mintime")

    prev = raw.get("previousblockhash")
    if not _is_hex(prev, 32):
        raise TemplateError("bad-field", "previousblockhash must be 64 hex chars")

    bits_hex = raw.get("bits")
    if not isinstance(bits_hex, str) or len(bits_hex) != 8 or not _is_hex(bits_hex):
        raise TemplateError("bad-bits", "bits must be 8 hex chars")
    bits = int(bits_hex, 16)
    comp = compact_to_target(bits)
    if pow_limit is not None:
        ok, why = check_pow_bits(bits, pow_limit)
        if not ok:
            raise TemplateError("bad-bits", f"bits fail CheckProofOfWork preconditions ({why})")
    elif comp.negative or comp.overflow or comp.target == 0:
        raise TemplateError("bad-bits", "negative, zero or overflowing target")

    tgt = raw.get("target")
    if tgt is not None:
        if not _is_hex(tgt, 32):
            raise TemplateError("bad-field", "target must be 64 hex chars")
        if int(tgt, 16) != comp.target:
            raise TemplateError("target-bits-mismatch", "target does not equal SetCompact(bits)")

    if raw.get("noncerange", "00000000ffffffff") != "00000000ffffffff":
        raise TemplateError("bad-field", "unexpected noncerange")

    longpollid = raw.get("longpollid", "")
    if not isinstance(longpollid, str):
        raise TemplateError("bad-field", "longpollid must be a string")

    txs: list[TemplateTx] = []
    for i, t in enumerate(raw.get("transactions") or []):
        if not isinstance(t, dict) or not _is_hex(t.get("data")) or not _is_hex(t.get("txid"), 32):
            raise TemplateError("bad-tx", f"transaction {i} malformed")
        wtxid = t.get("hash", t["txid"])
        if not _is_hex(wtxid, 32):
            raise TemplateError("bad-tx", f"transaction {i} malformed")
        txs.append(TemplateTx(t["data"], t["txid"], wtxid, int(t.get("fee", 0)), int(t.get("weight", 0)),
                              int(t.get("sigops", 0))))

    required = parse_required_outputs(raw, allow_empty_minerfund=regtest)
    if not required:
        warnings.append("no-required-outputs")   # auf Mainnet ungewoehnlich: der Miner Fund ist Pflicht
    if sum(o.min_value for o in required) >= coinbase_value:
        raise TemplateError("bad-required-output", "required outputs consume the whole coinbase value")

    tid = hashlib.sha256(
        f"{prev}|{bits_hex}|{version}|{coinbase_value}|{','.join(t.txid for t in txs)}|"
        f"{','.join(o.script.hex() + ':' + str(o.min_value) for o in required)}".encode()
    ).hexdigest()[:16]

    return BlockTemplate(
        version=version, prev_hash=prev, height=height, bits=bits, bits_hex=bits_hex, target=comp.target,
        coinbase_value=coinbase_value, curtime=curtime, mintime=mintime, longpollid=longpollid,
        transactions=tuple(txs), required_outputs=tuple(required), template_id=tid,
        sigoplimit=raw.get("sigoplimit"), sizelimit=raw.get("sizelimit"),
        mutable=tuple(raw.get("mutable") or ()), rules=tuple(raw.get("rules") or ()), warnings=tuple(warnings),
    )


def fetch_template(rpc: RpcClient, *, longpollid: str | None = None, timeout: float | None = None,
                   pow_limit: int | None = None, regtest: bool = False) -> BlockTemplate:
    """Blockierend. Fuer asyncio: asyncio.to_thread(fetch_template, ...)."""
    req: dict = {}
    if longpollid:
        req["longpollid"] = longpollid
    try:
        raw = rpc.call("getblocktemplate", [req], timeout=timeout)
    except RpcWarmup as exc:
        raise TemplateNotReady(f"node warming up: {exc.message}") from None
    except RpcError as exc:
        if exc.code == RPC_CLIENT_NOT_CONNECTED:
            raise TemplateNotReady(f"node not connected: {exc.message}") from None
        if exc.code == RPC_CLIENT_IN_INITIAL_DOWNLOAD:
            raise TemplateNotReady(f"initial block download: {exc.message}") from None
        raise
    return parse_template(raw, pow_limit=pow_limit, regtest=regtest)


def interpret_bip22_result(result: object) -> tuple[bool, str]:
    """BIP22-Ergebnis von getblocktemplate(mode=proposal) oder submitblock.

    None = gueltig. String = Ablehnungsgrund bzw. Zwischenzustand. Nur None ist Erfolg;
    'duplicate', 'inconclusive*' und alle anderen Strings sind KEIN Erfolg.
    """
    if result is None:
        return True, "valid"
    if isinstance(result, str):
        return False, result
    return False, f"unexpected-result-type:{type(result).__name__}"


def propose_block(rpc: RpcClient, block_hex: str) -> tuple[bool, str]:
    """Prueft einen kompletten Block ohne PoW gegen den Tip (TestBlockValidity).

    Die Node liefert dabei auch 'duplicate*' und 'inconclusive-not-best-prevblk'.
    """
    result = rpc.call("getblocktemplate", [{"mode": "proposal", "data": block_hex}])
    return interpret_bip22_result(result)


def now() -> float:
    return time.time()
