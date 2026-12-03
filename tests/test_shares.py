import asyncio
import hashlib
import json
import struct
import unittest

from gbt_fixture import gbt
from xecpool import protocol as P
from xecpool.address import decode_address
from xecpool.job_factory import CoinbaseJobFactory
from xecpool.jobs import JobRegistry
from xecpool.session import Session
from xecpool.shares import ShareValidator, share_target
from xecpool.stratum_server import StratumConfig, StratumServer, SubmitParams
from xecpool.template import parse_template
from test_address import cashaddr

HASH160 = bytes(range(20))
EN1 = bytes.fromhex("0a0b0c0d")


def dsha(b):
    return hashlib.sha256(hashlib.sha256(b).digest()).digest()


def naive_merkle(level):
    """Eigene, bewusst simple Referenz (nicht xecpool.merkle)."""
    level = list(level)
    while len(level) > 1:
        if len(level) % 2:
            level.append(level[-1])
        level = [dsha(level[i] + level[i + 1]) for i in range(0, len(level), 2)]
    return level[0]


def indep_header(job, en1, en2, ntime, nonce, version=None):
    cb = job.coinb1 + en1 + en2 + job.coinb2
    ids = [dsha(cb)] + [bytes.fromhex(t.txid)[::-1] for t in job.template.transactions]
    return (struct.pack("<i", job.version if version is None else version)
            + bytes.fromhex(job.template.prev_hash)[::-1] + naive_merkle(ids)
            + struct.pack("<III", ntime, job.template.bits, nonce))


def indep_value(header):
    return int.from_bytes(dsha(header), "little")


def find_nonce(job, en2, ntime, predicate, version=None, start=0, limit=200_000):
    for nonce in range(start, start + limit):
        v = indep_value(indep_header(job, EN1, en2, ntime, nonce, version))
        if predicate(v):
            return nonce
    raise AssertionError("no nonce found")


def env(bits="207fffff", difficulty=1e-10, txs=(), **vkw):
    t = parse_template(gbt(bits=bits, txs=txs))
    job = CoinbaseJobFactory(decode_address(cashaddr("p2pkh", HASH160), "main")).build(t, "job00001", True, 1_700_000_000)
    reg = JobRegistry()
    reg.add(job)
    sess = Session("s1", "10.0.0.5", 5555, EN1, None, difficulty=difficulty)
    shares, blocks = [], []
    v = ShareValidator(reg, on_share=shares.append, on_block=blocks.append, **vkw)
    return v, job, sess, reg, shares, blocks


def submit(job, nonce, en2=b"\x00\x00\x00\x01", ntime=None, version_bits=None, job_id=None):
    return SubmitParams("rig1", job_id or job.job_id, en2, job.ntime if ntime is None else ntime, nonce, version_bits)


class CreditedDifficultyTest(unittest.IsolatedAsyncioTestCase):
    """Grundlage der Hashrate-Schaetzung: Difficulty, deren Ziel der Hash wirklich erreicht hat."""

    async def test_credit_is_current_difficulty_for_normal_share(self):
        v, job, sess, reg, shares, blocks = env(bits="1d00ffff", difficulty=1e-10)
        await v.handle_submit(sess, submit(job, 3))
        self.assertEqual(shares[0].credited_difficulty, 1e-10)

    async def test_rejected_share_has_no_credit(self):
        v, job, sess, reg, shares, blocks = env(bits="1d00ffff", difficulty=1e6)
        await v.handle_submit(sess, submit(job, 3))
        self.assertIsNone(shares[0].credited_difficulty)

    async def test_share_under_old_difficulty_in_grace_is_credited_with_the_old_value(self):
        clock = {"t": 1000.0}
        v, job, sess, reg, shares, blocks = env(bits="1d00ffff", difficulty=1e6, difficulty_grace=30.0,
                                                clock=lambda: clock["t"])
        sess.prev_difficulty, sess.difficulty_changed_at = 1e-10, 995.0
        await v.handle_submit(sess, submit(job, 1))
        self.assertEqual((shares[0].status, shares[0].credited_difficulty), ("accepted", 1e-10))

    async def test_block_that_misses_the_share_target_is_not_credited(self):
        v, job, sess, reg, shares, blocks = env(bits="207fffff", difficulty=1e9)
        st = share_target(1e9)
        en2 = b"\x00\x00\x00\x09"
        nonce = find_nonce(job, en2, job.ntime, lambda x: st < x <= job.template.target)
        await v.handle_submit(sess, submit(job, nonce, en2))
        self.assertEqual(shares[0].status, "block_candidate")
        self.assertIsNone(shares[0].credited_difficulty)


class ShareProbabilityTest(unittest.TestCase):
    def test_share_target_probability_is_two_pow_minus_32_over_difficulty(self):
        """Warum Tests 1e-10 als 'akzeptiert jeden Hash' nutzen: P(hash <= Ziel) = Ziel / 2^256."""
        for diff in (1.0, 1024.0, 1e6):
            p = share_target(diff) / 2**256
            self.assertAlmostEqual(p * diff / 2**-32, 1.0, delta=0.001)
        self.assertEqual(share_target(1e-10), 2**256 - 1)      # gedeckelt: jeder Hash erfuellt es
        self.assertLess(share_target(1e-6) / 2**256, 0.001)     # 1e-6 akzeptiert NICHT jeden Hash


class ShareOutcomeTest(unittest.IsolatedAsyncioTestCase):
    async def test_valid_share_is_not_a_block(self):
        v, job, sess, reg, shares, blocks = env(bits="1d00ffff", difficulty=1e-10)
        r = await v.handle_submit(sess, submit(job, 12345))
        self.assertTrue(r.accepted)
        self.assertEqual(blocks, [])
        rec = shares[0]
        self.assertEqual((rec.status, rec.reason, rec.meets_share_target, rec.meets_network_target),
                         ("accepted", "share-ok", True, False))
        self.assertEqual(v.stats.accepted, 1)
        self.assertEqual(v.stats.reached_network_target, 0)

    async def test_block_candidate_detected_and_reconstruction_is_exact(self):
        v, job, sess, reg, shares, blocks = env(bits="207fffff", difficulty=1e-10, txs=(1, 2, 3))
        en2 = b"\x00\x00\x00\x07"
        nonce = find_nonce(job, en2, job.ntime, lambda x: x <= job.template.target)
        r = await v.handle_submit(sess, submit(job, nonce, en2))
        self.assertTrue(r.accepted)
        self.assertEqual(len(blocks), 1)
        header = indep_header(job, EN1, en2, job.ntime, nonce)
        cand = blocks[0]
        self.assertEqual(cand.header, header)                                   # Byte fuer Byte identisch
        self.assertEqual(cand.hash, dsha(header)[::-1].hex())
        self.assertEqual(shares[0].header_hex, header.hex())
        self.assertLessEqual(int.from_bytes(cand.hash_digest, "little"), job.template.target)
        self.assertEqual((shares[0].status, shares[0].meets_network_target), ("block_candidate", True))
        self.assertEqual(v.stats.reached_network_target, 1)

    async def test_block_is_found_even_if_share_difficulty_is_stricter(self):
        """Kernprinzip: Blockfund haengt nicht an der Pool-Difficulty."""
        v, job, sess, reg, shares, blocks = env(bits="207fffff", difficulty=1e9)
        st = share_target(1e9)
        self.assertLess(st, job.template.target)                                # Share-Target strenger als Netzwerk
        en2 = b"\x00\x00\x00\x09"
        nonce = find_nonce(job, en2, job.ntime, lambda x: st < x <= job.template.target)
        r = await v.handle_submit(sess, submit(job, nonce, en2))
        self.assertTrue(r.accepted)
        self.assertEqual(len(blocks), 1)
        self.assertEqual((shares[0].meets_share_target, shares[0].meets_network_target), (False, True))

    async def test_low_difficulty_rejected(self):
        v, job, sess, reg, shares, blocks = env(bits="1d00ffff", difficulty=1e6)
        r = await v.handle_submit(sess, submit(job, 1))
        self.assertEqual((r.accepted, r.code, r.message), (False, P.ERR_LOW_DIFFICULTY, "Low difficulty share"))
        self.assertEqual((shares[0].status, shares[0].reason), ("rejected", "low-difficulty"))
        self.assertEqual(blocks, [])

    async def test_hash_between_network_and_share_target_is_plain_share(self):
        """Share-Target leichter als Netzwerk-Target: Hash dazwischen ist Share, aber kein Block."""
        v, job, sess, reg, shares, blocks = env(bits="20123456", difficulty=1e-9)
        st = share_target(1e-9)
        self.assertGreater(st, job.template.target)
        en2 = b"\x00\x00\x00\x02"
        nonce = find_nonce(job, en2, job.ntime, lambda x: job.template.target < x <= st)
        r = await v.handle_submit(sess, submit(job, nonce, en2))
        self.assertTrue(r.accepted)
        self.assertEqual(blocks, [])
        self.assertEqual((shares[0].status, shares[0].meets_share_target, shares[0].meets_network_target),
                         ("accepted", True, False))

    async def test_transactions_change_the_merkle_root(self):
        v1, job1, s1, *_ = env(bits="1d00ffff", txs=())
        v2, job2, s2, *_ = env(bits="1d00ffff", txs=(1, 2))
        h1 = indep_header(job1, EN1, b"\x00" * 4, job1.ntime, 5)
        h2 = indep_header(job2, EN1, b"\x00" * 4, job2.ntime, 5)
        self.assertNotEqual(h1[36:68], h2[36:68])


class JobAndTimeTest(unittest.IsolatedAsyncioTestCase):
    async def test_unknown_job(self):
        v, job, sess, reg, shares, blocks = env()
        r = await v.handle_submit(sess, submit(job, 1, job_id="deadbeef"))
        self.assertEqual((r.accepted, r.code), (False, P.ERR_JOB_NOT_FOUND))
        self.assertEqual(shares[0].reason, "unknown-job")
        self.assertEqual(v.stats.rejected, 1)

    async def test_stale_job_after_new_block(self):
        v, job, sess, reg, shares, blocks = env()
        new = CoinbaseJobFactory(decode_address(cashaddr("p2pkh", HASH160), "main")).build(
            parse_template(gbt(prev="22" * 32, height=1001)), "job00002", True, 1_700_000_100)
        reg.add(new)
        r = await v.handle_submit(sess, submit(job, 1))
        self.assertEqual((r.accepted, r.code), (False, P.ERR_JOB_NOT_FOUND))
        self.assertEqual((shares[0].status, shares[0].reason), ("stale", "stale-job"))
        self.assertEqual((v.stats.stale, v.stats.rejected), (1, 0))
        self.assertEqual(blocks, [])
        ok = await v.handle_submit(sess, submit(new, 1))
        self.assertTrue(ok.accepted)

    async def test_non_clean_update_keeps_old_job_valid(self):
        v, job, sess, reg, shares, blocks = env()
        upd = CoinbaseJobFactory(decode_address(cashaddr("p2pkh", HASH160), "main")).build(
            parse_template(gbt(txs=(1,))), "job00003", False, 1_700_000_030)
        reg.add(upd)
        self.assertTrue((await v.handle_submit(sess, submit(job, 1))).accepted)

    async def test_ntime_window(self):
        v, job, sess, reg, shares, blocks = env(max_ntime_roll=600)
        for ntime, ok in ((job.ntime, True), (job.ntime + 600, True), (job.ntime - 1, False), (job.ntime + 601, False)):
            r = await v.handle_submit(sess, submit(job, ntime & 0xFFFF, ntime=ntime))
            self.assertEqual(r.accepted, ok, ntime)
            if not ok:
                self.assertEqual(r.code, P.ERR_OTHER)
        self.assertEqual(sum(1 for s in shares if s.reason == "ntime-out-of-range"), 2)


class DuplicateTest(unittest.IsolatedAsyncioTestCase):
    async def test_duplicate_rejected_other_nonce_ok(self):
        v, job, sess, reg, shares, blocks = env()
        self.assertTrue((await v.handle_submit(sess, submit(job, 7))).accepted)
        dup = await v.handle_submit(sess, submit(job, 7))
        self.assertEqual((dup.accepted, dup.code), (False, P.ERR_DUPLICATE))
        self.assertTrue((await v.handle_submit(sess, submit(job, 8))).accepted)
        self.assertTrue((await v.handle_submit(sess, submit(job, 7, en2=b"\x00\x00\x00\x02"))).accepted)
        self.assertEqual(v.stats.duplicate, 1)

    async def test_duplicate_block_candidate_is_not_submitted_twice(self):
        v, job, sess, reg, shares, blocks = env(bits="207fffff")
        en2 = b"\x00\x00\x00\x05"
        nonce = find_nonce(job, en2, job.ntime, lambda x: x <= job.template.target)
        await v.handle_submit(sess, submit(job, nonce, en2))
        again = await v.handle_submit(sess, submit(job, nonce, en2))
        self.assertEqual(again.code, P.ERR_DUPLICATE)
        self.assertEqual(len(blocks), 1)

    async def test_tracking_is_bounded_and_per_session(self):
        v, job, sess, reg, shares, blocks = env(max_tracked_shares=3)
        for n in range(5):
            await v.handle_submit(sess, submit(job, n))
        self.assertLessEqual(len(v._seen["s1"]), 3)
        v.forget_session("s1")
        self.assertNotIn("s1", v._seen)
        other = Session("s2", "10.0.0.6", 1, bytes.fromhex("01020304"), None, difficulty=1e-10)
        self.assertTrue((await v.handle_submit(other, submit(job, 0))).accepted)


class VersionRollingTest(unittest.IsolatedAsyncioTestCase):
    async def test_rolled_version_is_used_in_header(self):
        v, job, sess, reg, shares, blocks = env(bits="207fffff")
        sess.version_mask = 0x1FFFE000
        en2 = b"\x00\x00\x00\x03"
        rolled = 0x3FFFE000
        nonce = find_nonce(job, en2, job.ntime, lambda x: x <= job.template.target, version=rolled)
        r = await v.handle_submit(sess, submit(job, nonce, en2, version_bits=0x1FFFE000))
        self.assertTrue(r.accepted)
        self.assertEqual(blocks[0].header, indep_header(job, EN1, en2, job.ntime, nonce, rolled))
        self.assertEqual(shares[0].version, rolled)

    async def test_version_bits_outside_mask_cannot_change_version(self):
        v, job, sess, reg, shares, blocks = env()
        sess.version_mask = 0x1FFFE000
        await v.handle_submit(sess, submit(job, 1, version_bits=0xFFFFFFFF))
        self.assertEqual(shares[0].version, 0x3FFFE000)    # Bits 0-12 und 29-31 bleiben die des Jobs (0x20000000)

    async def test_no_mask_ignores_bits(self):
        v, job, sess, reg, shares, blocks = env()
        await v.handle_submit(sess, submit(job, 1, version_bits=0x2000))
        self.assertEqual(shares[0].version, 0x20000000)


class DifficultyGraceTest(unittest.IsolatedAsyncioTestCase):
    async def test_old_difficulty_accepted_only_within_grace(self):
        clock = {"t": 1000.0}
        v, job, sess, reg, shares, blocks = env(bits="1d00ffff", difficulty=1e6, difficulty_grace=30.0,
                                                clock=lambda: clock["t"])
        sess.prev_difficulty, sess.difficulty_changed_at = 1e-10, 995.0
        r = await v.handle_submit(sess, submit(job, 1))
        self.assertTrue(r.accepted)                       # innerhalb der Karenz gilt noch die alte Difficulty
        clock["t"] = 1100.0
        r = await v.handle_submit(sess, submit(job, 2))
        self.assertEqual(r.code, P.ERR_LOW_DIFFICULTY)    # danach nur noch die neue


class CallbackTest(unittest.IsolatedAsyncioTestCase):
    async def test_failing_block_handler_does_not_reject_share_and_is_logged(self):
        v, job, sess, reg, shares, blocks = env(bits="207fffff")

        def boom(cand):
            raise RuntimeError("submit failed")
        v.on_block = boom
        en2 = b"\x00\x00\x00\x04"
        nonce = find_nonce(job, en2, job.ntime, lambda x: x <= job.template.target)
        with self.assertLogs("xecpool.shares", level="ERROR") as logs:
            r = await v.handle_submit(sess, submit(job, nonce, en2))
        self.assertTrue(r.accepted)
        self.assertTrue(any("block handler failed" in m for m in logs.output))

    async def test_missing_block_handler_is_loud(self):
        v, job, sess, reg, shares, blocks = env(bits="207fffff")
        v.on_block = None
        en2 = b"\x00\x00\x00\x06"
        nonce = find_nonce(job, en2, job.ntime, lambda x: x <= job.template.target)
        with self.assertLogs("xecpool.shares", level="ERROR") as logs:
            r = await v.handle_submit(sess, submit(job, nonce, en2))
        self.assertTrue(r.accepted)
        self.assertTrue(any("NO handler" in m for m in logs.output))
        self.assertEqual(v.stats.block_candidates_unhandled, 1)

    async def test_failing_share_callback_does_not_break_validation(self):
        v, job, sess, reg, shares, blocks = env()

        def boom(rec):
            raise RuntimeError("x")
        v.on_share = boom
        with self.assertLogs("xecpool.shares", level="ERROR"):
            r = await v.handle_submit(sess, submit(job, 1))
        self.assertTrue(r.accepted)

    async def test_record_contains_all_required_diagnostic_fields(self):
        v, job, sess, reg, shares, blocks = env(bits="1d00ffff", difficulty=1e-10)
        await v.handle_submit(sess, submit(job, 99))
        d = shares[0].to_dict()
        json.dumps(d)
        for key in ("session", "ip", "worker", "job_id", "difficulty", "nonce", "extranonce1", "extranonce2", "ntime",
                    "header_hex", "hash", "share_target", "network_target", "meets_share_target",
                    "meets_network_target", "status", "reason", "height", "template_id"):
            self.assertIn(key, d)
        self.assertEqual(len(d["header_hex"]), 160)
        self.assertEqual(d["network_target"], job.template.target_hex)
        self.assertEqual(d["hash"], dsha(indep_header(job, EN1, b"\x00\x00\x00\x01", job.ntime, 99))[::-1].hex())

    async def test_stats_by_reason(self):
        v, job, sess, reg, shares, blocks = env(bits="1d00ffff", difficulty=1e-10)
        await v.handle_submit(sess, submit(job, 1))
        await v.handle_submit(sess, submit(job, 1))
        await v.handle_submit(sess, submit(job, 2, job_id="nope"))
        s = v.stats.as_dict()
        self.assertEqual((s["checked"], s["accepted"], s["duplicate"], s["rejected"]), (3, 1, 1, 1))
        self.assertEqual(s["reasons"]["duplicate-share"], 1)


class Client:
    def __init__(self, r, w):
        self.r, self.w = r, w

    async def call(self, method, params, mid):
        self.w.write((json.dumps({"id": mid, "method": method, "params": params}) + "\n").encode())
        await self.w.drain()
        while True:
            m = json.loads(await asyncio.wait_for(self.r.readline(), 3))
            if m.get("id") == mid and "method" not in m:
                return m

    async def next_notification(self, method):
        while True:
            m = json.loads(await asyncio.wait_for(self.r.readline(), 3))
            if m.get("method") == method:
                return m


class EndToEndTest(unittest.IsolatedAsyncioTestCase):
    """Echter TCP-Weg. Der 'Miner' rechnet nach Stratum-Konventionen mit eigenem Code (hashlib/struct)."""

    async def run_case(self, bits, difficulty, expect):
        t = parse_template(gbt(bits=bits, txs=(1, 2)))
        factory = CoinbaseJobFactory(decode_address(cashaddr("p2pkh", HASH160), "main"))
        reg = JobRegistry()
        job = factory.build(t, "00000abc", True, 1_700_000_000)
        reg.add(job)
        blocks = []
        validator = ShareValidator(reg, on_block=blocks.append)
        server = StratumServer(StratumConfig(host="127.0.0.1", port=0, initial_difficulty=difficulty),
                               registry=reg, share_handler=validator)
        await server.start()
        r, w = await asyncio.open_connection("127.0.0.1", server.port)
        c = Client(r, w)
        try:
            await c.call("mining.configure", [["version-rolling"], {"version-rolling.mask": "ffffffff"}], 1)
            sub = await c.call("mining.subscribe", ["e2e/1.0"], 2)
            en1, en2size = bytes.fromhex(sub["result"][1]), sub["result"][2]
            await c.call("mining.authorize", ["Paddr.rig1", "x"], 3)
            notify = (await c.next_notification("mining.notify"))["params"]
            jid, prev_s, cb1, cb2, branch, ver, nbits, ntime, _clean = notify

            # --- Miner-Seite (eigener Code) ---
            en2 = bytes.fromhex("000000aa")
            self.assertEqual(len(en2), en2size)
            cb = bytes.fromhex(cb1) + en1 + en2 + bytes.fromhex(cb2)
            h = dsha(cb)
            for step in branch:
                h = dsha(h + bytes.fromhex(step))
            prev_hdr = b"".join(bytes.fromhex(prev_s)[i:i + 4][::-1] for i in range(0, 32, 4))   # Woerter zurueckdrehen
            ver_i, bits_i, nt_i = int(ver, 16), int(nbits, 16), int(ntime, 16)

            def value(nonce):
                hdr = struct.pack("<I", ver_i) + prev_hdr + h + struct.pack("<III", nt_i, bits_i, nonce)
                return hdr, int.from_bytes(dsha(hdr), "little")

            net, shr = t.target, share_target(difficulty)
            pred = {"block": lambda x: x <= net, "accept": lambda x: net < x <= shr,
                    "reject": lambda x: x > shr}[expect]
            nonce = next(n for n in range(500_000) if pred(value(n)[1]))
            hdr, _ = value(nonce)
            res = await c.call("mining.submit", ["Paddr.rig1", jid, en2.hex(), ntime, f"{nonce:08x}"], 4)
            return res, blocks, hdr
        finally:
            w.close()
            await server.stop()

    async def test_session_state_is_released_on_disconnect(self):
        reg = JobRegistry()
        t = parse_template(gbt(bits="207fffff"))
        job = CoinbaseJobFactory(decode_address(cashaddr("p2pkh", HASH160), "main")).build(t, "00000abc", True, 1_700_000_000)
        reg.add(job)
        validator = ShareValidator(reg)
        server = StratumServer(StratumConfig(host="127.0.0.1", port=0, initial_difficulty=1e-10), registry=reg,
                               share_handler=validator)
        await server.start()
        r, w = await asyncio.open_connection("127.0.0.1", server.port)
        c = Client(r, w)
        await c.call("mining.subscribe", [], 1)
        await c.call("mining.authorize", ["Paddr.rig1", "x"], 2)
        await c.call("mining.submit", ["Paddr.rig1", "00000abc", "00000001", f"{job.ntime:08x}", "00000001"], 3)
        self.assertEqual(len(validator._seen), 1)
        w.close()
        for _ in range(100):
            if not validator._seen:
                break
            await asyncio.sleep(0.02)
        await server.stop()
        self.assertEqual(validator._seen, {})

    async def test_block_found_through_tcp(self):
        res, blocks, hdr = await self.run_case("207fffff", 1e9, "block")
        self.assertEqual((res["result"], res["error"]), (True, None))
        self.assertEqual(len(blocks), 1)
        self.assertEqual(blocks[0].header, hdr)                    # Server rekonstruiert exakt den Miner-Header
        self.assertEqual(blocks[0].hash, dsha(hdr)[::-1].hex())

    async def test_plain_share_through_tcp(self):
        res, blocks, _ = await self.run_case("20123456", 1e-9, "accept")
        self.assertEqual((res["result"], res["error"]), (True, None))
        self.assertEqual(blocks, [])

    async def test_low_difficulty_through_tcp(self):
        res, blocks, _ = await self.run_case("1d00ffff", 1e6, "reject")
        self.assertEqual(res["error"][0], P.ERR_LOW_DIFFICULTY)
        self.assertEqual(blocks, [])


if __name__ == "__main__":
    unittest.main()
