#!/usr/bin/env python3
"""Mainnet-Vorabpruefung der Blockkonstruktion OHNE einen Block einzureichen.

Die echte Node bewertet einen vom Pool gebauten Block ueber getblocktemplate(mode=proposal). Dieser Modus prueft den ganzen Block
gegen die aktuelle Kettenspitze (Coinbase, Merkle-Wurzel, Pflichtausgaben, Hoehe, Zeit, Transaktionen), aber NICHT den Proof-of-Work.
Es wird nichts eingereicht (kein submitblock) und nichts veraendert. Der Pool laeuft dabei ungestoert weiter.

Ablauf:
  1. Node muss `main` sein und synchron.
  2. Blockvorlage holen, Block mit Nonce 0 und der angegebenen Auszahladresse bauen (derselbe Code wie im Pool).
  3. Proposal: Erwartung "null" = gueltig (nur der PoW fehlt).
  4. Gegenproben, die ABGELEHNT werden muessen (sonst waere die Pruefung wertlos): falsche Merkle-Wurzel, falscher Vorgaengerhash.
  5. Informativ: dieselbe Coinbase OHNE Pflichtausgaben (Miner Fund / Staking). Zeigt, ob und wie die Node sie durchsetzt.

Benutzung im Pool-Container (ohne Datei, Skript per Standardeingabe):
    docker exec -i <web-container> python - --address <Auszahladresse> < scripts/mainnet_proposal_check.py
Zugangsdaten und Node-Adresse kommen aus /secrets/node-rpc.env und NODE_HOST (wie beim Pool)."""
import argparse
import dataclasses
import os
import struct
import sys

try:
    ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for _p in ("common", "stratum"):
        sys.path.insert(0, os.path.join(ROOT, _p))
except NameError:                                          # per Standardeingabe gestartet: Pakete sind installiert
    pass

from xeccommon.rpc import RpcClient                                       # noqa: E402
from xecpool.address import decode_address, script_to_address            # noqa: E402
from xecpool.coinbase import varint                                       # noqa: E402
from xecpool.job_factory import CoinbaseJobFactory                        # noqa: E402
from xecpool.merkle import dsha256, display_to_internal, merkle_root      # noqa: E402
from xecpool.template import fetch_template, propose_block                # noqa: E402


class Report:
    def __init__(self):
        self.ok = True

    def line(self, ok: bool | None, text: str) -> None:
        tag = "INFO   " if ok is None else ("OK     " if ok else "FEHLER ")
        if ok is False:
            self.ok = False
        print(tag + text, flush=True)


def read_creds(path: str) -> tuple[str, str, int]:
    vals = {}
    with open(path, encoding="utf-8") as fh:
        for ln in fh:
            if "=" in ln:
                k, v = ln.strip().split("=", 1)
                vals[k] = v
    return vals["RPC_USER"], vals["RPC_PASSWORD"], int(vals.get("RPC_PORT", "8332"))


def build_block(tpl, job, *, tamper: str | None = None) -> str:
    en1, en2 = b"\x00\x00\x00\x01", b"\x00\x00\x00\x02"
    coinbase = job.coinb1 + en1 + en2 + job.coinb2
    ids = [dsha256(coinbase)] + [display_to_internal(t.txid) for t in tpl.transactions]
    merkle = merkle_root(ids)
    prev = display_to_internal(tpl.prev_hash)
    if tamper == "merkle":
        merkle = bytes(32)
    if tamper == "prev":
        prev = bytes([prev[0] ^ 1]) + prev[1:]
    ntime = max(tpl.curtime, tpl.mintime)
    header = struct.pack("<i32s32sIII", tpl.version, prev, merkle, ntime, tpl.bits, 0)
    txs = b"".join(bytes.fromhex(t.data) for t in tpl.transactions)
    return (header + varint(1 + len(tpl.transactions)) + coinbase + txs).hex()


def run(rpc, address: str, rep: Report) -> None:
    info = rpc.call("getblockchaininfo")
    rep.line(info.get("chain") == "main", f"Node laeuft im Netz '{info.get('chain')}' (erwartet: main)")
    rep.line(not info.get("initialblockdownload", True) and info.get("blocks") == info.get("headers"),
             f"Node ist synchron (Hoehe {info.get('blocks')})")
    if not rep.ok:
        return
    tpl = fetch_template(rpc)
    rep.line(True, f"Blockvorlage erhalten: Hoehe {tpl.height}, {len(tpl.transactions)} Transaktionen, "
                   f"coinbasevalue {tpl.coinbase_value} Satoshi")
    for o in tpl.required_outputs:
        shown = script_to_address(o.script, "main") or o.script.hex()
        rep.line(None, f"Pflichtausgabe {o.kind}: mindestens {o.min_value} Satoshi an {shown}")
    if not tpl.required_outputs:
        rep.line(None, "Die Vorlage nennt keine Pflichtausgaben (Miner Fund / Staking). Auf Mainnet waere das ungewoehnlich.")
    rep.line(None, f"Anteil fuer deine Adresse: {tpl.miner_value} Satoshi; Warnungen der Vorlage: {list(tpl.warnings) or 'keine'}")

    job = CoinbaseJobFactory(decode_address(address, "main")).build(tpl, "check0001", True, max(tpl.curtime, tpl.mintime))
    ok, reason = propose_block(rpc, build_block(tpl, job))
    rep.line(ok, f"Echter Pool-Block (Nonce 0, ohne PoW) wird von der Mainnet-Node geprueft: {'GUELTIG' if ok else 'ABGELEHNT: ' + reason}")
    for name, why in (("merkle", "falsche Merkle-Wurzel"), ("prev", "falscher Vorgaengerhash")):
        ok2, reason2 = propose_block(rpc, build_block(tpl, job, tamper=name))
        rep.line(not ok2, f"Gegenprobe ({why}) wird abgelehnt: {reason2 if not ok2 else 'WURDE FAELSCHLICH AKZEPTIERT'}")

    # Nur zur Information: Coinbase ohne Pflichtausgaben. Ein Block ohne Miner Fund waere im Netz ungueltig; ob die Node das schon im
    # proposal-Modus meldet, ist nicht sicher, deshalb zaehlt diese Zeile nicht als Fehler.
    if tpl.required_outputs:
        bare = dataclasses.replace(tpl, required_outputs=())
        job2 = CoinbaseJobFactory(decode_address(address, "main")).build(bare, "check0002", True, max(tpl.curtime, tpl.mintime))
        ok3, reason3 = propose_block(rpc, build_block(bare, job2))
        rep.line(None, "Dieselbe Coinbase OHNE Pflichtausgaben: "
                       + ("von der Node im proposal-Modus ABGELEHNT: " + reason3 if not ok3 else "von der Node im proposal-Modus AKZEPTIERT "
                          "(sie setzt die Pflichtausgaben dort nicht durch; der Pool schliesst sie trotzdem immer ein)"))


def main(argv: list[str] | None = None, rpc=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--address", required=True, help="Auszahladresse (Mainnet), z. B. die aus dem Dashboard")
    ap.add_argument("--secrets", default="/secrets/node-rpc.env")
    ap.add_argument("--node-host", default=os.environ.get("NODE_HOST", "node"))
    a = ap.parse_args(argv)
    if rpc is None:
        user, password, port = read_creds(a.secrets)
        rpc = RpcClient(f"http://{a.node_host}:{port}/", user, password, timeout=60)
    rep = Report()
    run(rpc, a.address, rep)
    print("\nERGEBNIS:", "ALLES IN ORDNUNG (kein Block eingereicht)" if rep.ok else "FEHLER, siehe oben")
    return 0 if rep.ok else 1


if __name__ == "__main__":
    sys.exit(main())
