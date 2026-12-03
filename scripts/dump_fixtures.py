#!/usr/bin/env python3
"""Erzeugt Beispielantworten der API aus dem ECHTEN Backend (Gesamtpool mit simulierter Node) fuer die Frontend-Tests.
Aufruf:  python scripts/dump_fixtures.py [Zielordner]      (Standard: frontend/tests/fixtures)"""
import asyncio
import json
import logging
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for p in ("common", "backend", "stratum", "tests"):
    sys.path.insert(0, os.path.join(ROOT, p))

from test_runtime import ADDR_A, Harness, wait_for      # noqa: E402

ENDPOINTS = {
    "overview": "/api/overview", "node": "/api/node", "pool": "/api/pool", "miners": "/api/miners", "attempts": "/api/attempts",
    "settings": "/api/settings", "payout": "/api/payout", "connection": "/api/connection", "blocks": "/api/blocks",
    "shares": "/api/shares", "diagnostics": "/api/diagnostics/stats", "difficulty": "/api/difficulty", "events": "/api/events",
    "errors": "/api/errors", "backups": "/api/backups", "health": "/api/health", "auth_state": "/api/health/live",
}


async def build(out_dir: str) -> dict:
    logging.getLogger("xecpool").setLevel(logging.CRITICAL)
    h = Harness()
    await h.start()
    try:
        await h.api("PUT", "/api/payout", {"address": ADDR_A})
        await wait_for(lambda: h.rt.manager.current is not None)
        c = await h.miner("Paddr.rig1")
        await h.next_msg(c, "mining.set_difficulty")
        note = await h.next_msg(c, "mining.notify")
        await h.submit(c, note["params"])                                   # echter Blockfund (leichtes Regtest-Target)
        await h.rt.submitter.wait_idle()
        for i in range(3):                                                  # abgelehnte Shares (unbekannter Job)
            await c.call("mining.submit", [c.worker, "deadbeef", f"{i:08x}", note["params"][7], f"{i:08x}"], 90 + i)
        c2 = await h.miner("Paddr.rig2")                                    # zweiter Miner, danach offline
        await h.next_msg(c2, "mining.set_difficulty")
        c2.w.close()
        await wait_for(lambda: h.rt.miners.get("rig2") and not h.rt.miners.get("rig2")["online"])
        await h.api("POST", "/api/backups")
        await wait_for(lambda: (h.rt.db.query_one("SELECT status FROM blocks") or {}).get("status") == "node_accepted")
        await asyncio.sleep(0.4)
        h.rt.sink.flush()
        os.makedirs(out_dir, exist_ok=True)
        shapes = {}
        for name, path in ENDPOINTS.items():
            st, data, _ = await h.api("GET", path, host="192.168.178.50:8781", token=None if name == "auth_state" else "auto")
            assert st == 200, (name, st, data)
            with open(os.path.join(out_dir, f"{name}.json"), "w", encoding="utf-8") as fh:
                json.dump(data, fh, indent=1, sort_keys=True, ensure_ascii=False)
            shapes[name] = data
        blk = shapes["blocks"]["blocks"][0]["hash"]
        shr = shapes["shares"]["shares"][0]["id"]
        for name, path in (("block_detail", f"/api/blocks/{blk}"), ("share_detail", f"/api/shares/{shr}"), ("miner_detail", "/api/miners/rig1")):
            st, data, _ = await h.api("GET", path)
            assert st == 200, (name, st)
            with open(os.path.join(out_dir, f"{name}.json"), "w", encoding="utf-8") as fh:
                json.dump(data, fh, indent=1, sort_keys=True, ensure_ascii=False)
            shapes[name] = data
        return shapes
    finally:
        await h.stop()


def main() -> None:
    out = sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, "frontend", "tests", "fixtures")
    shapes = asyncio.run(build(out))
    print(f"{len(shapes)} Dateien nach {out} geschrieben:", ", ".join(sorted(shapes)))


if __name__ == "__main__":
    main()
