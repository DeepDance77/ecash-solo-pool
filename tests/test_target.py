"""Vektoren aus eCash Core src/test/arith_uint256_tests.cpp (bignum_SetCompact)."""
import unittest

from xecpool.target import (DIFF1_TARGET, POW_LIMIT, check_pow_bits, compact_to_target, core_difficulty,
                            difficulty_from_target, target_hex, target_to_compact)

Z = "0" * 64


def h(n):
    return f"{n:064x}"


# (nCompact, erwartetes GetHex, GetCompact(), negativ, overflow)  -- 1:1 aus dem Core-Test
CORE_VECTORS = [
    (0x00000000, Z, 0, False, False),
    (0x00123456, Z, 0, False, False),
    (0x01003456, Z, 0, False, False),
    (0x02000056, Z, 0, False, False),
    (0x03000000, Z, 0, False, False),
    (0x04000000, Z, 0, False, False),
    (0x00923456, Z, 0, False, False),
    (0x01803456, Z, 0, False, False),
    (0x02800056, Z, 0, False, False),
    (0x03800000, Z, 0, False, False),
    (0x04800000, Z, 0, False, False),
    (0x01123456, h(0x12), 0x01120000, False, False),
    (0x01FEDCBA, h(0x7E), None, True, False),   # GetCompact(true) == 0x01fe0000
    (0x02123456, h(0x1234), 0x02123400, False, False),
    (0x03123456, h(0x123456), 0x03123456, False, False),
    (0x04123456, h(0x12345600), 0x04123456, False, False),
    (0x04923456, h(0x12345600), None, True, False),  # GetCompact(true) == 0x04923456
    (0x05009234, h(0x92340000), 0x05009234, False, False),
    (0x20123456, "123456" + "0" * 58, 0x20123456, False, False),
]


class CompactTest(unittest.TestCase):
    def test_core_vectors(self):
        for n, hexval, compact, neg, ovf in CORE_VECTORS:
            c = compact_to_target(n)
            self.assertEqual(target_hex(c.target), hexval, hex(n))
            self.assertEqual(c.negative, neg, hex(n))
            self.assertEqual(c.overflow, ovf, hex(n))
            if compact is not None:
                self.assertEqual(target_to_compact(c.target), compact, hex(n))

    def test_core_vectors_with_negative_flag(self):
        self.assertEqual(target_to_compact(0x7E, True), 0x01FE0000)
        self.assertEqual(target_to_compact(0x12345600, True), 0x04923456)

    def test_value_0x80(self):
        self.assertEqual(target_to_compact(0x80), 0x02008000)

    def test_overflow_vector(self):
        c = compact_to_target(0xFF123456)
        self.assertFalse(c.negative)
        self.assertTrue(c.overflow)

    def test_diff1(self):
        self.assertEqual(compact_to_target(0x1D00FFFF).target, DIFF1_TARGET)
        self.assertEqual(target_hex(DIFF1_TARGET), "00000000ffff" + "0" * 52)

    def test_roundtrip_compact_values(self):
        for n in (0x1D00FFFF, 0x1B0404CB, 0x207FFFFF, 0x1C0FFFF0, 0x03123456):
            self.assertEqual(target_to_compact(compact_to_target(n).target), n)

    def test_rejects_non_uint32(self):
        with self.assertRaises(ValueError):
            compact_to_target(1 << 32)


class PowBitsTest(unittest.TestCase):
    def test_powlimit_values(self):
        self.assertEqual(target_hex(POW_LIMIT["main"]), "00000000" + "f" * 56)
        self.assertEqual(target_hex(POW_LIMIT["test"]), "00000000" + "f" * 56)
        self.assertEqual(target_hex(POW_LIMIT["regtest"]), "7" + "f" * 63)

    def test_valid_and_invalid(self):
        main = POW_LIMIT["main"]
        self.assertEqual(check_pow_bits(0x1D00FFFF, main), (True, "ok"))
        self.assertEqual(check_pow_bits(0x1E00FFFF, main), (False, "above-powlimit"))
        self.assertEqual(check_pow_bits(0x1D80FFFF, main), (False, "negative"))
        self.assertEqual(check_pow_bits(0x00000000, main), (False, "zero"))
        self.assertEqual(check_pow_bits(0xFF123456, main), (False, "overflow"))
        self.assertEqual(check_pow_bits(0x207FFFFF, POW_LIMIT["regtest"]), (True, "ok"))
        self.assertFalse(check_pow_bits(0x207FFFFF, main)[0])


class DifficultyTest(unittest.TestCase):
    def test_core_difficulty_reference_points(self):
        self.assertEqual(core_difficulty(0x1D00FFFF), 1.0)
        self.assertEqual(core_difficulty(0x1C00FFFF), 256.0)
        # Bitcoin Block 32256: Difficulty 16307.420938523983 (weit verbreiteter Referenzwert)
        self.assertAlmostEqual(core_difficulty(0x1B0404CB), 16307.420938523983, places=6)

    def test_exact_and_core_agree(self):
        for n in (0x1D00FFFF, 0x1B0404CB, 0x1C0FFFF0):
            exact = difficulty_from_target(compact_to_target(n).target)
            self.assertAlmostEqual(exact / core_difficulty(n), 1.0, places=9)

    def test_diff1_is_one(self):
        self.assertEqual(difficulty_from_target(DIFF1_TARGET), 1.0)

    def test_zero_target_rejected(self):
        with self.assertRaises(ValueError):
            difficulty_from_target(0)


if __name__ == "__main__":
    unittest.main()
