"""Phase 14: Szenarien des Auftrags (Abschnitt 14) mit dem eigenstaendigen Testminer gegen den ECHTEN Pool (echter TCP-Server,
echte DB) und einen simulierten Core. Der Testminer importiert nichts aus dem Pool: Treffer sind eine Gegenprobe."""
import asyncio
import hashlib
import logging
import struct
import unittest

from block_decoder import decode_block
from fake_node import FakeRpcError
from gbt_fixture import gbt
from xecpool import testminer as tm
from test_blocks import plain_tx
from test_runtime import ADDR_A, Harness, RegState, dsha, wait_for


class BadTargetState(RegState):
    """Fehlerhafte Vorlage: das gelieferte target passt nicht zu nBits."""
    def template(self):
        t = gbt(height=self.height, prev=self.prev, txs=self.txs, longpollid=self.lpid(), bits="207fffff")
        t["target"] = "00000000ffff" + "0" * 52
        return t


class HardState(RegState):
    """Netzwerk-Target 2^240: der Testminer findet in Python noch Treffer, aber nicht jeder Hash ist einer."""
    def template(self):
        return gbt(height=self.height, prev=self.prev, txs=self.txs, longpollid=self.lpid(), bits="1f00ffff")


class Base(unittest.IsolatedAsyncioTestCase):
    state_class = RegState

    async def asyncSetUp(self):
        logging.getLogger("xecpool").setLevel(logging.CRITICAL)
        self.h = Harness()
        self.h.state = self.state_class()

    async def asyncTearDown(self):
        await self.h.stop()
        logging.getLogger("xecpool").setLevel(logging.NOTSET)

    async def ready(self, settings=None):
        await self.h.start()
        st, data, _ = await self.h.api("PUT", "/api/payout", {"address": ADDR_A})
        self.assertEqual(st, 200, data)
        if settings:
            st, data, _ = await self.h.api("PUT", "/api/settings", {"settings": settings})
            self.assertEqual(st, 200, data)
        self.assertTrue(await wait_for(lambda: self.h.rt.manager.current is not None))

    async def run_sc(self, name):
        return await tm.run_scenario("127.0.0.1", self.h.rt.server.port, f"{ADDR_A}.tm", name, timeout=15)

    async def block_status(self):
        await wait_for(lambda: self.h.rt.db.query("SELECT 1 FROM blocks"))          # Speicherung laeuft asynchron (EventSink)
        await asyncio.sleep(0.2)
        st, data, _ = await self.h.api("GET", "/api/blocks")
        return [(b["status"], b["rpc_code"]) for b in data["blocks"]]


class SoftTargetScenarios(Base):
    """Netzwerk-Target ca. 2^255 (Regtest-Minimum): jeder zweite Hash ist ein Block."""

    async def test_block_found_is_accepted_and_block_is_built_correctly(self):
        await self.ready()
        o = await self.run_sc("block")
        self.assertTrue(o.passed, o.observed)
        await self.h.rt.submitter.wait_idle()
        self.assertEqual(len(self.h.submitted), 1)
        raw = bytes.fromhex(self.h.submitted[0])
        self.assertEqual(raw[:80].hex(), o.detail["header"])                       # Header des Miners == Header im Block
        self.assertEqual(dsha(raw[:80])[::-1].hex(), o.detail["hash"])
        blk = decode_block(raw)                                                     # unabhaengiger Decoder (Core-Format)
        self.assertEqual(raw[-1:], b"\x00")
        self.assertIn(("node_accepted", None), await self.block_status())

    async def test_block_is_built_even_if_pool_difficulty_is_missed(self):
        """Ein Hash unter dem NETZWERK-Target ist ein Block, auch wenn er die Share-Difficulty verfehlt."""
        await self.ready()
        m = tm.TestMiner("127.0.0.1", self.h.rt.server.port, f"{ADDR_A}.tm", timeout=15)
        await m.connect()
        try:
            job = m.job
            shr = tm.share_target_for(m.difficulty)
            nonce, hdr, v = m.search(job, m.en2_bytes(11), lambda x: shr * 2 < x <= job.network_target)
            self.assertGreater(v, shr)                                                # Pool-Difficulty klar verfehlt
            resp = await m.submit(job.job_id, m.en2_bytes(11), job.ntime, nonce)
            self.assertTrue(m.accepted(resp), resp)
        finally:
            await m.close()
        await self.h.rt.submitter.wait_idle()
        self.assertEqual([x[:80].hex() for x in map(bytes.fromhex, self.h.submitted)], [hdr.hex()])

    async def test_low_difficulty_share_is_not_a_block(self):
        await self.ready()
        o = await self.run_sc("low-difficulty")
        self.assertTrue(o.passed, o.observed)
        self.assertEqual(self.h.submitted, [])

    async def test_invalid_nonce(self):
        await self.ready()
        o = await self.run_sc("bad-nonce")
        self.assertTrue(o.passed, o.observed + str(o.detail))
        self.assertEqual(self.h.submitted, [])

    async def test_tampered_merkle_is_never_accepted_nor_submitted(self):
        await self.ready()
        o = await self.run_sc("tampered-merkle")
        self.assertTrue(o.passed, o.observed)
        self.assertEqual(self.h.submitted, [])

    async def test_tampered_coinbase_is_never_accepted_nor_submitted(self):
        await self.ready()
        o = await self.run_sc("tampered-coinbase")
        self.assertTrue(o.passed, o.observed)
        self.assertEqual(self.h.submitted, [])

    async def test_duplicate(self):
        await self.ready()
        o = await self.run_sc("duplicate")
        self.assertTrue(o.passed, o.observed)
        await self.h.rt.submitter.wait_idle()
        self.assertEqual(len(self.h.submitted), 1)                                   # derselbe Block nur einmal eingereicht

    async def test_unknown_job_bad_extranonce_unauthorized(self):
        await self.ready()
        for name in ("unknown-job", "bad-extranonce2", "unauthorized"):
            o = await self.run_sc(name)
            self.assertTrue(o.passed, f"{name}: {o.observed}")
        self.assertEqual(self.h.submitted, [])

    async def test_stale_job_after_new_block(self):
        await self.ready()
        task = asyncio.create_task(tm.run_scenario("127.0.0.1", self.h.rt.server.port, f"{ADDR_A}.tm", "stale", timeout=15))
        await asyncio.sleep(0.5)
        self.h.state.bump(height=1001, prev="33" * 32)                                                     # neue Kettenspitze -> neuer Job mit clean_jobs
        o = await asyncio.wait_for(task, 20)
        self.assertTrue(o.passed, o.observed)
        self.assertEqual(self.h.submitted, [])

    async def test_node_rejects_block_with_minus_100(self):
        """Pool-Share ist gueltig, die Node lehnt den Block mit -100 ab: Status 'rejected' mit Code, nie 'accepted'."""
        def reject(_p):
            raise FakeRpcError(-100, "Block failed CheckBlock() function.")
        self.h.fake.handlers.setdefault("submitblock", None)
        await self.h.start()
        self.h.fake.handlers["submitblock"] = reject
        await self.h.api("PUT", "/api/payout", {"address": ADDR_A})
        self.assertTrue(await wait_for(lambda: self.h.rt.manager.current is not None))
        o = await self.run_sc("block")
        self.assertTrue(o.passed, o.observed)                                         # der Share selbst ist gueltig
        await self.h.rt.submitter.wait_idle()
        self.assertTrue(await wait_for(lambda: any(s == "rejected" for s, _ in self._sync_statuses())))
        st = await self.block_status()
        self.assertTrue(all(s == "rejected" for s, _ in st), st)
        self.assertEqual(st[0][1], -100)
        st2, pool, _ = await self.h.api("GET", "/api/pool")
        self.assertEqual(pool["totals"]["blocks_accepted"], 0)

    def _sync_statuses(self):
        return [(r["status"], r["rpc_code"]) for r in self.h.rt.db.query("SELECT status, rpc_code FROM blocks")]

    async def test_invalid_template_issues_no_jobs(self):
        self.h.state = BadTargetState()
        await self.h.start()
        await self.h.api("PUT", "/api/payout", {"address": ADDR_A})
        await asyncio.sleep(0.5)
        st, pool, _ = await self.h.api("GET", "/api/pool")
        self.assertIsNone(pool["status"]["template"])
        m = tm.TestMiner("127.0.0.1", self.h.rt.server.port, f"{ADDR_A}.tm", timeout=1.0)
        with self.assertRaises(tm.MinerError):
            await m.connect()                                                          # kein mining.notify
        await m.close()


class TxState(RegState):
    def template(self):
        return gbt(height=self.height, prev=self.prev, longpollid=self.lpid(), bits="207fffff",
                   transactions=[plain_tx(1), plain_tx(2), plain_tx(3)])


class TxScenarios(Base):
    """Vorlage mit drei echten Transaktionen: der Merkle-Zweig ist nicht leer, ein Fehler dort faellt sonst nicht auf."""
    state_class = TxState

    async def test_block_with_transactions_has_correct_merkle_root(self):
        await self.ready()
        o = await self.run_sc("block")
        self.assertTrue(o.passed, o.observed)
        await self.h.rt.submitter.wait_idle()
        raw = bytes.fromhex(self.h.submitted[0])
        blk = decode_block(raw)
        self.assertEqual(len(blk["vtx"]), 4)                                        # Coinbase + 3
        from block_decoder import txids
        ids = txids(blk)
        level = ids
        while len(level) > 1:
            if len(level) % 2:
                level = level + [level[-1]]
            level = [dsha(level[i] + level[i + 1]) for i in range(0, len(level), 2)]
        self.assertEqual(blk["merkle"], level[0])                                   # Wurzel im Header == Wurzel aus den Transaktionen
        self.assertEqual(raw[:80].hex(), o.detail["header"])                        # der Testminer kam mit seinem eigenen Zweig zum selben Header

    async def test_tampered_merkle_branch_is_rejected(self):
        await self.ready()
        o = await self.run_sc("tampered-merkle")
        self.assertTrue(o.passed, o.observed)
        self.assertEqual(self.h.submitted, [])


class HardTargetScenarios(Base):
    """Netzwerk-Target 2^240, Share-Target 16-mal weicher: Share und Block sind klar getrennt."""
    state_class = HardState

    async def ready_easy_shares(self):
        await self.ready({"diff_mode": "fixed", "min_difficulty": 1e-9, "start_difficulty": 1e-6})

    async def test_share_reaching_only_share_target_is_accepted_but_no_block(self):
        await self.ready_easy_shares()
        o = await self.run_sc("share")
        self.assertTrue(o.passed, o.observed)
        self.assertGreater(int(o.detail["hash"], 16), int(o.detail["network_target"], 16))
        await self.h.rt.submitter.wait_idle()
        self.assertEqual(self.h.submitted, [])                                        # gueltiger Share != Block
        st, d, _ = await self.h.api("GET", "/api/diagnostics/stats")
        self.h.rt.sink.flush()
        # akzeptierte Shares werden standardmaessig nicht gespeichert: der Zaehler seit Start kommt vom Pruefer
        self.assertEqual((d["since_start"]["accepted"], d["since_start"]["reached_network_target"], d["stored"]["block_candidates"]), (1, 0, 0))

    async def test_share_reaching_network_target_becomes_block(self):
        await self.ready_easy_shares()
        o = await self.run_sc("block")
        self.assertTrue(o.passed, o.observed)
        self.assertLessEqual(int(o.detail["hash"], 16), int(o.detail["network_target"], 16))
        await self.h.rt.submitter.wait_idle()
        self.assertEqual(len(self.h.submitted), 1)
        await asyncio.sleep(0.2)
        self.h.rt.sink.flush()
        st, d, _ = await self.h.api("GET", "/api/diagnostics/stats")
        self.assertEqual((d["stored"]["block_candidates"], d["stored"]["reached_network_target"]), (1, 1))

    async def test_share_just_above_network_target_is_not_a_block(self):
        """Grenzfall: Hash direkt ueber dem Netzwerk-Target (aber unter dem Share-Target) darf keinen Block ausloesen."""
        await self.ready_easy_shares()
        m = tm.TestMiner("127.0.0.1", self.h.rt.server.port, f"{ADDR_A}.tm", timeout=15)
        await m.connect()
        try:
            job = m.job
            net = job.network_target
            best = None
            for i in range(1, 40):
                en2 = m.en2_bytes(i)
                nonce, hdr, v = m.search(job, en2, lambda x: net < x <= net * 2, limit=1_500_000)
                best = (en2, nonce, v)
                break
            resp = await m.submit(job.job_id, best[0], job.ntime, best[1])
            self.assertTrue(m.accepted(resp))
        finally:
            await m.close()
        await self.h.rt.submitter.wait_idle()
        self.assertEqual(self.h.submitted, [])


class ReferenceDataTest(unittest.TestCase):
    """Bekannte Core-Daten: Der Testminer-Rechenweg (eigener Code) muss die Genesis-Hashes des Cores ergeben."""

    MERKLE = "3c2d8f85fab4d17aac558cc648a1a58acff0de6deb890c29985690052c5993c2"

    def check(self, ntime, nonce, bits, expected):
        job = tm.Job("g", "00" * 32, "", "", [], 1, bits, ntime, True)
        merkle = bytes.fromhex(self.MERKLE)[::-1]
        hdr = tm.TestMiner.header(job, merkle, nonce)
        self.assertEqual(len(hdr), 80)
        self.assertEqual(tm.sha256d(hdr)[::-1].hex(), expected)
        self.assertLessEqual(tm.TestMiner.hash_value(hdr), tm.compact_to_target(bits))

    def test_mainnet_genesis(self):
        self.check(1345084287, 2179302059, 0x1D00FFFF, "0000000032fe677166d54963b62a4677d8957e87c508eaa4fd7eb1c880cd27e3")

    def test_testnet_genesis(self):
        self.check(1345090000, 122894938, 0x1D0FFFFF, "00000001f757bb737f6596503e17cd17b0658ce630cc727c0cca81aec47c9f06")

    def test_compact_known_values(self):
        self.assertEqual(tm.compact_to_target(0x1D00FFFF), 0xFFFF << 208)
        self.assertEqual(tm.compact_to_target(0x20123456), 0x123456 << (8 * 29))
        self.assertEqual(tm.compact_to_target(0x207FFFFF), 0x7FFFFF << (8 * 29))
        self.assertEqual(tm.share_target_for(1.0), tm.DIFF1)


if __name__ == "__main__":
    unittest.main()
