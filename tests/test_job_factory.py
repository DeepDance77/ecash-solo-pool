import asyncio
import os
import unittest

from gbt_fixture import MINERFUND_MIN, MINERFUND_SCRIPT, PREV_A, STAKING_MIN, STAKING_SCRIPT, gbt
from xecpool import coinbase as C
from xecpool.address import decode_address
from xecpool.job_factory import CoinbaseJobFactory
from xecpool.jobs import JobDispatcher
from xecpool.merkle import display_to_internal, merkle_root, root_from_branch
from xecpool.protocol import prevhash_to_stratum
from xecpool.template import parse_template
from test_address import cashaddr
from tx_decoder import decode_tx

HASH = bytes(range(20))
ADDR = cashaddr("p2pkh", HASH)
EN1, EN2 = bytes.fromhex("aabbccdd"), bytes.fromhex("00000007")


def factory(**kw):
    return CoinbaseJobFactory(decode_address(ADDR, "main"), **kw)


def tpl(txs=(), **kw):
    return parse_template(gbt(txs=txs, **kw))


class JobFactoryTest(unittest.TestCase):
    def test_job_fields(self):
        t = tpl(txs=(1, 2, 3))
        job = factory().build(t, "0000002a", True, 1_700_000_123)
        self.assertEqual((job.job_id, job.version, job.ntime, job.clean_jobs), ("0000002a", 536870912, 1_700_000_123, True))
        self.assertIs(job.template, t)
        self.assertEqual(len(job.merkle_branch), 2)
        self.assertTrue(all(len(h) == 32 for h in job.merkle_branch))

    def test_coinbase_pays_configured_address_and_required_outputs(self):
        t = tpl(coinbasevalue=312_500_000)
        job = factory().build(t, "1", True, 1)
        tx = decode_tx(job.coinb1 + EN1 + EN2 + job.coinb2)
        self.assertEqual(tx["vout"][0]["value"], 312_500_000 - MINERFUND_MIN - STAKING_MIN)
        self.assertEqual(tx["vout"][0]["script"], b"\x76\xa9\x14" + HASH + b"\x88\xac")
        self.assertEqual([(o["value"], o["script"].hex()) for o in tx["vout"][1:]],
                         [(MINERFUND_MIN, MINERFUND_SCRIPT), (STAKING_MIN, STAKING_SCRIPT)])
        self.assertEqual(sum(o["value"] for o in tx["vout"]), 312_500_000)

    def test_fees_raise_the_miner_share_only(self):
        """coinbasevalue enthaelt die Gebuehren; die Pflichtausgaben behalten ihren Mindestbetrag."""
        base = decode_tx((lambda j: j.coinb1 + EN1 + EN2 + j.coinb2)(factory().build(tpl(coinbasevalue=312_500_000), "1", True, 1)))
        more = decode_tx((lambda j: j.coinb1 + EN1 + EN2 + j.coinb2)(factory().build(tpl(txs=(1, 2), coinbasevalue=312_500_200), "1", True, 1)))
        self.assertEqual(more["vout"][0]["value"] - base["vout"][0]["value"], 200)
        self.assertEqual([o["value"] for o in more["vout"][1:]], [o["value"] for o in base["vout"][1:]])

    def test_merkle_root_from_job_equals_full_tree(self):
        for n in (0, 1, 2, 3, 5, 8, 13):
            t = tpl(txs=tuple(range(1, n + 1)))
            job = factory().build(t, "1", True, 1)
            raw = C.assemble_coinbase(C.build_coinbase_parts(
                height=t.height, coinbase_value=t.coinbase_value, payout_script=b"\x76\xa9\x14" + HASH + b"\x88\xac",
                required_outputs=t.required_outputs), EN1, EN2)
            self.assertEqual(raw, job.coinb1 + EN1 + EN2 + job.coinb2)
            cb = C.coinbase_txid(raw)
            others = [display_to_internal(x.txid) for x in t.transactions]
            self.assertEqual(root_from_branch(cb, job.merkle_branch), merkle_root([cb] + others), f"n={n}")

    def test_different_extranonces_give_different_coinbase_txids(self):
        job = factory().build(tpl(txs=(1,)), "1", True, 1)
        ids = {C.coinbase_txid(job.coinb1 + os.urandom(4) + os.urandom(4) + job.coinb2) for _ in range(50)}
        self.assertEqual(len(ids), 50)

    def test_notify_params_shape(self):
        t = tpl(txs=(1, 2))
        job = factory().build(t, "0000002a", False, 0x65A1B2C3)
        p = job.notify_params()
        self.assertEqual(len(p), 9)
        self.assertEqual(p[0], "0000002a")
        self.assertEqual(p[1], prevhash_to_stratum(PREV_A))
        self.assertEqual(bytes.fromhex(p[2]) + EN1 + EN2 + bytes.fromhex(p[3]), job.coinb1 + EN1 + EN2 + job.coinb2)
        self.assertEqual(len(p[4]), 2)
        self.assertEqual((p[5], p[6], p[7], p[8]), ("20000000", "1d00ffff", "65a1b2c3", False))

    def test_template_without_required_outputs(self):
        job = factory().build(tpl(required=None), "1", True, 1)
        tx = decode_tx(job.coinb1 + EN1 + EN2 + job.coinb2)
        self.assertEqual(len(tx["vout"]), 1)
        self.assertEqual(tx["vout"][0]["value"], 312_500_000)

    def test_p2sh_payout(self):
        p2sh = CoinbaseJobFactory(decode_address(cashaddr("p2sh", HASH), "main"))
        job = p2sh.build(tpl(), "1", True, 1)
        self.assertEqual(decode_tx(job.coinb1 + EN1 + EN2 + job.coinb2)["vout"][0]["script"], b"\xa9\x14" + HASH + b"\x87")

    def test_custom_extranonce_sizes_and_tag(self):
        job = factory(extranonce1_size=4, extranonce2_size=6, tag=b"/me/").build(tpl(), "1", True, 1)
        raw = job.coinb1 + EN1 + b"\x00" * 6 + job.coinb2
        sig = decode_tx(raw)["vin"][0]["script_sig"]
        self.assertTrue(sig.endswith(EN1 + b"\x00" * 6))
        self.assertIn(b"/me/", sig)


class DispatcherIntegrationTest(unittest.IsolatedAsyncioTestCase):
    async def test_dispatcher_builds_real_jobs(self):
        sent = []

        async def broadcast(job):
            sent.append(job)
        d = JobDispatcher(factory(), broadcast, clock=lambda: 1000.0)
        await d.on_template(tpl(txs=(1,)), "new_block")
        await d.on_template(tpl(txs=(1, 2)), "update")
        self.assertEqual([j.clean_jobs for j in sent], [True, False])
        for j in sent:
            decode_tx(j.coinb1 + EN1 + EN2 + j.coinb2)   # jede Coinbase ist nach Core-Regeln lesbar
        self.assertEqual(d.registry.lookup(sent[0].job_id)[1], "ok")


if __name__ == "__main__":
    unittest.main()
