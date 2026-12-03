import unittest

from xecpool import coinbase as C
from xecpool.merkle import dsha256
from tx_decoder import DecodeError, decode_tx, serialize_tx

PAYOUT = b"\x76\xa9\x14" + bytes(range(20)) + b"\x88\xac"          # P2PKH
FUND = C.RequiredOutput("minerfund", b"\xa9\x14" + b"\x42" * 20 + b"\x87", 25_000_000)
STAKE = C.RequiredOutput("stakingrewards", b"\x76\xa9\x14" + b"\x77" * 20 + b"\x88\xac", 31_250_000)
EN1, EN2 = bytes.fromhex("0a0b0c0d"), bytes.fromhex("01020304")
VALUE = 312_500_000                                                  # 3.125.000 XEC in Satoshi (1 XEC = 100)


def parts(**kw):
    base = dict(height=1000, coinbase_value=VALUE, payout_script=PAYOUT, required_outputs=(FUND, STAKE))
    base.update(kw)
    return C.build_coinbase_parts(**base)


def bip34_ok(script_sig: bytes, height: int) -> bool:
    """Spiegel der Pruefung bad-cb-height: scriptSig beginnt mit CScript() << nHeight."""
    expect = C.script_push_int(height)
    return len(script_sig) >= len(expect) and script_sig[:len(expect)] == expect


class ScriptNumTest(unittest.TestCase):
    def test_push_int_vectors(self):
        vectors = {0: "00", 1: "51", 16: "60", -1: "4f", 17: "0111", 127: "017f", 128: "028000", 255: "02ff00",
                   256: "020001", 1000: "02e803", 32767: "02ff7f", 32768: "03008000", 455470: "032ef306"}
        for n, hexv in vectors.items():
            self.assertEqual(C.script_push_int(n).hex(), hexv, n)

    def test_scriptnum_roundtrip_property(self):
        def decode(b):
            if not b:
                return 0
            v = int.from_bytes(b, "little")
            if b[-1] & 0x80:
                return -(v & ~(0x80 << (8 * (len(b) - 1))))
            return v
        for n in list(range(-300, 300)) + [2**15, 2**23, 2**31 - 1, 10_000_000, -2**20]:
            self.assertEqual(decode(C.scriptnum_serialize(n)), n, n)

    def test_varint(self):
        self.assertEqual(C.varint(0xFC).hex(), "fc")
        self.assertEqual(C.varint(0xFD).hex(), "fdfd00")
        self.assertEqual(C.varint(0x10000).hex(), "fe00000100")


class StructureTest(unittest.TestCase):
    def decode(self, p=None):
        p = p or parts()
        raw = C.assemble_coinbase(p, EN1, EN2)
        return raw, decode_tx(raw)

    def test_block_serialization_rules(self):
        raw, tx = self.decode()
        self.assertEqual(tx["version"], 2)
        self.assertEqual(len(tx["vin"]), 1)
        vin = tx["vin"][0]
        self.assertEqual((vin["prev_hash"], vin["prev_n"]), (b"\x00" * 32, 0xFFFFFFFF))   # null prevout
        self.assertEqual(vin["sequence"], 0xFFFFFFFF)
        self.assertTrue(2 <= len(vin["script_sig"]) <= 100)       # bad-cb-length
        self.assertTrue(bip34_ok(vin["script_sig"], 1000))        # bad-cb-height
        self.assertEqual(tx["locktime"], 0)
        self.assertEqual(serialize_tx(tx), raw)                   # kein Witness, nichts Zusaetzliches

    def test_outputs_miner_then_required(self):
        _, tx = self.decode()
        self.assertEqual([(o["value"], o["script"]) for o in tx["vout"]],
                         [(VALUE - FUND.min_value - STAKE.min_value, PAYOUT),
                          (FUND.min_value, FUND.script), (STAKE.min_value, STAKE.script)])

    def test_outputs_add_up_to_exactly_coinbasevalue(self):
        for value in (60_000_000, VALUE, VALUE + 12_345):
            _, tx = self.decode(parts(coinbase_value=value))
            self.assertEqual(sum(o["value"] for o in tx["vout"]), value)

    def test_without_required_outputs_miner_gets_everything(self):
        _, tx = self.decode(parts(required_outputs=()))
        self.assertEqual([(o["value"], o["script"]) for o in tx["vout"]], [(VALUE, PAYOUT)])

    def test_only_minerfund(self):
        p = parts(required_outputs=(FUND,))
        self.assertEqual(p.miner_value, VALUE - FUND.min_value)
        self.assertEqual(len(p.outputs), 2)

    def test_extranonce_sits_inside_scriptsig(self):
        p = parts()
        raw = C.assemble_coinbase(p, EN1, EN2)
        sig = decode_tx(raw)["vin"][0]["script_sig"]
        height_push = C.script_push_int(1000)
        self.assertEqual(sig[:len(height_push)], height_push)
        self.assertEqual(sig[len(height_push)], len(C.DEFAULT_TAG) + 8)          # Push-Laenge
        self.assertEqual(sig[-8:], EN1 + EN2)
        self.assertEqual(sig[len(height_push) + 1:-8], C.DEFAULT_TAG)
        self.assertEqual(p.coinb1 + EN1 + EN2 + p.coinb2, raw)

    def test_txid_is_double_sha256_of_whole_transaction(self):
        raw = C.assemble_coinbase(parts(), EN1, EN2)
        self.assertEqual(C.coinbase_txid(raw), dsha256(raw))

    def test_bip34_for_many_heights(self):
        for h in (1, 2, 16, 17, 127, 128, 255, 256, 32767, 32768, 339_994, 455_470, 10_000_000):
            _, tx = self.decode(parts(height=h))
            self.assertTrue(bip34_ok(tx["vin"][0]["script_sig"], h), h)
            self.assertFalse(bip34_ok(tx["vin"][0]["script_sig"], h + 1), h)

    def test_decoder_rejects_segwit_marker(self):
        raw = C.assemble_coinbase(parts(), EN1, EN2)
        with self.assertRaises(DecodeError):
            decode_tx(raw[:4] + b"\x00\x01" + raw[4:])


class GuardTest(unittest.TestCase):
    def test_size_for_defaults(self):
        size = len(C.assemble_coinbase(parts(), EN1, EN2))
        self.assertGreaterEqual(size, C.MIN_TX_BYTES)
        self.assertLess(size, 300)

    def test_rejects_bad_values(self):
        bad = [dict(height=0), dict(coinbase_value=0), dict(coinbase_value=-5), dict(coinbase_value=2**63),
               dict(coinbase_value=True), dict(payout_script=b""), dict(payout_script=b"\x00" * 101),
               dict(extranonce2_size=1), dict(extranonce1_size=0), dict(extranonce2_size=9)]
        for kw in bad:
            with self.assertRaises(C.CoinbaseError, msg=kw):
                parts(**kw)

    def test_required_outputs_must_leave_something_for_the_miner(self):
        with self.assertRaises(C.CoinbaseError):
            parts(coinbase_value=FUND.min_value + STAKE.min_value)
        with self.assertRaises(C.CoinbaseError):
            parts(required_outputs=(C.RequiredOutput("minerfund", b"", 5),))
        with self.assertRaises(C.CoinbaseError):
            parts(required_outputs=(C.RequiredOutput("minerfund", FUND.script, -1),))

    def test_tag_validation(self):
        for tag in (b"\x00bad", b"\xffbad", b"x" * 41, "text"):
            with self.assertRaises(C.CoinbaseError, msg=tag):
                parts(tag=tag)
        parts(tag=b"")
        parts(tag=b"x" * 40)

    def test_scriptsig_never_exceeds_100(self):
        for h in (1, 100_000_000):
            for tag in (b"", b"x" * 40):
                p = parts(height=h, tag=tag, extranonce1_size=8, extranonce2_size=8) if len(tag) + 16 <= 75 else None
                if p:
                    sig = decode_tx(C.assemble_coinbase(p, b"\x00" * 8, b"\x00" * 8))["vin"][0]["script_sig"]
                    self.assertLessEqual(len(sig), 100)

    def test_assemble_checks_extranonce_sizes(self):
        p = parts()
        for en1, en2 in ((b"\x00" * 3, EN2), (EN1, b"\x00" * 5), (b"", b"")):
            with self.assertRaises(C.CoinbaseError):
                C.assemble_coinbase(p, en1, en2)


if __name__ == "__main__":
    unittest.main()
