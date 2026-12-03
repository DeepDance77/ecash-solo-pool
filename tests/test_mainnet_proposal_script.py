"""scripts/mainnet_proposal_check.py und scripts/gbt_dump.py gegen die simulierte Node: Ablauf, Gegenproben und Verweigerung bei falschem Netz.
Die simulierte Node ersetzt NICHT die echte eCash-Node; sie zeigt nur, dass die Skripte korrekt aufgebaut sind."""
import contextlib
import io
import os
import struct
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

from block_decoder import decode_block                               # noqa: E402
from fake_node import FakeNode, PASSWORD, USER, synced_node          # noqa: E402
from gbt_fixture import gbt                                          # noqa: E402
from test_address import cashaddr                                    # noqa: E402
from xeccommon.rpc import RpcClient                                  # noqa: E402
from xecpool.template import parse_template                          # noqa: E402

ADDR = cashaddr("p2pkh", bytes(range(20)))


def run_script(chain="main", required="coinbasetxn", enforce_outputs=False):
    import mainnet_proposal_check as m
    seen = []
    tpl = gbt(required=required)
    need = len(parse_template(tpl).required_outputs) + 1

    def template(p):
        if p and p[0].get("mode") == "proposal":
            raw = bytes.fromhex(p[0]["data"])
            seen.append(raw)
            version, prev, merkle, t, bits, nonce = struct.unpack("<i32s32sIII", raw[:80])
            if merkle == bytes(32):
                return "bad-txnmrklroot"
            if prev[::-1].hex() != tpl["previousblockhash"]:
                return "inconclusive-not-best-prevblk"
            if enforce_outputs and len(decode_block(raw)["vtx"][0]["vout"]) < need:
                return "bad-cb-minerfund"
            return None
        return tpl
    with FakeNode() as fake:
        synced_node(fake, chain=chain)
        fake.handlers["getblocktemplate"] = template
        rpc = RpcClient(fake.url, USER, PASSWORD, timeout=5)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = m.main(["--address", ADDR], rpc=rpc)
    return code, buf.getvalue(), seen


class MainnetProposalScriptTest(unittest.TestCase):
    def test_passes_and_never_submits(self):
        code, out, seen = run_script()
        self.assertEqual(code, 0, out)
        self.assertIn("GUELTIG", out)
        self.assertIn("Gegenprobe (falsche Merkle-Wurzel) wird abgelehnt", out)
        self.assertIn("Gegenprobe (falscher Vorgaengerhash) wird abgelehnt", out)
        self.assertIn("Pflichtausgabe minerfund", out)
        self.assertIn("Pflichtausgabe stakingrewards", out)
        self.assertEqual(len(seen), 4)                       # Pool-Block, zwei Gegenproben, Variante ohne Pflichtausgaben - nie submitblock

    def test_reports_whether_the_node_enforces_required_outputs(self):
        _, out, _ = run_script(enforce_outputs=False)
        self.assertIn("AKZEPTIERT", out)
        code, out, _ = run_script(enforce_outputs=True)
        self.assertEqual(code, 0, out)                       # die Gegenprobe ist nur Information
        self.assertIn("ABGELEHNT: bad-cb-minerfund", out)

    def test_template_without_required_outputs(self):
        code, out, seen = run_script(required=None)
        self.assertEqual(code, 0, out)
        self.assertIn("nennt keine Pflichtausgaben", out)
        self.assertEqual(len(seen), 3)

    def test_failing_pool_block_is_an_error(self):
        import mainnet_proposal_check as m
        tpl = gbt()
        with FakeNode() as fake:
            synced_node(fake)
            fake.handlers["getblocktemplate"] = lambda p: "bad-cb-amount" if p and p[0].get("mode") == "proposal" else tpl
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                code = m.main(["--address", ADDR], rpc=RpcClient(fake.url, USER, PASSWORD, timeout=5))
        self.assertEqual(code, 1)
        self.assertIn("ABGELEHNT: bad-cb-amount", buf.getvalue())

    def test_refuses_other_networks(self):
        code, out, seen = run_script(chain="regtest")
        self.assertEqual(code, 1)
        self.assertEqual(seen, [])


class GbtDumpScriptTest(unittest.TestCase):
    def test_dump_shows_raw_answer_and_parse_result(self):
        import gbt_dump
        for required, expect in (("coinbasetxn", "Pflichtausgabe stakingrewards"), ("simple", "Pflichtausgabe minerfund")):
            with FakeNode() as fake:
                synced_node(fake)
                fake.handlers["getnetworkinfo"] = lambda p: {"subversion": "/Bitcoin ABC:0.34.6/", "connections": 8}
                fake.handlers["getblocktemplate"] = lambda p: gbt(required=required, txs=(1,))
                path = os.path.join(ROOT, "tests", "_tmp_creds.env")
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write(f"RPC_USER={USER}\nRPC_PASSWORD={PASSWORD}\nRPC_PORT={fake.port}\n")
                os.environ["NODE_HOST"] = "127.0.0.1"
                gbt_dump.creds.__defaults__ = (path,)
                buf = io.StringIO()
                try:
                    with contextlib.redirect_stdout(buf):
                        code = gbt_dump.main()
                finally:
                    os.remove(path)
                    os.environ.pop("NODE_HOST", None)
            out = buf.getvalue()
            self.assertEqual(code, 0, out)
            self.assertIn("JA.", out)
            self.assertIn(expect, out)
            self.assertNotIn(PASSWORD, out)
            self.assertIn("<1 Transaktionen>", out)


if __name__ == "__main__":
    unittest.main()
