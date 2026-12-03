import unittest

from fake_node import FakeNode, FakeRpcError, PASSWORD, USER, synced_node
from xeccommon.rpc import RPC_IN_WARMUP, RpcClient
from app.node_status import fetch_node_status

NOW = 1_000_300


def client(fake):
    return RpcClient(fake.url, USER, PASSWORD, timeout=2)


class NodeStatusTest(unittest.TestCase):
    def test_synced_mainnet(self):
        with FakeNode() as fake:
            synced_node(fake)
            s = fetch_node_status(client(fake), now=NOW)
            self.assertEqual(s.state, "synced")
            self.assertTrue(s.mining_ready)
            self.assertEqual((s.blocks, s.headers, s.peers), (1000, 1000, 8))
            self.assertEqual(s.tip_age_seconds, 300)
            self.assertEqual(s.sync_percent_estimate, 99.99)
            self.assertEqual(s.degraded, [])

    def test_difficulty_and_hashrate_are_display_values(self):
        with FakeNode() as fake:
            synced_node(fake)
            s = fetch_node_status(client(fake), now=NOW)
            self.assertEqual(s.difficulty_tip, 12.5)
            self.assertEqual(s.network_hashps, 1.5e12)
            self.assertEqual(s.network_ghps, 1500.0)

    def test_next_target_not_invented(self):
        with FakeNode() as fake:
            synced_node(fake)
            s = fetch_node_status(client(fake), now=NOW)
            self.assertIsNone(s.next_bits)
            self.assertIsNone(s.next_target)
            self.assertIsNone(s.next_reward_units)

    def test_initial_block_download(self):
        with FakeNode() as fake:
            synced_node(fake, blocks=400, headers=1000, ibd=True)
            s = fetch_node_status(client(fake), now=NOW)
            self.assertEqual(s.state, "syncing")
            self.assertFalse(s.mining_ready)
            self.assertEqual(s.sync_blocks_percent, 40.0)

    def test_no_peers_on_main_blocks_mining(self):
        with FakeNode() as fake:
            synced_node(fake, peers=0)
            s = fetch_node_status(client(fake), now=NOW)
            self.assertEqual(s.state, "no_peers")
            self.assertFalse(s.mining_ready)

    def test_no_peers_on_regtest_still_ready(self):
        with FakeNode() as fake:
            synced_node(fake, chain="regtest", peers=0)
            s = fetch_node_status(client(fake), now=NOW)
            self.assertTrue(s.mining_ready)

    def test_warmup(self):
        with FakeNode() as fake:
            def warm(_p):
                raise FakeRpcError(RPC_IN_WARMUP, "Verifying blocks...")
            fake.handlers["getblockchaininfo"] = warm
            s = fetch_node_status(client(fake), now=NOW)
            self.assertEqual(s.state, "starting")
            self.assertFalse(s.mining_ready)

    def test_auth_error(self):
        with FakeNode() as fake:
            s = fetch_node_status(RpcClient(fake.url, USER, "bad", timeout=2), now=NOW)
            self.assertEqual(s.state, "auth_error")

    def test_offline(self):
        s = fetch_node_status(RpcClient("http://127.0.0.1:1/", USER, PASSWORD, timeout=1), now=NOW)
        self.assertEqual(s.state, "offline")
        self.assertFalse(s.mining_ready)

    def test_optional_failures_are_degraded_not_fatal(self):
        with FakeNode() as fake:
            synced_node(fake)
            del fake.handlers["getmininginfo"]
            s = fetch_node_status(client(fake), now=NOW)
            self.assertEqual(s.state, "synced")
            self.assertIn("getmininginfo", s.degraded)
            self.assertIsNone(s.network_hashps)

    def test_to_dict_is_json_serialisable(self):
        import json
        with FakeNode() as fake:
            synced_node(fake)
            json.dumps(fetch_node_status(client(fake), now=NOW).to_dict())


if __name__ == "__main__":
    unittest.main()
