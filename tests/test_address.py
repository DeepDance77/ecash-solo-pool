import hashlib
import os
import unittest

from fake_node import FakeNode, FakeRpcError, PASSWORD, USER
from xeccommon.rpc import RpcClient
from xecpool import address as A

B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
CHARSET = "qpzry9x8gf2tvdw0s3jn54khce6mua7l"


def b58encode(version: int, payload: bytes) -> str:
    raw = bytes([version]) + payload
    raw += hashlib.sha256(hashlib.sha256(raw).digest()).digest()[:4]
    num = int.from_bytes(raw, "big")
    out = ""
    while num:
        num, rem = divmod(num, 58)
        out = B58[rem] + out
    return "1" * (len(raw) - len(raw.lstrip(b"\x00"))) + out


def _polymod(values):
    """Eigene, vom Produktionscode unabhaengige Umsetzung der CashAddr-Pruefsumme (Spezifikation)."""
    gen = [0x98F2BC8E61, 0x79B76D99E2, 0xF33E5FB3C4, 0xAE2EABE2A8, 0x1E4F43E470]
    chk = 1
    for v in values:
        top = chk >> 35
        chk = ((chk & 0x07FFFFFFFF) << 5) ^ v
        for i in range(5):
            if (top >> i) & 1:
                chk ^= gen[i]
    return chk ^ 1


def to5(data):
    acc = bits = 0
    out = []
    for v in data:
        acc = (acc << 8) | v
        bits += 8
        while bits >= 5:
            bits -= 5
            out.append((acc >> bits) & 31)
    if bits:
        out.append((acc << (5 - bits)) & 31)
    return out


def cashaddr(kind: str, payload: bytes, prefix: str = "ecash", version_byte: int | None = None) -> str:
    vb = version_byte if version_byte is not None else {"p2pkh": 0, "p2sh": 8}[kind]
    data = to5(bytes([vb]) + payload)
    expand = [ord(c) & 31 for c in prefix] + [0]
    pm = _polymod(expand + data + [0] * 8)
    chk = [(pm >> 5 * (7 - i)) & 31 for i in range(8)]
    return prefix + ":" + "".join(CHARSET[d] for d in data + chk)


HASH = bytes.fromhex("76a04053bda0a88bda5177b86a15c3b29f559873")


class SpecVectorsTest(unittest.TestCase):
    """Bekannte Vektoren aus der CashAddr-Spezifikation pruefen Decoder und Encoder."""

    def test_cashaddr_spec_vectors(self):
        self.assertEqual(A.cashaddr_decode("bitcoincash:qpm2qsznhks23z7629mms6s4cwef74vcwvy22gdx6a", "x"),
                         ("bitcoincash", "p2pkh", HASH))
        self.assertEqual(A.cashaddr_decode("bitcoincash:ppm2qsznhks23z7629mms6s4cwef74vcwvn0h829pq", "x"),
                         ("bitcoincash", "p2sh", HASH))
        self.assertEqual(A.cashaddr_encode("bitcoincash", "p2pkh", HASH), "bitcoincash:qpm2qsznhks23z7629mms6s4cwef74vcwvy22gdx6a")
        self.assertEqual(cashaddr("p2pkh", HASH, "bitcoincash"), "bitcoincash:qpm2qsznhks23z7629mms6s4cwef74vcwvy22gdx6a")
        self.assertEqual(cashaddr("p2sh", HASH, "bitcoincash"), "bitcoincash:ppm2qsznhks23z7629mms6s4cwef74vcwvn0h829pq")

    def test_base58_wiki_example(self):
        self.assertEqual(A.base58check_decode("16UwLL9Risc3QfPqBUvKofHmBQ7wMtjvM"),
                         (0, bytes.fromhex("010966776006953d5567439e5e39f86a0d273bee")))

    def test_base58_bad_checksum_and_chars(self):
        for bad in ("16UwLL9Risc3QfPqBUvKofHmBQ7wMtjvN", "16UwLL9Risc3QfPqBUvKofHmBQ7wMtjv0", "1", ""):
            with self.assertRaises(A.AddressError):
                A.base58check_decode(bad)

    def test_cashaddr_invalid(self):
        good = "bitcoincash:qpm2qsznhks23z7629mms6s4cwef74vcwvy22gdx6a"
        for bad in (good[:-1] + "b",                       # Pruefsumme
                    good[:-1],                             # zu kurz
                    "bitcoincash:Qpm2qsznhks23z7629mms6s4cwef74vcwvy22gdx6a",   # gemischte Schreibweise
                    "bitcoincash:qpm2qsznhks23z7629mms6s4cwef74vcwvy22gdx6b",
                    "bitcoincash:qpm2qsznhks23z7629mms6s4cwef74vcwvy22gdx6i",   # Zeichen ausserhalb des Alphabets
                    "bitcoincash:", ":qpm2", "qq"):
            with self.assertRaises(A.AddressError, msg=bad):
                A.cashaddr_decode(bad, "bitcoincash")

    def test_cashaddr_upper_case_is_allowed(self):
        up = "BITCOINCASH:QPM2QSZNHKS23Z7629MMS6S4CWEF74VCWVY22GDX6A"
        self.assertEqual(A.cashaddr_decode(up, "x")[2], HASH)


class ECashAddressTest(unittest.TestCase):
    def test_mainnet_p2pkh_and_p2sh_scripts(self):
        pk = A.decode_address(cashaddr("p2pkh", HASH), "main")
        self.assertEqual((pk.kind, pk.script), ("p2pkh", b"\x76\xa9\x14" + HASH + b"\x88\xac"))
        self.assertTrue(pk.address.startswith("ecash:q"))
        sh = A.decode_address(cashaddr("p2sh", HASH), "main")
        self.assertEqual((sh.kind, sh.script), ("p2sh", b"\xa9\x14" + HASH + b"\x87"))
        self.assertTrue(sh.address.startswith("ecash:p"))

    def test_prefix_is_optional_and_case_insensitive(self):
        full = cashaddr("p2pkh", HASH)
        self.assertEqual(A.decode_address(full.split(":")[1], "main").address, full)
        self.assertEqual(A.decode_address(full.upper(), "main").address, full)
        self.assertEqual(A.decode_address("  " + full + "\n", "main").address, full)

    def test_legacy_base58_still_works(self):
        pk = A.decode_address(b58encode(0, HASH), "main")
        self.assertEqual((pk.kind, pk.script), ("p2pkh", b"\x76\xa9\x14" + HASH + b"\x88\xac"))
        sh = A.decode_address(b58encode(5, HASH), "main")
        self.assertEqual((sh.kind, sh.script), ("p2sh", b"\xa9\x14" + HASH + b"\x87"))

    def test_testnet_and_regtest(self):
        self.assertEqual(A.decode_address(cashaddr("p2pkh", HASH, "ectest"), "test").kind, "p2pkh")
        self.assertEqual(A.decode_address(cashaddr("p2sh", HASH, "ecregtest"), "regtest").kind, "p2sh")
        self.assertEqual(A.decode_address(b58encode(111, HASH), "test").kind, "p2pkh")
        self.assertEqual(A.decode_address(b58encode(196, HASH), "regtest").kind, "p2sh")

    def test_wrong_network_is_reported(self):
        cases = [(cashaddr("p2pkh", HASH, "ectest"), "main"), (cashaddr("p2pkh", HASH), "test"),
                 (cashaddr("p2pkh", HASH, "ecregtest"), "main"), (b58encode(111, HASH), "main"),
                 (b58encode(0, HASH), "test")]
        for addr, net in cases:
            with self.assertRaises(A.AddressError) as ctx:
                A.decode_address(addr, net)
            self.assertIn("network", str(ctx.exception), addr)

    def test_bitcoin_cash_and_token_addresses_are_rejected(self):
        for addr in (cashaddr("p2pkh", HASH, "bitcoincash"), "etoken:qpm2qsznhks23z7629mms6s4cwef74vcwvy22gdx6a",
                     "BC1QW508D6QEJXTDG4Y5R3ZARVARY0C5XW7KV8F3T4"):
            with self.assertRaises(A.AddressError):
                A.decode_address(addr, "main")

    def test_unsupported_cashaddr_variants_are_rejected(self):
        for vb in (0x01, 0x03, 0x07, 0x10, 0x80):                     # andere Groesse, anderer Typ, reserviertes Bit
            with self.assertRaises(A.AddressError, msg=hex(vb)):
                A.decode_address(cashaddr("p2pkh", HASH, version_byte=vb), "main")
        with self.assertRaises(A.AddressError):
            A.decode_address(cashaddr("p2pkh", HASH[:19]), "main")       # Nutzlast zu kurz fuer das Groessenfeld

    def test_garbage_and_whitespace(self):
        good = cashaddr("p2pkh", HASH)
        for bad in ("", "   ", good[:-1], good + "x", "ecash: q", "q" + "1" * 30, None, 5):
            with self.assertRaises(A.AddressError, msg=repr(bad)):
                A.decode_address(bad, "main")
        with self.assertRaises(A.AddressError):
            A.decode_address(good, "signet")

    def test_legacy_wrong_version_is_rejected(self):
        with self.assertRaises(A.AddressError) as ctx:
            A.decode_address(b58encode(200, HASH), "main")
        self.assertIn("version byte", str(ctx.exception))

    def test_script_to_address_roundtrip(self):
        for kind in ("p2pkh", "p2sh"):
            t = A.decode_address(cashaddr(kind, HASH), "main")
            self.assertEqual(A.script_to_address(t.script, "main"), t.address)
        self.assertIsNone(A.script_to_address(b"\x6a\x01\x00", "main"))

    def test_script_from_cashaddr_needs_known_prefix(self):
        self.assertEqual(A.script_from_cashaddr(cashaddr("p2sh", HASH)), b"\xa9\x14" + HASH + b"\x87")
        for bad in (HASH.hex(), cashaddr("p2sh", HASH).split(":")[1], cashaddr("p2sh", HASH, "bitcoincash")):
            with self.assertRaises(A.AddressError):
                A.script_from_cashaddr(bad)


class VerifyWithNodeTest(unittest.TestCase):
    def setUp(self):
        self.target = A.decode_address(cashaddr("p2pkh", HASH), "main")

    def run_with(self, handler):
        with FakeNode() as fake:
            fake.handlers["validateaddress"] = handler
            return A.verify_with_node(RpcClient(fake.url, USER, PASSWORD, timeout=3), self.target)

    def test_confirmed(self):
        ok, why = self.run_with(lambda p: {"isvalid": True, "address": p[0], "scriptPubKey": self.target.script_hex,
                                           "isscript": False})
        self.assertTrue(ok, why)

    def test_script_mismatch_is_not_confirmed(self):
        ok, why = self.run_with(lambda p: {"isvalid": True, "scriptPubKey": "a914" + "00" * 20 + "87"})
        self.assertFalse(ok)
        self.assertIn("differs", why)

    def test_invalid_missing_field_and_errors(self):
        self.assertFalse(self.run_with(lambda p: {"isvalid": False, "error": "x"})[0])
        self.assertFalse(self.run_with(lambda p: {"isvalid": True})[0])
        self.assertFalse(self.run_with(lambda p: None)[0])

        def boom(p):
            raise FakeRpcError(-5, "bad")
        self.assertFalse(self.run_with(boom)[0])


if __name__ == "__main__":
    unittest.main()
