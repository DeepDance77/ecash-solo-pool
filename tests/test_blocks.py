import asyncio
import dataclasses
import hashlib
import json
import os
import struct
import tempfile
import threading
import unittest

from block_decoder import decode_block, txids
from fake_node import FakeNode, FakeRpcError, PASSWORD, USER
from gbt_fixture import MINERFUND_SCRIPT, STAKING_SCRIPT, gbt
from xeccommon.rpc import RpcAuthError, RpcClient, RpcConnectionError, RpcError, RpcTimeout
from xecpool import protocol as P
from xecpool.address import decode_address
from xecpool.block import BlockBuildError, build_block
from xecpool.job_factory import CoinbaseJobFactory
from xecpool.jobs import JobRegistry
from xecpool.session import Session
from xecpool.shares import ShareValidator
from xecpool.stratum_server import StratumConfig, StratumServer, SubmitParams
from xecpool.submitter import BlockJournal, BlockSubmitter, classify_submit_result
from xecpool.template import parse_template
from test_address import cashaddr
from test_shares import Client, EN1, HASH160, dsha, find_nonce, indep_header
from tx_decoder import decode_tx

PAYOUT_SCRIPT = b"\x76\xa9\x14" + HASH160 + b"\x88\xac"


def plain_tx(i: int) -> dict:
    """Gueltige (nicht-Witness) Transaktion v3 mit passender txid, fuer realistische Blockdaten."""
    raw = (struct.pack("<i", 3) + b"\x01" + bytes([i]) * 32 + struct.pack("<I", 0) + b"\x02\x51\x51"
           + b"\xff\xff\xff\xff" + b"\x01" + struct.pack("<q", 1000 + i) + b"\x01\x51" + struct.pack("<I", 0))
    txid = dsha(raw)[::-1].hex()
    return {"data": raw.hex(), "txid": txid, "hash": txid, "depends": [], "fee": 10, "sigops": 0, "weight": 400}


def run_coro(coro):
    """asyncio.run, auch wenn bereits ein Event-Loop laeuft (dann in eigenem Thread)."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    box = {}

    def worker():
        box["v"] = asyncio.run(coro)
    t = threading.Thread(target=worker)
    t.start()
    t.join()
    return box["v"]


def make_candidate(bits="207fffff", n_txs=2, required="coinbasetxn", en2=b"\x00\x00\x00\x07"):
    over = {"transactions": [plain_tx(i) for i in range(1, n_txs + 1)]}
    d = gbt(bits=bits, required=required, **over)
    tpl = parse_template(d)
    job = CoinbaseJobFactory(decode_address(cashaddr("p2pkh", HASH160), "main")).build(tpl, "job00001", True, 1_700_000_000)
    reg = JobRegistry()
    reg.add(job)
    found, shares = [], []
    v = ShareValidator(reg, on_block=found.append, on_share=shares.append)
    nonce = find_nonce(job, en2, job.ntime, lambda x: x <= tpl.target)
    sess = Session("s1", "10.0.0.5", 5555, EN1, None, difficulty=1e-10)
    run_coro(v.handle_submit(sess, SubmitParams("rig1", job.job_id, en2, job.ntime, nonce, None)))
    assert len(found) == 1
    return found[0]


class ScriptedRpc:
    """Test-Double fuer RpcClient: antwortet pro Methode mit einer Funktion."""

    def __init__(self, **handlers):
        self.handlers, self.calls = handlers, []

    def call(self, method, params=None, timeout=None):
        self.calls.append((method, params))
        h = self.handlers.get(method)
        if h is None:
            raise RpcError(-32601, "Method not found", method)
        return h(params)

    def count(self, method):
        return sum(1 for m, _ in self.calls if m == method)


def header_ok(conf, height=1000):
    return lambda p: {"hash": p[0], "confirmations": conf, "height": height}


def not_found(p):
    raise RpcError(-5, "Block not found", "getblockheader")


class BuildBlockTest(unittest.TestCase):
    def test_structure_matches_core_serialization(self):
        cand = make_candidate(n_txs=3)
        raw = build_block(cand)
        blk = decode_block(raw)                                # unabhaengiger Decoder, wirft bei Core-Verstoss
        self.assertEqual(blk["header"], cand.header)
        self.assertEqual(len(blk["vtx"]), 4)
        cb = blk["vtx"][0]
        self.assertEqual(cb["version"], 2)
        self.assertEqual(cb["vout"][0]["script"], PAYOUT_SCRIPT)
        self.assertEqual(cb["vout"][0]["value"], cand.job.template.miner_value)
        self.assertEqual(sum(o["value"] for o in cb["vout"]), cand.job.template.coinbase_value)
        self.assertEqual([o["script"].hex() for o in cb["vout"][1:]], [MINERFUND_SCRIPT, STAKING_SCRIPT])
        # Vorlagen-Transaktionen unveraendert und in Reihenfolge
        for i, t in enumerate(cand.job.template.transactions, start=1):
            self.assertEqual(blk["vtx"][i]["vin"][0]["prev_hash"], bytes([i]) * 32)

    def test_merkle_root_recomputed_from_decoded_transactions(self):
        for n in (0, 1, 2, 3, 5):
            cand = make_candidate(n_txs=n)
            blk = decode_block(build_block(cand))
            level = txids(blk)
            while len(level) > 1:
                if len(level) % 2:
                    level.append(level[-1])
                level = [dsha(level[i] + level[i + 1]) for i in range(0, len(level), 2)]
            self.assertEqual(level[0], blk["merkle"], f"n={n}")

    def test_block_hash_and_target(self):
        cand = make_candidate()
        blk = decode_block(build_block(cand))
        digest = dsha(blk["header"])
        self.assertEqual(digest[::-1].hex(), cand.hash)
        self.assertLessEqual(int.from_bytes(digest, "little"), cand.job.template.target)

    def test_block_has_no_witness_and_no_signature(self):
        cand = make_candidate()
        raw = build_block(cand)
        blk = decode_block(raw)                                # der Decoder verlangt: keine Bytes uebrig, kein Marker
        self.assertEqual(len(raw), 80 + 1 + sum(len(__import__("tx_decoder").serialize_tx(t)) for t in blk["vtx"]))

    def test_without_required_outputs_single_output(self):
        blk = decode_block(build_block(make_candidate(required=None)))
        self.assertEqual(len(blk["vtx"][0]["vout"]), 1)

    def test_tampered_candidates_are_refused(self):
        cand = make_candidate()
        bad_merkle = dataclasses.replace(cand, header=cand.header[:36] + b"\x00" * 32 + cand.header[68:])
        bad_prev = dataclasses.replace(cand, header=cand.header[:4] + b"\x01" * 32 + cand.header[36:])
        bad_digest = dataclasses.replace(cand, hash_digest=b"\x00" * 32)
        for c, text in ((bad_merkle, "merkle"), (bad_prev, "previous"), (bad_digest, "digest")):
            with self.assertRaises(BlockBuildError, msg=text) as ctx:
                build_block(c)
            self.assertIn(text, str(ctx.exception))

    def test_hash_above_target_is_refused(self):
        cand = make_candidate()
        tight = dataclasses.replace(cand.job, template=parse_template(gbt(bits="1d00ffff", transactions=[plain_tx(1), plain_tx(2)])))
        with self.assertRaises(BlockBuildError):
            build_block(dataclasses.replace(cand, job=tight))


class ClassifyTest(unittest.TestCase):
    def test_only_null_is_accepted(self):
        self.assertEqual(classify_submit_result(None), ("accepted", ""))
        self.assertEqual(classify_submit_result("duplicate")[0], "duplicate")
        self.assertEqual(classify_submit_result("inconclusive")[0], "inconclusive")
        for r in ("duplicate-invalid", "high-hash", "bad-cb-amount", "bad-diffbits", "", 5, True, {"a": 1}):
            self.assertEqual(classify_submit_result(r)[0], "rejected", r)


class SubmitterBase(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        import logging
        self._log = logging.getLogger("xecpool.blocks")
        self._old_level = self._log.level
        self._log.setLevel(logging.CRITICAL)   # Produkt-Warnungen im Testlauf nicht ausgeben
        self.tmp = tempfile.TemporaryDirectory()
        self.journal_path = os.path.join(self.tmp.name, "blocks.jsonl")
        self.events, self.clock = [], {"t": 1000.0}
        self.accepted = []

    def tearDown(self):
        self._log.setLevel(self._old_level)
        self.tmp.cleanup()

    def make(self, rpc, chain="main", **kw):
        return BlockSubmitter(rpc, chain=chain, journal=BlockJournal(self.journal_path), on_event=self.events.append,
                              on_accepted=self.accepted.append, retry_delay=0.01, clock=lambda: self.clock["t"], **kw)

    async def run_candidate(self, sub, cand=None):
        rec = await sub.handle_candidate(cand or make_candidate())
        await sub.wait_idle()
        return rec

    def types(self):
        return [e["type"] for e in self.events]


class SubmitFlowTest(SubmitterBase):
    async def test_success_path(self):
        cand = make_candidate()
        sent = []
        rpc = ScriptedRpc(submitblock=lambda p: sent.append(p[0]), getblockheader=header_ok(1))
        sub = self.make(rpc)
        rec = await self.run_candidate(sub, cand)
        self.assertEqual(rec.status, "node_accepted")
        self.assertEqual(sent, [build_block(cand).hex()])               # genau der gebaute Block
        self.assertEqual(self.types(), ["block_candidate", "block_submitted", "block_accepted"])
        self.assertEqual(rec.to_dict()["payout_status"], "immature")
        self.assertEqual(rec.submit_result, "null")
        self.assertEqual(sub.stats["accepted"], 1)
        self.assertEqual(len(self.accepted), 1)

    async def test_payout_is_not_possible_before_node_accepts(self):
        seen = {}
        sub_holder = {}

        def during_submit(p):
            rec = next(iter(sub_holder["s"].records.values()))
            seen["status"], seen["payout"] = rec.status, rec.to_dict()["payout_status"]
            return None
        sub = self.make(ScriptedRpc(submitblock=during_submit, getblockheader=header_ok(1)))
        sub_holder["s"] = sub
        await self.run_candidate(sub)
        self.assertEqual((seen["status"], seen["payout"]), ("submitted", "none"))

    async def test_empty_rejection_uses_proposal_for_the_reason(self):
        sub = self.make(ScriptedRpc(submitblock=lambda p: "rejected", getblocktemplate=lambda p: "bad-cb-amount"))
        rec = await self.run_candidate(sub)
        self.assertEqual(rec.status, "rejected")
        self.assertIn("bad-cb-amount", rec.reject_reason)
        self.assertEqual(rec.submit_result, "rejected")
        self.assertEqual(rec.to_dict()["payout_status"], "none")
        self.assertEqual(self.types(), ["block_candidate", "block_submitted", "block_rejected"])

    async def test_empty_rejection_with_clean_proposal_points_to_pow(self):
        rpc = ScriptedRpc(submitblock=lambda p: "rejected", getblocktemplate=lambda p: None)
        rec = await self.run_candidate(self.make(rpc))
        self.assertIn("proof of work", rec.reject_reason)
        self.assertEqual(rpc.calls[-1][1][0], {"mode": "proposal", "data": rpc.calls[-1][1][0]["data"]})

    async def test_empty_rejection_when_proposal_fails_too(self):
        def broken(p):
            raise RpcConnectionError("down")
        rec = await self.run_candidate(self.make(ScriptedRpc(submitblock=lambda p: "rejected", getblocktemplate=broken)))
        self.assertEqual(rec.status, "rejected")
        self.assertIn("reason unknown", rec.reject_reason)

    async def test_string_rejections(self):
        for text in ("bad-diffbits", "time-too-new", "duplicate-invalid", "prev-blk-not-found"):
            self.events.clear()
            rec = await self.run_candidate(self.make(ScriptedRpc(submitblock=lambda p, t=text: t)))
            self.assertEqual(rec.status, "rejected", text)
            self.assertEqual(rec.reject_reason, text)
            self.assertEqual(rec.submit_result, text)

    async def test_duplicate_in_best_chain_counts_as_accepted(self):
        rec = await self.run_candidate(self.make(ScriptedRpc(submitblock=lambda p: "duplicate", getblockheader=header_ok(2))))
        self.assertEqual(rec.status, "node_accepted")
        self.assertIn("already knew", rec.history[-1][2])

    async def test_duplicate_not_in_best_chain_is_not_accepted(self):
        rec = await self.run_candidate(self.make(ScriptedRpc(submitblock=lambda p: "duplicate", getblockheader=header_ok(-1))))
        self.assertEqual(rec.status, "inconclusive")
        self.assertEqual(rec.to_dict()["payout_status"], "none")

    async def test_null_but_header_missing_stays_submitted_until_poll(self):
        state = {"h": None}

        def header(p):
            if state["h"] is None:
                raise RpcError(-5, "Block not found", "getblockheader")
            return {"confirmations": state["h"]}
        sub = self.make(ScriptedRpc(submitblock=lambda p: None, getblockheader=header))
        rec = await self.run_candidate(sub)
        self.assertEqual(rec.status, "submitted")
        self.assertEqual(rec.to_dict()["payout_status"], "none")
        state["h"] = 1
        await sub.poll_status()
        self.assertEqual(rec.status, "node_accepted")

    async def test_decode_error_is_flagged_as_internal_bug(self):
        def bad(p):
            raise RpcError(-22, "Block decode failed", "submitblock")
        with self.assertLogs("xecpool.blocks", level="ERROR"):
            rec = await self.run_candidate(self.make(ScriptedRpc(submitblock=bad)))
        self.assertEqual(rec.status, "rejected")
        self.assertIn("internal bug", rec.reject_reason)

    async def test_build_error_never_reaches_the_node(self):
        cand = make_candidate()
        bad = dataclasses.replace(cand, header=cand.header[:36] + b"\x00" * 32 + cand.header[68:])
        rpc = ScriptedRpc(submitblock=lambda p: None)
        with self.assertLogs("xecpool.blocks", level="ERROR"):
            rec = await self.run_candidate(self.make(rpc), bad)
        self.assertEqual(rec.status, "rejected")
        self.assertIn("build-error", rec.reject_reason)
        self.assertEqual(rpc.count("submitblock"), 0)

    async def test_failing_event_callback_does_not_break_submission(self):
        def boom(e):
            raise RuntimeError("x")
        sub = BlockSubmitter(ScriptedRpc(submitblock=lambda p: None, getblockheader=header_ok(1)), on_event=boom,
                             retry_delay=0.01)
        with self.assertLogs("xecpool.blocks", level="ERROR"):
            rec = await self.run_candidate(sub)
        self.assertEqual(rec.status, "node_accepted")


class RetryTest(SubmitterBase):
    async def test_connection_errors_are_retried(self):
        n = {"i": 0}

        def flaky(p):
            n["i"] += 1
            if n["i"] < 3:
                raise (RpcTimeout("t") if n["i"] == 1 else RpcConnectionError("down"))
            return None
        rpc = ScriptedRpc(submitblock=flaky, getblockheader=header_ok(1))
        with self.assertLogs("xecpool.blocks", level="ERROR"):
            rec = await self.run_candidate(self.make(rpc))
        self.assertEqual((rec.status, rec.submit_attempts), ("node_accepted", 3))

    async def test_block_is_journaled_before_the_node_ever_answers(self):
        def down(p):
            raise RpcConnectionError("down")
        sub = self.make(ScriptedRpc(submitblock=down), retry_attempts=2)
        with self.assertLogs("xecpool.blocks", level="ERROR"):
            rec = await self.run_candidate(sub)
        self.assertEqual(rec.status, "submit_error")
        entries = BlockJournal(self.journal_path).load()
        first = entries[0]
        self.assertEqual(first["type"], "block_candidate")
        self.assertEqual(first["block_hex"], rec.block_hex)         # Block-Hex gesichert
        self.assertIsInstance(bytes.fromhex(first["block_hex"]), bytes)

    async def test_retry_later_when_tip_unchanged_then_orphan_when_tip_moved(self):
        cand = make_candidate()
        up = {"v": False}

        def submit(p):
            if not up["v"]:
                raise RpcConnectionError("down")
            return None
        best = {"h": cand.job.template.prev_hash}
        rpc = ScriptedRpc(submitblock=submit, getblockheader=header_ok(1), getbestblockhash=lambda p: best["h"])
        sub = self.make(rpc, retry_attempts=1)
        with self.assertLogs("xecpool.blocks", level="ERROR"):
            rec = await self.run_candidate(sub, cand)
            self.assertEqual(rec.status, "submit_error")
            up["v"] = True
            await sub.poll_status()
        self.assertEqual(rec.status, "node_accepted")
        # zweiter Fall: Tip hat sich bewegt
        up["v"] = False
        cand2 = make_candidate(en2=b"\x00\x00\x00\x08")
        with self.assertLogs("xecpool.blocks", level="ERROR"):
            rec2 = await self.run_candidate(sub, cand2)
        best["h"] = "ff" * 32
        await sub.poll_status()
        self.assertEqual(rec2.status, "orphaned")


class PollTest(SubmitterBase):
    async def submit_accepted(self, chain="main", conf=1):
        state = {"conf": conf}
        rpc = ScriptedRpc(submitblock=lambda p: None, getblockheader=lambda p: {"confirmations": state["conf"]})
        sub = self.make(rpc, chain=chain)
        rec = await self.run_candidate(sub)
        return sub, rec, state

    async def test_confirmation_progress_and_wallet_style_maturity_mainnet(self):
        sub, rec, state = await self.submit_accepted()
        expectations = [(1, "node_accepted", 100), (5, "node_accepted", 96), (6, "network_confirmed", 95),
                        (100, "network_confirmed", 1), (101, "mature", 0)]
        for conf, status, to_go in expectations:
            state["conf"] = conf
            await sub.poll_status()
            self.assertEqual(rec.status, status, conf)
            d = rec.to_dict(sub.maturity)
            self.assertEqual(d["blocks_to_maturity"], to_go, conf)
            self.assertEqual(d["payout_status"], "mature" if status == "mature" else "immature")
        self.assertEqual(sub.maturity, 100)

    async def test_regtest_maturity_is_100(self):
        sub, rec, state = await self.submit_accepted(chain="regtest")
        self.assertEqual(sub.maturity, 100)
        state["conf"] = 100
        await sub.poll_status()
        self.assertEqual(rec.status, "network_confirmed")
        state["conf"] = 101
        await sub.poll_status()
        self.assertEqual(rec.status, "mature")

    async def test_events_for_progress(self):
        sub, rec, state = await self.submit_accepted()
        for conf in (6, 501):
            state["conf"] = conf
            await sub.poll_status()
        self.assertEqual(self.types(), ["block_candidate", "block_submitted", "block_accepted", "block_confirmed",
                                        "block_mature"])

    async def test_reorg_with_minus_one_confirmations(self):
        sub, rec, state = await self.submit_accepted()
        state["conf"] = -1
        await sub.poll_status()
        self.assertEqual(rec.status, "orphaned")
        self.assertEqual(rec.to_dict()["payout_status"], "none")
        self.assertEqual(self.types()[-1], "block_orphaned")

    async def test_reorg_with_block_disappearing(self):
        sub, rec, state = await self.submit_accepted()
        sub.rpc.handlers["getblockheader"] = not_found
        await sub.poll_status()
        self.assertEqual(rec.status, "orphaned")

    async def test_orphaned_and_rejected_blocks_are_not_polled_again(self):
        sub, rec, state = await self.submit_accepted()
        state["conf"] = -1
        await sub.poll_status()
        calls = sub.rpc.count("getblockheader")
        await sub.poll_status()
        self.assertEqual(sub.rpc.count("getblockheader"), calls)

    async def test_inconclusive_resolves_or_times_out(self):
        state = {"conf": -1}
        rpc = ScriptedRpc(submitblock=lambda p: "inconclusive", getblockheader=lambda p: {"confirmations": state["conf"]})
        sub = self.make(rpc, inconclusive_timeout=600)
        rec = await self.run_candidate(sub)
        self.assertEqual(rec.status, "inconclusive")
        await sub.poll_status()
        self.assertEqual(rec.status, "inconclusive")        # noch kein Timeout
        self.clock["t"] += 700
        await sub.poll_status()
        self.assertEqual(rec.status, "orphaned")

    async def test_inconclusive_becomes_accepted_when_it_wins(self):
        state = {"conf": -1}
        rpc = ScriptedRpc(submitblock=lambda p: "inconclusive", getblockheader=lambda p: {"confirmations": state["conf"]})
        sub = self.make(rpc)
        rec = await self.run_candidate(sub)
        state["conf"] = 2
        await sub.poll_status()
        self.assertEqual(rec.status, "node_accepted")
        self.assertEqual(sub.stats["accepted"], 1)

    async def test_poll_survives_node_errors(self):
        sub, rec, state = await self.submit_accepted()

        def down(p):
            raise RpcConnectionError("down")
        sub.rpc.handlers["getblockheader"] = down
        with self.assertLogs("xecpool.blocks", level="WARNING"):
            await sub.poll_status()
        self.assertEqual(rec.status, "node_accepted")


class JournalTest(SubmitterBase):
    async def test_recovery_restores_state_and_resubmits_unfinished(self):
        cand = make_candidate()
        sub = self.make(ScriptedRpc(submitblock=lambda p: None, getblockheader=header_ok(7)))
        rec = await self.run_candidate(sub, cand)
        sub.rpc.handlers["getblockheader"] = header_ok(7)
        await sub.poll_status()
        self.assertEqual(rec.status, "network_confirmed")

        sub2 = self.make(ScriptedRpc(getblockheader=header_ok(9)))
        self.assertEqual(sub2.recover(), 1)
        r2 = sub2.records[rec.hash]
        self.assertEqual((r2.status, r2.height, r2.reward_units, r2.worker), ("network_confirmed", rec.height, rec.reward_units, "rig1"))
        self.assertEqual(r2.payout_address, rec.payout_address)

    async def test_unfinished_submission_is_resubmitted_after_restart(self):
        cand = make_candidate()
        with self.assertLogs("xecpool.blocks", level="ERROR"):
            sub = self.make(ScriptedRpc(submitblock=lambda p: (_ for _ in ()).throw(RpcConnectionError("down"))), retry_attempts=1)
            rec = await self.run_candidate(sub, cand)
        self.assertEqual(rec.status, "submit_error")
        sent = []
        rpc2 = ScriptedRpc(submitblock=lambda p: sent.append(p[0]), getblockheader=header_ok(1),
                           getbestblockhash=lambda p: cand.job.template.prev_hash)
        sub2 = self.make(rpc2)
        sub2.recover()
        await sub2.poll_status()
        self.assertEqual(sent, [build_block(cand).hex()])
        self.assertEqual(sub2.records[rec.hash].status, "node_accepted")

    async def test_candidate_found_but_process_died_mid_flight_is_recovered(self):
        cand = make_candidate()
        sub = self.make(ScriptedRpc(submitblock=lambda p: None, getblockheader=header_ok(1)))
        rec = await self.run_candidate(sub, cand)
        with open(self.journal_path) as fh:
            lines = [json.loads(l) for l in fh]
        # simuliere Absturz nach 'submitted': nur die ersten Eintraege behalten, Status zuruecksetzen
        first = lines[0]
        first["status"] = "submitted"
        with open(self.journal_path, "w") as fh:
            fh.write(json.dumps(first) + "\n")
        sub2 = self.make(ScriptedRpc())
        sub2.recover()
        self.assertEqual(sub2.records[rec.hash].status, "submit_error")     # wird beim naechsten Poll erneut gesendet

    def test_journal_lines_are_valid_json_and_corrupt_lines_skipped(self):
        j = BlockJournal(self.journal_path)
        j.append({"a": 1})
        with open(self.journal_path, "a") as fh:
            fh.write("{broken\n")
        j.append({"b": 2})
        with self.assertLogs("xecpool.blocks", level="ERROR"):
            self.assertEqual(j.load(), [{"a": 1}, {"b": 2}])

    def test_missing_journal_is_empty(self):
        self.assertEqual(BlockJournal(os.path.join(self.tmp.name, "none", "x.jsonl")).load(), [])


class ConfigTest(unittest.TestCase):
    def test_unknown_chain(self):
        with self.assertRaises(ValueError):
            BlockSubmitter(ScriptedRpc(), chain="signet")


class FullChainTest(unittest.IsolatedAsyncioTestCase):
    """Miner (TCP) -> Stratum-Server -> ShareValidator -> BlockSubmitter -> echter HTTP-RPC zur Fake-Node."""

    async def test_found_block_arrives_at_the_node_exactly_as_the_miner_computed_it(self):
        t = parse_template(gbt(bits="207fffff", transactions=[plain_tx(1), plain_tx(2), plain_tx(3)]))
        job = CoinbaseJobFactory(decode_address(cashaddr("p2pkh", HASH160), "main")).build(t, "00000abc", True, 1_700_000_000)
        reg = JobRegistry()
        reg.add(job)
        received, states = [], {}
        with FakeNode() as fake, tempfile.TemporaryDirectory() as tmp:
            fake.handlers["submitblock"] = lambda p: received.append(p[0])
            fake.handlers["getblockheader"] = lambda p: {"hash": p[0], "confirmations": 1, "height": t.height}
            sub = BlockSubmitter(RpcClient(fake.url, USER, PASSWORD, timeout=5), chain="main",
                                 journal=BlockJournal(os.path.join(tmp, "b.jsonl")), retry_delay=0.01)
            validator = ShareValidator(reg, on_block=sub.handle_candidate)
            server = StratumServer(StratumConfig(host="127.0.0.1", port=0, initial_difficulty=1e9), registry=reg,
                                   share_handler=validator)
            await server.start()
            r, w = await asyncio.open_connection("127.0.0.1", server.port)
            c = Client(r, w)
            try:
                sb = await c.call("mining.subscribe", [], 1)
                en1, en2size = bytes.fromhex(sb["result"][1]), sb["result"][2]
                await c.call("mining.authorize", ["Paddr.rig1", "x"], 2)
                n = (await c.next_notification("mining.notify"))["params"]
                jid, prev_s, cb1, cb2, branch, ver, nbits, ntime, _ = n
                en2 = bytes.fromhex("000000bb")
                cb = bytes.fromhex(cb1) + en1 + en2 + bytes.fromhex(cb2)
                h = dsha(cb)
                for step in branch:
                    h = dsha(h + bytes.fromhex(step))
                prev_hdr = b"".join(bytes.fromhex(prev_s)[i:i + 4][::-1] for i in range(0, 32, 4))

                def header(nonce):
                    return (struct.pack("<I", int(ver, 16)) + prev_hdr + h
                            + struct.pack("<III", int(ntime, 16), int(nbits, 16), nonce))
                nonce = next(x for x in range(500_000) if int.from_bytes(dsha(header(x)), "little") <= t.target)
                res = await c.call("mining.submit", ["Paddr.rig1", jid, en2.hex(), ntime, f"{nonce:08x}"], 3)
                self.assertEqual((res["result"], res["error"]), (True, None))
                await sub.wait_idle()
            finally:
                w.close()
                await server.stop()

        self.assertEqual(len(received), 1)
        blk = decode_block(bytes.fromhex(received[0]))                       # Core-konformer, unabhaengiger Decoder
        self.assertEqual(blk["header"], header(nonce))                       # exakt der Header des Miners
        self.assertEqual(dsha(blk["header"])[::-1].hex(), next(iter(sub.records)))
        self.assertEqual(blk["vtx"][0]["vout"][0]["script"], PAYOUT_SCRIPT)  # Auszahlung an die Adresse des Betreibers
        self.assertEqual(blk["vtx"][0]["vout"][0]["value"], t.miner_value)
        ids = txids(blk)
        self.assertEqual([i[::-1].hex() for i in ids[1:]], [x.txid for x in t.transactions])
        self.assertEqual(next(iter(sub.records.values())).status, "node_accepted")


if __name__ == "__main__":
    unittest.main()


class RaceTest(SubmitterBase):
    """Regression: Statusabfrage und Einreichung sehen denselben Block gleichzeitig als angenommen."""

    async def test_block_is_accepted_counted_and_announced_exactly_once(self):
        calls = {"n": 0}
        rpc = ScriptedRpc(submitblock=lambda p: None, getblockheader=header_ok(1))
        sub = self.make(rpc)
        cand = make_candidate()
        rec = await sub.handle_candidate(cand)
        await sub.wait_idle()
        self.assertEqual(rec.status, "node_accepted")
        # Wiederholte Pruefungen derselben Annahme (Poll, "duplicate"-Antwort eines Wiederholungsversuchs) aendern nichts mehr
        await sub.poll_status()
        await sub._verify_in_chain(rec, from_duplicate=True)
        await sub._verify_in_chain(rec, from_duplicate=False)
        self.assertEqual(sub.stats["accepted"], 1)
        self.assertEqual(self.types().count("block_accepted"), 1)
        self.assertEqual(len(self.accepted), 1)
        calls["n"] += 1

    async def test_poll_sees_the_block_first_then_submission_confirms(self):
        rpc = ScriptedRpc(submitblock=lambda p: None, getblockheader=header_ok(1))
        sub = self.make(rpc)
        rec = await sub.handle_candidate(make_candidate())
        await sub.wait_idle()
        rec.status = "submitted"                         # zurueck in den Zustand mitten in der Einreichung
        rec.history.clear()
        self.events.clear()
        sub.stats["accepted"] = 0
        self.accepted.clear()
        await sub.poll_status()                          # Abfrage sieht den Block zuerst ...
        await sub._verify_in_chain(rec, from_duplicate=False)    # ... danach meldet die Einreichung dasselbe
        self.assertEqual(self.types(), ["block_accepted"])
        self.assertEqual((sub.stats["accepted"], len(self.accepted)), (1, 1))

    async def test_every_status_change_emits_exactly_one_event(self):
        state = {"conf": 1}
        rpc = ScriptedRpc(submitblock=lambda p: None, getblockheader=lambda p: {"confirmations": state["conf"]})
        sub = self.make(rpc)
        rec = await sub.handle_candidate(make_candidate())
        await sub.wait_idle()
        for conf in (1, 1, 6, 6, 501, 501):
            state["conf"] = conf
            await sub.poll_status()
        self.assertEqual(self.types(), ["block_candidate", "block_submitted", "block_accepted", "block_confirmed", "block_mature"])
        self.assertEqual(rec.status, "mature")
