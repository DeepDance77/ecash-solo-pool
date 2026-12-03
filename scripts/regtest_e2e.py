#!/usr/bin/env python3
"""Ende-zu-Ende-Pruefung der Blockfindung gegen einen ECHTEN eCash-Node (Bitcoin ABC) im Regtest (Live-Pruefung, noch nie ausgefuehrt).

Ablauf:
  1. Startet den Pool-Prozess (echte Datenbank, echter Stratum-Server) gegen die angegebene Node.
  2. Fehlerfaelle mit dem Testminer: veraenderte Coinbase/Merkle-Wurzel, falsche Nonce, unbekannter Job usw. Danach muss die
     Blockhoehe der Node UNVERAENDERT sein.
  3. Der Testminer (eigener Code) findet N Bloecke und reicht sie ein.
  4. Fuer jeden Block fragt das Skript die ECHTE Node: Block in der Kette? Header-Felder (Nonce, nBits, Merkle-Wurzel, Zeit) gleich
     dem Header des Testminers? Erste Coinbase-Ausgabe == Auszahlungsskript der konfigurierten Adresse? Hoehe +1?
  Ergebnis: Tabelle OK/FEHLER und Rueckgabewert 0 nur, wenn alles stimmt.

Benutzung (Node im Regtest, z. B. `bitcoind -regtest -server -rpcuser=u -rpcpassword=p -rpcport=PORT -avalanchestakingrewards=1`):
    python scripts/regtest_e2e.py --rpc-url http://127.0.0.1:PORT/ --rpc-user u --rpc-password p --blocks 3
Selbsttest der Pruefung gegen die simulierte Node (zeigt NICHT, dass die echte Node die Bloecke annimmt):
    python scripts/regtest_e2e.py --selftest
Sicherheit: Es wird ausschliesslich mit einer frisch erzeugten Adresse gearbeitet, deren Schluessel niemand besitzt (Testcoins gehen
verloren, im Regtest ohne Bedeutung). Nie gegen Mainnet starten: das Skript bricht ab, wenn `chain` nicht `regtest` ist."""
import argparse
import asyncio
from decimal import Decimal
import logging
import os
import struct
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for p in ("common", "backend", "stratum"):
    sys.path.insert(0, os.path.join(ROOT, p))

from app.db import Database                                   # noqa: E402
from app.runtime import PoolRuntime                           # noqa: E402
from app.settings import SettingsStore                        # noqa: E402
from xeccommon.rpc import RpcClient                           # noqa: E402
from xecpool import testminer as tm                           # noqa: E402
from xecpool.address import cashaddr_decode, cashaddr_encode, decode_address   # noqa: E402

def fresh_regtest_address() -> str:
    """P2PKH-CashAddr (ecregtest:) mit zufaelligem Hash160: niemand besitzt den Schluessel. Nur fuer den Regtest."""
    return cashaddr_encode("ecregtest", "p2pkh", os.urandom(20))


class Report:
    def __init__(self):
        self.rows: list[tuple[bool, str, str]] = []

    def add(self, ok: bool, name: str, detail: str = "") -> bool:
        self.rows.append((ok, name, detail))
        print(f"{'OK     ' if ok else 'FEHLER '}{name}" + (f"  [{detail}]" if detail else ""), flush=True)
        return ok

    @property
    def ok(self) -> bool:
        return bool(self.rows) and all(r[0] for r in self.rows)


def verify_block(rpc: RpcClient, rec: dict, script_hex: str, expected_height: int, rep: Report, required=()) -> None:
    h = rec["hash"]
    hdr = bytes.fromhex(rec["header"])
    version, prev, merkle, ntime, bits, nonce = struct.unpack("<i32s32sIII", hdr)
    try:
        info = rpc.call("getblockheader", [h])
    except Exception as exc:                                          # noqa: BLE001
        rep.add(False, f"Block {h[:16]}…: Node kennt den Block nicht", str(exc)[:120])
        return
    rep.add(info.get("hash") == h, f"Block {h[:16]}…: Hash laut Node == selbst berechneter Hash")
    rep.add(info.get("height") == expected_height, f"Block {h[:16]}…: Hoehe {expected_height}", f"Node: {info.get('height')}")
    rep.add(int(info.get("nonce", -1)) == nonce, f"Block {h[:16]}…: Nonce stimmt")
    rep.add(str(info.get("bits", "")).lower() == f"{bits:08x}", f"Block {h[:16]}…: nBits stimmt", str(info.get("bits")))
    rep.add(info.get("merkleroot") == merkle[::-1].hex(), f"Block {h[:16]}…: Merkle-Wurzel stimmt")
    rep.add(int(info.get("time", -1)) == ntime, f"Block {h[:16]}…: Zeit stimmt")
    rep.add(int(info.get("confirmations", 0)) >= 1, f"Block {h[:16]}…: in der Hauptkette", f"Bestaetigungen: {info.get('confirmations')}")
    try:
        blk = rpc.call("getblock", [h, 2])
        cb = blk["tx"][0]
        out0 = cb["vout"][0]["scriptPubKey"]["hex"]
        rep.add(out0 == script_hex, f"Block {h[:16]}…: Coinbase zahlt an die konfigurierte Adresse", f"Ausgabe 0: {out0[:50]}")
        paid = {}
        for o in cb["vout"]:
            sat = int((Decimal(str(o["value"])) * 100).to_integral_value())
            paid[o["scriptPubKey"]["hex"]] = paid.get(o["scriptPubKey"]["hex"], 0) + sat
        for ro in required:
            rep.add(paid.get(ro.script.hex(), 0) >= ro.min_value, f"Block {h[:16]}…: Coinbase enthaelt Pflichtausgabe {ro.kind}",
                    f"gezahlt {paid.get(ro.script.hex(), 0)}, verlangt {ro.min_value}")
    except Exception as exc:                                          # noqa: BLE001
        rep.add(False, f"Block {h[:16]}…: Coinbase-Auszahlung nicht pruefbar", str(exc)[:120])


async def run(rpc: RpcClient, blocks: int, workdir: str, rpc_for_verify: RpcClient, selftest_hooks=None) -> Report:
    rep = Report()
    logging.getLogger("xecpool").setLevel(logging.WARNING)
    chain = rpc.call("getblockchaininfo")["chain"]
    if not rep.add(chain == "regtest", "Node laeuft im Regtest", f"chain={chain}"):
        return rep
    with Database(os.path.join(workdir, "pool.db")) as db:
        SettingsStore(db).update({"network": "regtest"})
    rt = PoolRuntime(workdir, rpc, listen_host="127.0.0.1", stratum_port_override=0,
                     intervals={"node_poll": 1.0, "poll_status": 0.5, "save_miners": 5, "sink_flush": 0.1, "publish": 5, "prune": 3600, "backup": 3600})
    await rt.start()
    try:
        addr = fresh_regtest_address()
        script_hex = decode_address(addr, "regtest").script_hex
        res = rt.service.set_payout({"address": addr, "confirm": True}, "regtest-e2e")
        if asyncio.iscoroutine(res):
            await res
        for _ in range(100):
            if rt.manager.current is not None:
                break
            await asyncio.sleep(0.1)
        if not rep.add(rt.manager.current is not None, "Pool hat eine gueltige Blockvorlage von der echten Node"):
            return rep
        port, user = rt.server.port, f"{addr}.e2e"
        required = tuple(rt.manager.current.required_outputs)
        rep.add(True, f"Pflichtausgaben laut Vorlage: {[o.kind for o in required] or 'keine'}")
        height0 = rpc_for_verify.call("getblockcount")
        for name in ("tampered-merkle", "tampered-coinbase", "bad-nonce", "unknown-job", "bad-extranonce2", "unauthorized"):
            o = await tm.run_scenario("127.0.0.1", port, user, name, timeout=20)
            rep.add(o.passed, f"Fehlerfall {name}", o.observed)
        rep.add(rpc_for_verify.call("getblockcount") == height0, "Nach den Fehlerfaellen ist die Blockhoehe unveraendert", f"{height0}")
        found = await tm.mine_forever("127.0.0.1", port, user, blocks=blocks, timeout=20, log=lambda s: print("   ", s, flush=True))
        for i, rec in enumerate(found, 1):
            rep.add(rec["accepted"], f"Testminer-Treffer {i}: vom Pool angenommen")
            verify_block(rpc_for_verify, rec, script_hex, height0 + i, rep, required)
        if found:
            best = rpc_for_verify.call("getbestblockhash")
            rep.add(best == found[-1]["hash"], "Letzter Block ist die Spitze der Node-Kette")
        rep.add(len(found) == blocks, f"{blocks} Bloecke gefunden", f"gefunden: {len(found)}")
        await asyncio.sleep(1.0)
        by = rt.service.blocks({})["summary"]["by_status"]
        rep.add(sum(v for k, v in by.items() if k in ("node_accepted", "network_confirmed", "mature")) == blocks,
                "Blockhistorie des Pools: alle Bloecke von der Node akzeptiert", str(by))
    finally:
        await rt.stop()
    return rep


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--rpc-url")
    ap.add_argument("--rpc-user")
    ap.add_argument("--rpc-password")
    ap.add_argument("--blocks", type=int, default=3)
    ap.add_argument("--selftest", action="store_true", help="Pruefung gegen die simulierte Node (nur Selbsttest des Skripts)")
    a = ap.parse_args(argv)
    if a.selftest:
        return selftest(a.blocks)
    if not (a.rpc_url and a.rpc_user is not None and a.rpc_password is not None):
        ap.error("--rpc-url, --rpc-user und --rpc-password sind noetig (oder --selftest)")
    rpc = RpcClient(a.rpc_url, a.rpc_user, a.rpc_password, timeout=30)
    with tempfile.TemporaryDirectory() as d:
        rep = asyncio.run(run(rpc, a.blocks, d, rpc))
    print("\nERGEBNIS:", "ALLES IN ORDNUNG" if rep.ok else "FEHLER, siehe oben")
    return 0 if rep.ok else 1


def selftest(blocks: int) -> int:
    """Pruefung gegen die simulierte Node: derselbe Ablauf, die Node-Antworten werden aus den eingereichten Bloecken gebaut."""
    for p in ("tests",):
        sys.path.insert(0, os.path.join(ROOT, p))
    import hashlib
    from block_decoder import decode_block
    from fake_node import FakeNode, USER, PASSWORD, synced_node
    from gbt_fixture import gbt
    from test_template_manager import State, make_fake

    class RegState(State):
        def template(self):
            return gbt(height=self.height, prev=self.prev, txs=self.txs, longpollid=self.lpid(), bits="207fffff")

    dsha = lambda b: hashlib.sha256(hashlib.sha256(b).digest()).digest()     # noqa: E731
    chain: list[bytes] = []
    state = RegState()
    with FakeNode() as fake, tempfile.TemporaryDirectory() as d:
        synced_node(fake, chain="regtest", peers=3)
        make_fake(fake, state)

        def submit(p):
            raw = bytes.fromhex(p[0])
            chain.append(raw)
            state.bump(height=state.height + 1, prev=dsha(raw[:80])[::-1].hex())
        fake.handlers["submitblock"] = submit
        fake.handlers["getblockcount"] = lambda p: 1000 + len(chain)
        fake.handlers["getbestblockhash"] = lambda p: dsha(chain[-1][:80])[::-1].hex() if chain else state.prev

        def header(p):
            for i, raw in enumerate(chain):
                if dsha(raw[:80])[::-1].hex() == p[0]:
                    v, prev, merkle, t, bits, nonce = struct.unpack("<i32s32sIII", raw[:80])
                    return {"hash": p[0], "height": 1001 + i, "confirmations": len(chain) - i, "nonce": nonce, "bits": f"{bits:08x}",
                            "merkleroot": merkle[::-1].hex(), "time": t}
            from fake_node import FakeRpcError
            raise FakeRpcError(-5, "Block not found")
        fake.handlers["getblockheader"] = header

        def getblock(p):
            for raw in chain:
                if dsha(raw[:80])[::-1].hex() == p[0]:
                    b = decode_block(raw)
                    return {"tx": [{"vout": [{"value": o["value"] / 100, "scriptPubKey": {"hex": o["script"].hex()}} for o in b["vtx"][0]["vout"]]}]}
            from fake_node import FakeRpcError
            raise FakeRpcError(-5, "Block not found")
        fake.handlers["getblock"] = getblock
        fake.handlers["validateaddress"] = lambda p: {"isvalid": True, "address": p[0], "scriptPubKey": decode_address(p[0], "regtest").script_hex}
        rpc = RpcClient(fake.url, USER, PASSWORD, timeout=10)
        rep = asyncio.run(run(rpc, blocks, d, rpc))
    print("\nSELBSTTEST:", "bestanden (simulierte Node, kein Beweis fuer die echte Node)" if rep.ok else "FEHLER")
    return 0 if rep.ok else 1


if __name__ == "__main__":
    sys.exit(main())
