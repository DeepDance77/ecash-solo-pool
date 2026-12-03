"""Der Selbsttest des Regtest-Skripts (scripts/regtest_e2e.py) laeuft gegen die simulierte Node durch."""
import contextlib
import io
import logging
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))


class RegtestScriptSelftest(unittest.TestCase):
    def test_selftest_passes_and_checks_everything(self):
        import regtest_e2e
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = regtest_e2e.main(["--selftest", "--blocks", "1"])
        logging.getLogger("xecpool").setLevel(logging.NOTSET)
        out = buf.getvalue()
        self.assertEqual(code, 0, out)
        for needle in ("Hash laut Node == selbst berechneter Hash", "Coinbase zahlt an die konfigurierte Adresse", "Merkle-Wurzel stimmt",
                       "Fehlerfall tampered-merkle", "die Blockhoehe unveraendert", "Coinbase enthaelt Pflichtausgabe minerfund",
                       "Coinbase enthaelt Pflichtausgabe stakingrewards"):
            self.assertIn(needle, out)
        self.assertNotIn("FEHLER", out)

    def test_refuses_non_regtest_chain(self):
        import regtest_e2e
        from fake_node import FakeNode, USER, PASSWORD, synced_node
        from xeccommon.rpc import RpcClient
        import asyncio
        import tempfile
        with FakeNode() as fake, tempfile.TemporaryDirectory() as d:
            synced_node(fake, chain="main")
            rpc = RpcClient(fake.url, USER, PASSWORD, timeout=5)
            with contextlib.redirect_stdout(io.StringIO()):
                rep = asyncio.run(regtest_e2e.run(rpc, 1, d, rpc))
        self.assertFalse(rep.ok)
        self.assertEqual(len(rep.rows), 1)                       # bricht sofort ab, startet den Pool nicht


if __name__ == "__main__":
    unittest.main()
