import unittest

from xecpool import protocol as P


class ParseTest(unittest.TestCase):
    def test_valid(self):
        m = P.parse_message(b'{"id":1,"method":"mining.subscribe","params":[]}\n')
        self.assertEqual(m["method"], "mining.subscribe")

    def test_invalid_inputs(self):
        for bad in (b"", b"   \n", b"not json\n", b"[1,2]\n", b'"str"\n', b"\xff\xfe\n", b"123\n", b"null\n"):
            with self.assertRaises(P.ProtocolError, msg=bad):
                P.parse_message(bad)

    def test_message_id(self):
        self.assertEqual(P.message_id({"id": 5}), 5)
        self.assertEqual(P.message_id({"id": "a"}), "a")
        self.assertIsNone(P.message_id({}))
        for bad in ({"id": [1]}, {"id": {"a": 1}}, {"id": True}, {"id": 1.5}):
            with self.assertRaises(P.ProtocolError):
                P.message_id(bad)

    def test_params(self):
        self.assertEqual(P.message_params({}), [])
        self.assertEqual(P.message_params({"params": None}), [])
        with self.assertRaises(P.ProtocolError):
            P.message_params({"params": {"a": 1}})

    def test_parse_hex(self):
        self.assertEqual(P.parse_hex("0aFF", 2, "x"), b"\x0a\xff")
        for bad in ("0a", "zz00", "0aff00", 5, None, "0a ff"):
            with self.assertRaises(P.ProtocolError):
                P.parse_hex(bad, 2, "x")


class PrevhashTest(unittest.TestCase):
    DISPLAY = "000102030405060708090a0b0c0d0e0f101112131415161718191a1b1c1d1e1f"

    def test_words_in_reverse_order(self):
        self.assertEqual(P.prevhash_to_stratum(self.DISPLAY),
                         "1c1d1e1f18191a1b1415161710111213" "0c0d0e0f08090a0b0405060700010203")

    def test_miner_side_reconstruction_gives_header_bytes(self):
        # Header-Bytes sind die Anzeige-Bytes umgedreht (Core: uint256 little-endian).
        header_prev = bytes.fromhex(self.DISPLAY)[::-1]
        stratum = P.prevhash_to_stratum(self.DISPLAY)
        self.assertEqual(P.stratum_prevhash_to_header_bytes(stratum), header_prev)

    def test_roundtrip_many(self):
        import os
        for _ in range(50):
            raw = os.urandom(32)
            st = P.prevhash_to_stratum(raw.hex())
            self.assertEqual(P.stratum_prevhash_to_header_bytes(st), raw[::-1])

    def test_rejects_wrong_length(self):
        with self.assertRaises(ValueError):
            P.prevhash_to_stratum("00" * 31)


class UserTest(unittest.TestCase):
    def test_forms(self):
        self.assertEqual(P.parse_user("PabcDEF.rig1"), ("PabcDEF", "rig1"))
        self.assertEqual(P.parse_user("worker1"), (None, "worker1"))
        self.assertEqual(P.parse_user("Padr."), ("Padr", "default"))
        self.assertEqual(P.parse_user("Padr.a.b"), ("Padr", "a.b"))

    def test_invalid(self):
        for bad in ("", "a b", "x;rm -rf", "a\nb", "x" * 129, ".worker", None, 5, "Padr." + "w" * 65, "ä"):
            with self.assertRaises(P.ProtocolError, msg=repr(bad)) as ctx:
                P.parse_user(bad)
            self.assertEqual(ctx.exception.code, P.ERR_UNAUTHORIZED)


class VersionRollingTest(unittest.TestCase):
    def test_full_mask(self):
        r = P.negotiate_version_rolling(P.BIP320_VERSION_MASK, [["version-rolling"], {"version-rolling.mask": "ffffffff", "version-rolling.min-bit-count": 2}])
        self.assertEqual(r, {"version-rolling": True, "version-rolling.mask": "1fffe000"})

    def test_intersection(self):
        r = P.negotiate_version_rolling(P.BIP320_VERSION_MASK, [["version-rolling"], {"version-rolling.mask": "00ff0000"}])
        self.assertEqual(r["version-rolling.mask"], "00ff0000")

    def test_disjoint_or_too_few_bits(self):
        self.assertEqual(P.negotiate_version_rolling(P.BIP320_VERSION_MASK, [["version-rolling"], {"version-rolling.mask": "e0000000"}]), {"version-rolling": False})
        self.assertEqual(P.negotiate_version_rolling(P.BIP320_VERSION_MASK, [["version-rolling"], {"version-rolling.mask": "00006000", "version-rolling.min-bit-count": 3}]), {"version-rolling": False})

    def test_garbage(self):
        self.assertEqual(P.negotiate_version_rolling(P.BIP320_VERSION_MASK, [["version-rolling"], {"version-rolling.mask": "zz"}]), {"version-rolling": False})
        self.assertEqual(P.negotiate_version_rolling(P.BIP320_VERSION_MASK, [["version-rolling"]])["version-rolling"], True)

    def test_mask_never_touches_top_bits_or_low_bits(self):
        r = P.negotiate_version_rolling(P.BIP320_VERSION_MASK, [["version-rolling"], {"version-rolling.mask": "ffffffff"}])
        mask = int(r["version-rolling.mask"], 16)
        self.assertEqual(mask & 0xE0001FFF, 0)  # Bits 0-12 und 29-31 bleiben unveraendert (eCash: Basisversion 6)


class DifficultyFormatTest(unittest.TestCase):
    def test_format(self):
        self.assertEqual(P.format_difficulty(256.0), 256)
        self.assertIsInstance(P.format_difficulty(256.0), int)
        self.assertEqual(P.format_difficulty(0.5), 0.5)

    def test_invalid(self):
        for bad in (0, -1, float("nan"), float("inf"), "1", None, True):
            with self.assertRaises(ValueError):
                P.format_difficulty(bad)


if __name__ == "__main__":
    unittest.main()
