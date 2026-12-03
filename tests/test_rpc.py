import os
import tempfile
import unittest

from fake_node import FakeNode, FakeRpcError, PASSWORD, USER
from xeccommon.rpc import (RPC_IN_WARMUP, RpcAuthError, RpcClient,
                           RpcConnectionError, RpcError, RpcWarmup, load_env_file)


class RpcClientTest(unittest.TestCase):
    def test_success_and_params(self):
        with FakeNode() as fake:
            fake.handlers["echo"] = lambda p: p
            c = RpcClient(fake.url, USER, PASSWORD)
            self.assertEqual(c.call("echo", [1, "a"]), [1, "a"])
            self.assertEqual(fake.calls[-1], ("echo", [1, "a"]))

    def test_wrong_password_is_auth_error(self):
        with FakeNode() as fake:
            c = RpcClient(fake.url, USER, "wrong")
            with self.assertRaises(RpcAuthError):
                c.call("getblockchaininfo")

    def test_submitblock_checkblock_failure_is_error_minus_100(self):
        """eCash: fehlgeschlagener CheckBlock() = RPC-Fehler -100, kein String-Ergebnis."""
        with FakeNode() as fake:
            def bad(_p):
                raise FakeRpcError(-22, "Block decode failed")
            fake.handlers["submitblock"] = bad
            c = RpcClient(fake.url, USER, PASSWORD)
            with self.assertRaises(RpcError) as ctx:
                c.call("submitblock", ["00"])
            self.assertEqual(ctx.exception.code, -22)
            self.assertNotIsInstance(ctx.exception, RpcWarmup)

    def test_submitblock_null_result_is_returned_as_none(self):
        with FakeNode() as fake:
            fake.handlers["submitblock"] = lambda p: None
            self.assertIsNone(RpcClient(fake.url, USER, PASSWORD).call("submitblock", ["00"]))

    def test_submitblock_string_result_is_returned(self):
        with FakeNode() as fake:
            fake.handlers["submitblock"] = lambda p: "inconclusive"
            self.assertEqual(RpcClient(fake.url, USER, PASSWORD).call("submitblock", ["00"]), "inconclusive")

    def test_warmup(self):
        with FakeNode() as fake:
            def warm(_p):
                raise FakeRpcError(RPC_IN_WARMUP, "Loading block index...")
            fake.handlers["getblockchaininfo"] = warm
            with self.assertRaises(RpcWarmup):
                RpcClient(fake.url, USER, PASSWORD).call("getblockchaininfo")

    def test_unknown_method_is_rpc_error(self):
        with FakeNode() as fake:
            with self.assertRaises(RpcError) as ctx:
                RpcClient(fake.url, USER, PASSWORD).call("nope")
            self.assertEqual(ctx.exception.code, -32601)

    def test_connection_refused(self):
        c = RpcClient("http://127.0.0.1:1/", USER, PASSWORD, timeout=1)
        with self.assertRaises(RpcConnectionError):
            c.call("getblockchaininfo")

    def test_secrets_not_leaked(self):
        c = RpcClient("http://127.0.0.1:1/", USER, PASSWORD, timeout=1)
        self.assertNotIn(PASSWORD, repr(c))
        try:
            c.call("x")
        except RpcConnectionError as exc:
            self.assertNotIn(PASSWORD, str(exc))

    def test_env_file_credentials(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "rpc.env")
            with open(p, "w") as fh:
                fh.write("# kommentar\nRPC_USER=xecpool\nRPC_PASSWORD=abc123\nRPC_PORT=8332\n")
            self.assertEqual(load_env_file(p)["RPC_PASSWORD"], "abc123")
            c = RpcClient.from_env_file(p, "node")
            self.assertEqual(c.url, "http://node:8332/")

    def test_async_call(self):
        import asyncio
        with FakeNode() as fake:
            fake.handlers["echo"] = lambda p: "pong"
            c = RpcClient(fake.url, USER, PASSWORD)
            self.assertEqual(asyncio.run(c.acall("echo")), "pong")


if __name__ == "__main__":
    unittest.main()
