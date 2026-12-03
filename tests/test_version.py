import os, sys, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import check_version


class VersionTest(unittest.TestCase):
    def test_all_versions_consistent(self):
        self.assertEqual(check_version.check(), [])

    def test_tag_mismatch_detected(self):
        self.assertTrue(check_version.check("v9.9.9"))
        self.assertEqual(check_version.check("v" + check_version.versions()["VERSION"]), [])


if __name__ == "__main__":
    unittest.main()
