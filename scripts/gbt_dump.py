#!/usr/bin/env python3
"""Zeigt die ECHTE getblocktemplate-Antwort der laufenden eCash-Node und prueft, ob der Pool sie versteht.

Warum: Der Pool wurde nach der oeffentlichen Dokumentation von Bitcoin ABC gebaut, aber noch nie gegen eine echte eCash-Node
gestartet. Dieses Skript ist der erste Test. Es aendert nichts, reicht nichts ein und gibt keine Zugangsdaten aus.

Benutzung im Pool-Container (ohne Datei):
    docker exec -i <web-container> python - < scripts/gbt_dump.py
"""
import json
import os
import sys

try:
    ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for _p in ("common", "stratum"):
        sys.path.insert(0, os.path.join(ROOT, _p))
except NameError:
    pass

from xeccommon.rpc import RpcClient, RpcError                            # noqa: E402
from xecpool.template import TemplateError, parse_template               # noqa: E402


def creds(path="/secrets/node-rpc.env"):
    vals = {}
    with open(path, encoding="utf-8") as fh:
        for ln in fh:
            if "=" in ln:
                k, v = ln.strip().split("=", 1)
                vals[k] = v
    return vals["RPC_USER"], vals["RPC_PASSWORD"], int(vals.get("RPC_PORT", "8332"))


def shorten(obj, depth=0):
    """Kuerzt lange Hex-Texte und die Transaktionsliste, damit die Ausgabe lesbar bleibt."""
    if isinstance(obj, dict):
        return {k: (f"<{len(v)} Transaktionen>" if k == "transactions" and isinstance(v, list) else shorten(v, depth + 1))
                for k, v in obj.items()}
    if isinstance(obj, list):
        return [shorten(v, depth + 1) for v in obj]
    if isinstance(obj, str) and len(obj) > 90:
        return obj[:40] + "..." + obj[-10:]
    return obj


def main() -> int:
    if "--rpc-url" in sys.argv:   # ohne Pool-Container, z. B. im CI gegen eine Regtest-Node: --rpc-url URL --rpc-user U --rpc-password P
        arg = lambda n: sys.argv[sys.argv.index(n) + 1]            # noqa: E731
        rpc = RpcClient(arg("--rpc-url"), arg("--rpc-user"), arg("--rpc-password"), timeout=60)
    else:
        user, password, port = creds()
        rpc = RpcClient(f"http://{os.environ.get('NODE_HOST', 'node')}:{port}/", user, password, timeout=60)
    try:
        info = rpc.call("getnetworkinfo")
        print("Node:", info.get("subversion"), "| Verbindungen:", info.get("connections"))
        bc = rpc.call("getblockchaininfo")
        print("Netz:", bc.get("chain"), "| Hoehe:", bc.get("blocks"), "| Header:", bc.get("headers"), "| IBD:", bc.get("initialblockdownload"))
    except RpcError as exc:
        print("FEHLER bei der Node-Abfrage:", exc)
        return 1
    try:
        raw = rpc.call("getblocktemplate", [{}])
    except RpcError as exc:
        print("FEHLER getblocktemplate:", exc.code, exc.message)
        return 1
    print("\n=== Antwort der Node (gekuerzt) ===")
    print(json.dumps(shorten(raw), indent=2, sort_keys=True))
    print("\n=== Versteht der Pool diese Antwort? ===")
    try:
        t = parse_template(raw)
    except TemplateError as exc:
        print("NEIN:", exc)
        return 1
    print("JA. Hoehe", t.height, "| bits", t.bits_hex, "| Transaktionen", len(t.transactions), "| coinbasevalue", t.coinbase_value)
    for o in t.required_outputs:
        print(" Pflichtausgabe", o.kind, "mindestens", o.min_value, "Script", o.script.hex())
    print(" Anteil fuer die Auszahladresse:", t.miner_value, "| Warnungen:", list(t.warnings) or "keine")
    return 0


if __name__ == "__main__":
    sys.exit(main())
