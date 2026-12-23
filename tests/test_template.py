import unittest

from fake_node import FakeNode, FakeRpcError, PASSWORD, USER
from gbt_fixture import MINERFUND_MIN, MINERFUND_SCRIPT, PREV_A, STAKING_MIN, STAKING_SCRIPT, gbt
from xeccommon.rpc import RpcClient, RpcError
from xecpool.target import POW_LIMIT
from xecpool.template import (TemplateError, TemplateNotReady, fetch_template, interpret_bip22_result,
                              parse_template, propose_block)


def code_of(fn):
    with unittest.TestCase().assertRaises(TemplateError) as ctx:
        fn()
    return ctx.exception.code


class ParseTest(unittest.TestCase):
    def test_valid_template(self):
        t = parse_template(gbt(txs=(1, 2)), pow_limit=POW_LIMIT["main"])
        self.assertEqual((t.version, t.height, t.bits_hex), (536870912, 1000, "1d00ffff"))
        self.assertEqual(t.target_hex, "00000000ffff" + "0" * 52)
        self.assertEqual(t.prev_hash, PREV_A)
        self.assertEqual(len(t.transactions), 2)
        self.assertEqual(t.warnings, ())

    def test_required_outputs_from_coinbasetxn(self):
        t = parse_template(gbt())
        kinds = [(o.kind, o.script.hex(), o.min_value) for o in t.required_outputs]
        self.assertEqual(kinds, [("minerfund", MINERFUND_SCRIPT, MINERFUND_MIN),
                                 ("stakingrewards", STAKING_SCRIPT, STAKING_MIN)])
        self.assertEqual(t.miner_value, 312_500_000 - MINERFUND_MIN - STAKING_MIN)

    def test_required_outputs_from_simplegbt_form(self):
        t = parse_template(gbt(required="simple"))
        self.assertEqual([(o.kind, o.script.hex(), o.min_value) for o in t.required_outputs],
                         [("minerfund", MINERFUND_SCRIPT, MINERFUND_MIN), ("stakingrewards", STAKING_SCRIPT, STAKING_MIN)])

    def test_staking_reward_is_optional(self):
        t = parse_template(gbt(required="minerfund"))
        self.assertEqual([o.kind for o in t.required_outputs], ["minerfund"])
        self.assertEqual(t.staking_value, 0)

    def test_no_required_outputs_gives_warning(self):
        t = parse_template(gbt(required=None))
        self.assertEqual(t.required_outputs, ())
        self.assertIn("no-required-outputs", t.warnings)
        self.assertEqual(t.miner_value, t.coinbase_value)

    def test_empty_minerfund_only_in_regtest(self):
        """Echte Node im Regtest (CI gemessen): Miner Fund ohne Adressen. Mainnet: weiter Fehler. Regtest: keine Pflichtausgabe."""
        d = gbt(required="minerfund")
        d["coinbasetxn"]["minerfund"] = {"addresses": [], "minimumvalue": MINERFUND_MIN}
        self.assertEqual(code_of(lambda: parse_template(d)), "bad-required-output")
        t = parse_template(d, regtest=True)
        self.assertEqual(t.required_outputs, ())
        self.assertEqual(t.miner_value, t.coinbase_value)
        d["coinbasetxn"]["minerfund"] = {"addresses": "x", "minimumvalue": MINERFUND_MIN}     # kein Freibrief fuer kaputte Antworten
        self.assertEqual(code_of(lambda: parse_template(d, regtest=True)), "bad-required-output")

    def test_required_output_problems_are_rejected(self):
        d = gbt()
        d["coinbasetxn"]["minerfund"]["minimumvalue"] = 0.25            # kein Satoshi-Betrag: nicht raten
        self.assertEqual(code_of(lambda: parse_template(d)), "bad-required-output")
        d = gbt()
        d["coinbasetxn"]["minerfund"]["addresses"] = ["ecash:qqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqq"]
        self.assertEqual(code_of(lambda: parse_template(d)), "bad-required-output")
        d = gbt()
        d["coinbasetxn"]["stakingrewards"]["payoutscript"]["hex"] = "zz"
        self.assertEqual(code_of(lambda: parse_template(d)), "bad-required-output")
        d = gbt(coinbasevalue=MINERFUND_MIN + STAKING_MIN)               # nichts bliebe fuer den Miner
        self.assertEqual(code_of(lambda: parse_template(d)), "bad-required-output")

    def test_fees_are_part_of_coinbase_value(self):
        t = parse_template(gbt(txs=(1, 2, 3), coinbasevalue=312_500_300), pow_limit=POW_LIMIT["main"])
        self.assertEqual(t.total_fees, 300)
        self.assertEqual(t.coinbase_value, 312_500_300)

    def test_rejects_old_version(self):
        self.assertEqual(code_of(lambda: parse_template(gbt(version=3))), "bad-version")

    def test_rejects_target_bits_mismatch(self):
        bad = gbt(target="00000000fffe" + "0" * 52)
        self.assertEqual(code_of(lambda: parse_template(bad)), "target-bits-mismatch")

    def test_target_may_be_missing(self):
        d = gbt()
        del d["target"]
        self.assertEqual(parse_template(d).target_hex, "00000000ffff" + "0" * 52)

    def test_rejects_bad_bits(self):
        for bits in ("1d00ff", "zzzzzzzz", "1d00ffff00"):
            d = gbt()
            d["bits"] = bits
            self.assertEqual(code_of(lambda d=d: parse_template(d)), "bad-bits", bits)

    def test_rejects_bits_above_powlimit_for_chain(self):
        # 0x20123456 ist fuer Mainnet ueber powLimit, fuer Regtest erlaubt
        self.assertEqual(code_of(lambda: parse_template(gbt(bits="20123456"), pow_limit=POW_LIMIT["main"])), "bad-bits")
        parse_template(gbt(bits="20123456"), pow_limit=POW_LIMIT["regtest"])

    def test_rejects_malformed_fields(self):
        cases = [
            gbt(previousblockhash="zz" * 32),
            gbt(previousblockhash="11" * 31),
            gbt(target="00"),
            gbt(coinbasevalue=0),
            gbt(height=0),
            gbt(curtime=10, mintime=20),
            gbt(noncerange="0000ffff"),
        ]
        for d in cases:
            with self.assertRaises(TemplateError):
                parse_template(d)

    def test_rejects_malformed_transaction(self):
        d = gbt(txs=(1,))
        d["transactions"][0]["txid"] = "abcd"
        self.assertEqual(code_of(lambda: parse_template(d)), "bad-tx")

    def test_template_id_depends_on_content_not_time(self):
        a = parse_template(gbt(txs=(1,)))
        b = parse_template(gbt(txs=(1,), curtime=1_700_000_100))
        c = parse_template(gbt(txs=(1, 2)))
        d = parse_template(gbt(txs=(1,), coinbasevalue=312_000_000))
        e = parse_template(gbt(txs=(1,), required="minerfund"))
        self.assertEqual(a.template_id, b.template_id)
        self.assertNotEqual(len({a.template_id, c.template_id, d.template_id, e.template_id}), 1)
        self.assertEqual(len({a.template_id, c.template_id, d.template_id, e.template_id}), 4)

    def test_not_an_object(self):
        self.assertEqual(code_of(lambda: parse_template([])), "bad-template")


class FetchTest(unittest.TestCase):
    def client(self, fake):
        return RpcClient(fake.url, USER, PASSWORD, timeout=3)

    def test_sends_no_rules_and_longpollid(self):
        with FakeNode() as fake:
            fake.handlers["getblocktemplate"] = lambda p: gbt()
            fetch_template(self.client(fake))
            self.assertEqual(fake.calls[-1][1], [{}])
            fetch_template(self.client(fake), longpollid="abc")
            self.assertEqual(fake.calls[-1][1], [{"longpollid": "abc"}])

    def test_not_connected_and_ibd_are_not_ready(self):
        with FakeNode() as fake:
            for code in (-9, -10, -28):
                def boom(_p, code=code):
                    raise FakeRpcError(code, "x")
                fake.handlers["getblocktemplate"] = boom
                with self.assertRaises(TemplateNotReady):
                    fetch_template(self.client(fake))

    def test_other_errors_propagate(self):
        with FakeNode() as fake:
            def boom(_p):
                raise FakeRpcError(-8, "bad")
            fake.handlers["getblocktemplate"] = boom
            with self.assertRaises(RpcError):
                fetch_template(self.client(fake))


class Bip22Test(unittest.TestCase):
    def test_only_null_is_success(self):
        self.assertEqual(interpret_bip22_result(None), (True, "valid"))
        for r in ("duplicate", "inconclusive", "inconclusive-not-best-prevblk", "duplicate-inconclusive",
                  "high-hash", "bad-cb-amount"):
            self.assertEqual(interpret_bip22_result(r), (False, r))
        self.assertFalse(interpret_bip22_result({"a": 1})[0])
        self.assertFalse(interpret_bip22_result(True)[0])

    def test_propose_block_request_shape(self):
        with FakeNode() as fake:
            fake.handlers["getblocktemplate"] = lambda p: "bad-cb-amount"
            ok, why = propose_block(RpcClient(fake.url, USER, PASSWORD, timeout=3), "00ff")
            self.assertEqual((ok, why), (False, "bad-cb-amount"))
            self.assertEqual(fake.calls[-1][1], [{"mode": "proposal", "data": "00ff"}])


if __name__ == "__main__":
    unittest.main()
