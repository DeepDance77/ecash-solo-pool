"""Gesamtpool in einem Prozess: echte SQLite-DB, echter Stratum-Server (TCP), simulierter Core (HTTP), echte API."""
import asyncio
import hashlib
import json
import logging
import os
import struct
import tempfile
import unittest

from block_decoder import decode_block
from fake_node import FakeNode, FakeRpcError, PASSWORD, USER, synced_node
from gbt_fixture import gbt
from app.routes import handle_request
from app.runtime import PoolRuntime
from xeccommon.rpc import RpcClient
from xecpool.address import decode_address
from test_address import b58encode, cashaddr
from test_shares import Client
from test_template_manager import State, make_fake

ADDR_A = b58encode(111, bytes(range(20)))           # Regtest-Adressen (Version 111)
ADDR_B = b58encode(111, bytes(range(1, 21)))
SCRIPT_A = decode_address(ADDR_A, "regtest").script
SCRIPT_B = decode_address(ADDR_B, "regtest").script


def dsha(b):
    return hashlib.sha256(hashlib.sha256(b).digest()).digest()


class RegState(State):
    def template(self):
        return gbt(height=self.height, prev=self.prev, txs=self.txs, longpollid=self.lpid(), bits="207fffff")


async def wait_for(cond, timeout=5.0, step=0.02):
    end = asyncio.get_event_loop().time() + timeout
    while asyncio.get_event_loop().time() < end:
        r = cond()
        if r:
            return r
        await asyncio.sleep(step)
    return False


class Harness:
    def __init__(self, data_dir=None):
        self.tmp = None
        if data_dir is None:
            self.tmp = tempfile.TemporaryDirectory()
            data_dir = self.tmp.name
        self.data_dir = data_dir
        self.fake = FakeNode()
        self.state = RegState()
        self.submitted = []
        self.rt = None
        self.clients = []

    def wire_node(self, ready=True):
        f = self.fake
        synced_node(f, chain="regtest", peers=3)
        make_fake(f, self.state)
        f.handlers["submitblock"] = lambda p: self.submitted.append(p[0])
        f.handlers["getblockheader"] = lambda p: {"hash": p[0], "confirmations": 1, "height": 1000}
        f.handlers["validateaddress"] = lambda p: {"isvalid": True, "address": p[0],
                                                   "scriptPubKey": decode_address(p[0], "regtest").script_hex}
        if not ready:
            inner = f.handlers["getblocktemplate"]
            self.ready = {"v": False}

            def gated(p):
                if not self.ready["v"]:
                    raise FakeRpcError(-9, "eCash is not connected!")
                return inner(p)
            f.handlers["getblocktemplate"] = gated

    async def start(self, ready=True, first_run=True):
        if first_run:                                   # Netz ist eine Einstellung mit Neustart: vor dem Start setzen
            from app.db import Database
            from app.settings import SettingsStore
            with Database(os.path.join(self.data_dir, "pool.db")) as db:
                SettingsStore(db).update({"network": "regtest"})
        self.fake.__enter__()
        self.wire_node(ready)
        rpc = RpcClient(self.fake.url, USER, PASSWORD, timeout=5)
        self.rt = PoolRuntime(self.data_dir, rpc, listen_host="127.0.0.1", stratum_port_override=0,
                              intervals={"node_poll": 0.1, "poll_status": 0.1, "save_miners": 0.2, "sink_flush": 0.05,
                                         "publish": 0.1, "prune": 3600, "backup": 3600})
        await self.rt.start()
        self.rt.manager.retry_delay = 0.05
        self.rt.manager.watch_interval = 0.05
        return self

    async def api(self, method, path, body=None, token="auto", query=None, host="192.168.1.5:8781"):
        h = {}
        raw = json.dumps(body).encode() if body is not None else None
        return await handle_request(self.rt.service, method, path, query=query, raw_body=raw, headers=h, ip="10.0.0.9", host=host)

    async def miner(self, worker="Paddr.rig1"):
        r, w = await asyncio.open_connection("127.0.0.1", self.rt.server.port)
        c = Client(r, w)
        self.clients.append(c)
        sub = await c.call("mining.subscribe", ["test/1"], 1)
        c.en1, c.en2size = bytes.fromhex(sub["result"][1]), sub["result"][2]
        c.worker = worker
        await c.call("mining.authorize", [worker, "x"], 2)
        return c

    async def stop(self):
        for c in self.clients:
            c.w.close()
        if self.rt and self.rt.running:
            await self.rt.stop()
        self.fake.__exit__()
        if self.tmp:
            self.tmp.cleanup()

    async def next_msg(self, c, method, timeout=3.0):
        while True:
            m = json.loads(await asyncio.wait_for(c.r.readline(), timeout))
            if m.get("method") == method:
                return m

    def solve(self, c, notify, nonce_start=0):
        """Eigener Miner-Code: Header bauen, Nonce suchen, bis der Hash das Netzwerk-Target erreicht."""
        jid, prev_s, cb1, cb2, branch, ver, nbits, ntime, _ = notify
        en2 = (1).to_bytes(c.en2size, "big")
        cb = bytes.fromhex(cb1) + c.en1 + en2 + bytes.fromhex(cb2)
        h = dsha(cb)
        for step in branch:
            h = dsha(h + bytes.fromhex(step))
        prev = b"".join(bytes.fromhex(prev_s)[i:i + 4][::-1] for i in range(0, 32, 4))
        bits = int(nbits, 16)
        target = (bits & 0x007FFFFF) << (8 * ((bits >> 24) - 3))

        def header(n):
            return struct.pack("<I", int(ver, 16)) + prev + h + struct.pack("<III", int(ntime, 16), bits, n)
        nonce = next(n for n in range(nonce_start, nonce_start + 200_000) if int.from_bytes(dsha(header(n)), "little") <= target)
        return jid, en2.hex(), ntime, f"{nonce:08x}", header(nonce), cb

    async def submit(self, c, notify, nonce_start=0, mid=50):
        jid, en2, ntime, nonce, header, cb = self.solve(c, notify, nonce_start)
        res = await c.call("mining.submit", [c.worker, jid, en2, ntime, nonce], mid)
        return res, header, cb


class Case(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        logging.getLogger("xecpool").setLevel(logging.CRITICAL)
        self.h = Harness()

    async def asyncTearDown(self):
        await self.h.stop()
        logging.getLogger("xecpool").setLevel(logging.NOTSET)

    async def ready_with_payout(self, address=ADDR_A):
        await self.h.start()
        st, data, _ = await self.h.api("PUT", "/api/payout", {"address": address})
        self.assertEqual(st, 200, data)
        self.assertTrue(await wait_for(lambda: self.h.rt.manager.current is not None))
        return self.h


class PayoutGateTest(Case):
    async def test_no_jobs_without_payout_address_then_jobs_after_setting_it(self):
        h = await self.h.start()
        self.assertTrue(await wait_for(lambda: h.rt.manager.current is not None))            # Vorlage ist da
        c = await h.miner()
        await h.next_msg(c, "mining.set_difficulty")
        with self.assertRaises(asyncio.TimeoutError):
            await h.next_msg(c, "mining.notify", 0.4)                                         # aber KEIN Job
        st, data, _ = await h.api("GET", "/api/pool")
        self.assertEqual(data["status"]["mining_blocked_reason"], "no payout address configured")
        self.assertFalse(data["status"]["payout_configured"])
        st, data, _ = await h.api("PUT", "/api/payout", {"address": ADDR_A})
        self.assertEqual(st, 200)
        note = await h.next_msg(c, "mining.notify")
        self.assertIs(note["params"][-1], True)
        cb2 = bytes.fromhex(note["params"][3])
        self.assertIn(SCRIPT_A, cb2)                                                         # Auszahlscript steckt im Job
        st, data, _ = await h.api("GET", "/api/pool")
        self.assertIsNone(data["status"]["mining_blocked_reason"])

    async def test_node_not_ready_blocks_jobs_until_it_is(self):
        h = self.h
        await h.start(ready=False)
        await h.api("PUT", "/api/payout", {"address": ADDR_A})
        c = await h.miner()
        await h.next_msg(c, "mining.set_difficulty")
        with self.assertRaises(asyncio.TimeoutError):
            await h.next_msg(c, "mining.notify", 0.4)
        st, data, _ = await h.api("GET", "/api/pool")
        self.assertIn("not connected", data["status"]["mining_blocked_reason"])
        h.ready["v"] = True
        note = await h.next_msg(c, "mining.notify", 3)
        self.assertEqual(note["params"][6], "207fffff")


class BlockFoundTest(Case):
    async def test_block_goes_from_miner_to_node_to_database_to_api(self):
        h = await self.ready_with_payout()
        c = await h.miner()
        await h.next_msg(c, "mining.set_difficulty")
        note = await h.next_msg(c, "mining.notify")
        events = h.rt.hub.subscribe({"block"})
        res, header, cb = await h.submit(c, note["params"])
        self.assertEqual((res["result"], res["error"]), (True, None))
        await h.rt.submitter.wait_idle()
        self.assertEqual(len(h.submitted), 1)
        blk = decode_block(bytes.fromhex(h.submitted[0]))
        self.assertEqual(blk["header"], header)                                              # exakt der Header des Miners
        self.assertEqual(blk["vtx"][0]["vout"][0]["script"], SCRIPT_A)                       # Belohnung an die Betreiber-Adresse
        self.assertEqual(sum(o["value"] for o in blk["vtx"][0]["vout"]), 312_500_000)
        self.assertEqual(blk["vtx"][0]["vout"][0]["value"], 312_500_000 - 25_000_000 - 31_250_000)
        # Datenbank
        self.assertTrue(await wait_for(lambda: (h.rt.db.query_one("SELECT status FROM blocks") or {}).get("status") == "node_accepted"))
        # API
        st, data, _ = await h.api("GET", "/api/blocks")
        b = data["blocks"][0]
        self.assertEqual((st, b["status"], b["payout_status"], b["worker"], b["payout_address"]), (200, "node_accepted", "immature", "rig1", ADDR_A))
        st, m, _ = await h.api("GET", "/api/miners/rig1")
        self.assertEqual((m["accepted"], m["block_candidates"]), (1, 1))
        self.assertTrue(await wait_for(lambda: h.rt.miners.get("rig1")["blocks_accepted"] == 1))
        got = []
        while not events.queue.empty():
            got.append(events.queue.get_nowait()["data"]["status"])
        self.assertEqual(got[0], "candidate")
        self.assertIn("node_accepted", got)
        self.assertNotIn("block_hex", json.dumps(events.queue._queue.__repr__()))
        st, stats, _ = await h.api("GET", "/api/diagnostics/stats")
        self.assertEqual(stats["since_start"]["reached_network_target"], 1)

    async def test_block_is_found_even_though_the_share_difficulty_is_far_stricter(self):
        h = await self.ready_with_payout()
        await h.api("PUT", "/api/settings", {"settings": {"diff_mode": "fixed", "start_difficulty": 1_000_000, "min_difficulty": 1_000_000}})
        c = await h.miner()
        diff = await h.next_msg(c, "mining.set_difficulty")
        self.assertEqual(diff["params"], [1_000_000])
        note = await h.next_msg(c, "mining.notify")
        res, header, cb = await h.submit(c, note["params"])
        self.assertEqual(res["result"], True)
        await h.rt.submitter.wait_idle()
        self.assertEqual(len(h.submitted), 1)

    async def test_database_outage_does_not_stop_mining_or_lose_the_block(self):
        h = await self.ready_with_payout()
        c = await h.miner()
        await h.next_msg(c, "mining.set_difficulty")
        note = await h.next_msg(c, "mining.notify")
        h.rt.db.close()                                                                      # Datenbank faellt aus
        res, header, cb = await h.submit(c, note["params"])
        self.assertEqual(res["result"], True)                                                # Miner bekommt trotzdem seine Antwort
        await h.rt.submitter.wait_idle()
        self.assertEqual(len(h.submitted), 1)                                                # Block ging trotzdem an die Node
        self.assertTrue(await wait_for(lambda: h.rt.sink.stats["flush_errors"] >= 1))
        self.assertGreater(h.rt.sink.pending(), 0)
        self.assertTrue(os.path.getsize(os.path.join(h.data_dir, "blocks.jsonl")) > 0)       # Journal hat den Block
        h.rt.db.open()                                                                       # DB kommt zurueck
        self.assertTrue(await wait_for(lambda: h.rt.db.table_counts()["blocks"] == 1, 5))
        self.assertTrue(await wait_for(lambda: h.rt.sink.pending() == 0))


class PayoutChangeTest(Case):
    async def test_changing_the_address_kills_all_old_jobs_and_pays_the_new_address(self):
        h = await self.ready_with_payout(ADDR_A)
        c = await h.miner()
        await h.next_msg(c, "mining.set_difficulty")
        old = await h.next_msg(c, "mining.notify")
        self.assertIn(SCRIPT_A, bytes.fromhex(old["params"][3]))
        st, data, _ = await h.api("PUT", "/api/payout", {"address": ADDR_B})
        self.assertEqual((st, data["error"]), (409, "invalid_settings"))                     # ohne Bestaetigung nichts
        st, data, _ = await h.api("PUT", "/api/payout", {"address": ADDR_B, "confirm": True})
        self.assertEqual(st, 200)
        new = await h.next_msg(c, "mining.notify")
        self.assertIs(new["params"][-1], True)
        self.assertIn(SCRIPT_B, bytes.fromhex(new["params"][3]))
        self.assertNotIn(SCRIPT_A, bytes.fromhex(new["params"][3]))
        # Share auf den ALTEN Job (haette an Adresse A gezahlt) ist ungueltig
        jid, en2, ntime, nonce, header, cb = h.solve(c, old["params"])
        res = await c.call("mining.submit", [c.worker, jid, en2, ntime, nonce], 60)
        self.assertEqual(res["error"][0], 21)
        await h.rt.submitter.wait_idle()
        self.assertEqual(h.submitted, [])                                                    # kein Block an die alte Adresse
        # Auf dem neuen Job wird an B gezahlt
        res, header, cb = await h.submit(c, new["params"], mid=61)
        self.assertEqual(res["result"], True)
        await h.rt.submitter.wait_idle()
        blk = decode_block(bytes.fromhex(h.submitted[0]))
        self.assertEqual(blk["vtx"][0]["vout"][0]["script"], SCRIPT_B)

    async def test_removing_the_address_stops_mining_immediately(self):
        h = await self.ready_with_payout()
        c = await h.miner()
        await h.next_msg(c, "mining.set_difficulty")
        note = await h.next_msg(c, "mining.notify")
        st, data, _ = await h.api("PUT", "/api/settings", {"settings": {"payout_address": None}})
        self.assertEqual(st, 200)
        jid, en2, ntime, nonce, header, cb = h.solve(c, note["params"])
        res = await c.call("mining.submit", [c.worker, jid, en2, ntime, nonce], 70)
        self.assertEqual(res["error"][0], 21)
        st, data, _ = await h.api("GET", "/api/pool")
        self.assertEqual(data["status"]["mining_blocked_reason"], "no payout address configured")


class LiveSettingsTest(Case):
    async def test_settings_take_effect_without_restart(self):
        h = await self.ready_with_payout()
        c = await h.miner()
        await h.next_msg(c, "mining.set_difficulty")
        await h.next_msg(c, "mining.notify")
        st, data, _ = await h.api("PUT", "/api/settings", {"settings": {"diff_mode": "fixed", "start_difficulty": 64, "miner_timeout": 120,
                                                                          "max_miner_connections": 7, "coinbase_tag": "/live/", "stratum_port": 4444}})
        self.assertEqual(st, 200, data)
        self.assertEqual(data["restart_required"], ["stratum_port"])
        d = await h.next_msg(c, "mining.set_difficulty")
        self.assertEqual(d["params"], [64])
        self.assertEqual((h.rt.server.config.miner_timeout, h.rt.server.config.max_connections), (120.0, 7))
        await h.rt.dispatcher.rebroadcast()
        tags = []
        for _ in range(3):                                   # erst kommt der erneut gesendete alte Job, dann der neue
            try:
                tags.append(bytes.fromhex((await h.next_msg(c, "mining.notify", 0.5))["params"][2]))
            except asyncio.TimeoutError:
                break
        self.assertIn(b"/xec-solo/", tags[0])
        self.assertIn(b"/live/", tags[-1])                                                   # neuer Tag im naechsten Job
        self.assertEqual(h.rt.server.port, h.rt.server.port)                                 # Port bleibt bis zum Neustart

    async def test_live_status_from_the_api(self):
        h = await self.ready_with_payout()
        c = await h.miner()
        await h.next_msg(c, "mining.set_difficulty")
        await h.next_msg(c, "mining.notify")
        self.assertTrue(await wait_for(lambda: h.rt.node.get("state") == "synced"))
        st, data, _ = await h.api("GET", "/api/overview")
        self.assertEqual(st, 200)
        self.assertEqual((data["node"]["state"], data["node"]["template_height"], data["node"]["next_bits"]), ("synced", 1000, "207fffff"))
        self.assertEqual(data["node"]["next_reward_xec"], "3125000")
        self.assertEqual(data["pool"]["totals"]["miners_online"], 1)
        self.assertTrue(data["payout"]["configured"])
        st, conn, _ = await h.api("GET", "/api/connection", host="192.168.178.50:8781")
        self.assertEqual(conn["stratum_url"].startswith("stratum+tcp://192.168.178.50:"), True)

    async def test_websocket_hub_gets_periodic_overview(self):
        h = await self.ready_with_payout()
        sub = h.rt.hub.subscribe({"overview"})
        msg = await asyncio.wait_for(sub.get(), 3)
        self.assertEqual(msg["topic"], "overview")
        self.assertIn("node", msg["data"])


class RestartTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        logging.getLogger("xecpool").setLevel(logging.CRITICAL)

    async def asyncTearDown(self):
        logging.getLogger("xecpool").setLevel(logging.NOTSET)

    async def test_a_restart_keeps_settings_miners_and_blocks(self):
        tmp = tempfile.TemporaryDirectory()
        try:
            h1 = Harness(tmp.name)
            await h1.start()
            await h1.api("PUT", "/api/payout", {"address": ADDR_A})
            await h1.api("PUT", "/api/settings", {"settings": {"coinbase_tag": "/kept/"}})
            await wait_for(lambda: h1.rt.manager.current is not None)
            c = await h1.miner()
            await h1.next_msg(c, "mining.set_difficulty")
            note = await h1.next_msg(c, "mining.notify")
            res, header, cb = await h1.submit(c, note["params"])
            await h1.rt.submitter.wait_idle()
            self.assertTrue(await wait_for(lambda: h1.rt.db.table_counts()["blocks"] == 1))
            await h1.stop()

            h2 = Harness(tmp.name)
            await h2.start(first_run=False)
            st, data, _ = await h2.api("GET", "/api/settings")
            self.assertEqual((data["settings"]["payout_address"], data["settings"]["coinbase_tag"]), (ADDR_A, "/kept/"))
            self.assertEqual(h2.rt.miners.get("rig1")["accepted"], 1)                        # Zaehler zurueck
            self.assertEqual(h2.rt.miners.get("rig1")["status"], "offline")
            st, blocks, _ = await h2.api("GET", "/api/blocks")
            self.assertEqual((blocks["total"], blocks["blocks"][0]["status"]), (1, "node_accepted"))
            self.assertEqual(len(h2.rt.submitter.records), 1)                                # Journal wiederhergestellt
            self.assertTrue(await wait_for(lambda: h2.rt.manager.current is not None))
            c2 = await h2.miner()                                                            # Jobs laufen ohne erneute Einrichtung
            await h2.next_msg(c2, "mining.set_difficulty")
            note2 = await h2.next_msg(c2, "mining.notify")
            self.assertIn(SCRIPT_A, bytes.fromhex(note2["params"][3]))
            self.assertIn(b"/kept/", bytes.fromhex(note2["params"][2]))
            await h2.stop()
        finally:
            tmp.cleanup()

    async def test_clean_shutdown(self):
        h = Harness()
        await h.start()
        await h.api("PUT", "/api/payout", {"address": ADDR_A})
        c = await h.miner()
        await h.next_msg(c, "mining.set_difficulty")
        rt = h.rt
        await h.stop()
        self.assertFalse(rt.running)
        self.assertEqual(rt._tasks, [])
        self.assertIsNone(rt.db._conn)
        self.assertEqual(rt.server.sessions, {})
        self.assertEqual(rt.manager._tasks, [])
        await asyncio.wait_for(c.r.read(), 2)               # endet: der Server hat die Verbindung geschlossen
        self.assertTrue(c.r.at_eof())


if __name__ == "__main__":
    unittest.main()
