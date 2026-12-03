import hashlib
import os
import random
import unittest

from xecpool.merkle import (display_to_internal, dsha256, internal_to_display, merkle_branch, merkle_root,
                            root_from_branch)


def leaves(n):
    return [os.urandom(32) for _ in range(n)]


class MerkleTest(unittest.TestCase):
    def test_dsha256_matches_hashlib(self):
        self.assertEqual(dsha256(b"abc"), hashlib.sha256(hashlib.sha256(b"abc").digest()).digest())
        # bekannter Wert: SHA256d("hello")
        self.assertEqual(dsha256(b"hello").hex(), "9595c9df90075148eb06860365df33584b75bff782a510c6cd4883a419833d50")

    def test_single_hash_is_root(self):
        h = os.urandom(32)
        self.assertEqual(merkle_root([h]), h)
        self.assertEqual(merkle_branch([]), [])
        self.assertEqual(root_from_branch(h, []), h)

    def test_three_leaves_by_hand(self):
        a, b, c = leaves(3)
        expected = dsha256(dsha256(a + b) + dsha256(c + c))   # ungerade: letztes Element verdoppeln
        self.assertEqual(merkle_root([a, b, c]), expected)

    def test_branch_fold_equals_full_tree_for_all_sizes(self):
        rng = random.Random(7)
        for n in list(range(1, 70)) + [127, 128, 129, 255, 256, 257]:
            hashes = [bytes(rng.getrandbits(8) for _ in range(32)) for _ in range(n)]
            coinbase, rest = hashes[0], hashes[1:]
            branch = merkle_branch(rest)
            self.assertEqual(root_from_branch(coinbase, branch), merkle_root(hashes), f"n={n}")

    def test_branch_length_is_ceil_log2(self):
        for n_tx, expected in ((0, 0), (1, 1), (2, 2), (3, 2), (4, 3), (7, 3), (8, 4)):
            self.assertEqual(len(merkle_branch(leaves(n_tx))), expected, n_tx)

    def test_changing_coinbase_changes_root_but_not_branch(self):
        rest = leaves(5)
        branch = merkle_branch(rest)
        r1 = root_from_branch(os.urandom(32), branch)
        r2 = root_from_branch(os.urandom(32), branch)
        self.assertNotEqual(r1, r2)
        self.assertEqual(branch, merkle_branch(rest))

    def test_display_internal_conversion(self):
        disp = "00" * 31 + "01"
        self.assertEqual(display_to_internal(disp), b"\x01" + b"\x00" * 31)
        self.assertEqual(internal_to_display(display_to_internal(disp)), disp)
        for bad in ("00" * 31, "zz" * 32):
            with self.assertRaises(ValueError):
                display_to_internal(bad)

    def test_empty_rejected(self):
        with self.assertRaises(ValueError):
            merkle_root([])


if __name__ == "__main__":
    unittest.main()
