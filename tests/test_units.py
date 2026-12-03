import unittest
from xeccommon.units import COIN, format_xec, parse_xec


class UnitsTest(unittest.TestCase):
    def test_constants_are_two_decimals(self):
        self.assertEqual(COIN, 100)               # 1 XEC = 100 Satoshi

    def test_format(self):
        self.assertEqual(format_xec(50 * COIN), "50")
        self.assertEqual(format_xec(312_500_000), "3125000")
        self.assertEqual(format_xec(150), "1.5")
        self.assertEqual(format_xec(1), "0.01")
        self.assertEqual(format_xec(0), "0")
        self.assertEqual(format_xec(-225), "-2.25")

    def test_parse_roundtrip(self):
        for units in (0, 1, 99, 100, 5_000, 312_500_000, 123_456_789):
            self.assertEqual(parse_xec(format_xec(units)), units)

    def test_parse_rejects_bad_input(self):
        for bad in ("", "abc", "1.2.3", "0.001", "1e6"):
            with self.assertRaises(ValueError):
                parse_xec(bad)

    def test_format_rejects_float(self):
        with self.assertRaises(TypeError):
            format_xec(1.5)


if __name__ == "__main__":
    unittest.main()
