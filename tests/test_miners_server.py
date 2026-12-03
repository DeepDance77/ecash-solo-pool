import asyncio
import json
import unittest

from gbt_fixture import gbt
from xecpool.address import decode_address
from xecpool.job_factory import CoinbaseJobFactory
from xecpool.jobs import JobRegistry
from xecpool.miners import MinerRegistry, fanout
from xecpool.shares import ShareValidator
from xecpool.stratum_server import StratumConfig, StratumServer
from xecpool.template import parse_template
from xecpool.vardiff import VarDiffConfig, VarDiffController, VarDiffManager
from test_address import cashaddr
from test_shares import Client, HASH160


class Env:
    """Verdrahtung wie im Betrieb: Server-Ereignisse und Share-Datensaetze gehen per fanout an mehrere Verbraucher."""

    async def start(self, **server_kw):
        tpl = parse_template(gbt(bits="1d00ffff"))
        self.job = CoinbaseJobFactory(decode_address(cashaddr("p2pkh", HASH160), "main")).build(tpl, "00000abc", True, 1_700_000_000)
        self.reg = JobRegistry()
        self.reg.add(self.job)
        self.miners = MinerRegistry(cache_seconds=0)
        self.events = []
        self.server = StratumServer(StratumConfig(host="127.0.0.1", port=0, **server_kw), registry=self.reg,
                                    on_event=fanout(self.miners.on_event, self.events.append))
        self.vardiff = VarDiffManager(self.server, VarDiffController(
            VarDiffConfig(mode="fixed", start_difficulty=1e-10, min_difficulty=1e-10, max_difficulty=None)))
        validator = ShareValidator(self.reg, on_share=fanout(self.miners.on_share, self.vardiff.on_share))
        self.server.share_handler = validator
        await self.server.start()
        self.clients = []
        return self

    async def miner(self, worker, agent="bitaxe/2.0", authorize=True):
        r, w = await asyncio.open_connection("127.0.0.1", self.server.port)
        c = Client(r, w)
        self.clients.append(c)
        c.worker, c.n = worker, 0
        await c.call("mining.subscribe", [agent], 1)
        if authorize:
            await c.call("mining.authorize", [worker, "x"], 2)
        return c

    async def share(self, c, job_id=None):
        c.n += 1
        return await c.call("mining.submit", [c.worker, job_id or self.job.job_id, f"{c.n:08x}",
                                              f"{self.job.ntime:08x}", f"{c.n:08x}"], 100 + c.n)

    async def settle(self):
        await asyncio.sleep(0.15)

    async def stop(self):
        for c in self.clients:
            c.w.close()
        await self.server.stop()


class MinerManagementTest(unittest.IsolatedAsyncioTestCase):
    async def test_miners_are_detected_and_counted_from_real_traffic(self):
        env = await Env().start()
        try:
            a = await env.miner("Paddr.rigA", "cgminer/4.10")
            b = await env.miner("Paddr.rigB")
            for _ in range(5):
                self.assertTrue((await env.share(a))["result"])
            for _ in range(4):
                self.assertTrue((await env.share(b))["result"])
            self.assertEqual((await env.share(a, job_id="nonexistent"))["error"][0], 21)
            await env.settle()
            rows = {r["worker"]: r for r in env.miners.snapshot()}
            self.assertEqual(set(rows), {"rigA", "rigB"})
            ra, rb = rows["rigA"], rows["rigB"]
            self.assertEqual((ra["status"], ra["ip"], ra["address"], ra["sessions"]), ("online", "127.0.0.1", "Paddr", 1))
            self.assertEqual((ra["accepted"], ra["rejected"], rb["accepted"], rb["rejected"]), (5, 1, 4, 0))
            self.assertEqual(ra["rejected_by_reason"], {"unknown-job": 1})
            self.assertEqual((ra["user_agent"], rb["user_agent"]), ("cgminer/4.10", "bitaxe/2.0"))
            self.assertEqual(ra["share_difficulty"], 1e-10)
            self.assertEqual(ra["hashrate"]["1m"]["shares"], 5)
            self.assertIsNotNone(ra["hashrate"]["1m"]["hashrate"])
            self.assertTrue(ra["hashrate"]["1m"]["partial"])
            self.assertTrue(ra["hashrate_is_estimate"])
            self.assertIsNotNone(ra["last_share_at"])
            t = env.miners.totals()
            self.assertEqual((t["miners_online"], t["accepted"], t["rejected"]), (2, 9, 1))
        finally:
            await env.stop()

    async def test_offline_marking_drop_counter_and_reconnect(self):
        env = await Env().start()
        try:
            b = await env.miner("Paddr.rigB")
            for _ in range(3):
                await env.share(b)
            b.w.close()
            for _ in range(100):
                if not env.server.sessions:
                    break
                await asyncio.sleep(0.02)
            await env.settle()
            row = env.miners.get("rigB")
            self.assertEqual((row["status"], row["online"], row["disconnects"], row["last_disconnect_reason"]), ("offline", False, 1, "eof"))
            self.assertEqual(env.miners.totals()["miners_offline"], 1)
            self.assertEqual(row["accepted"], 3)                        # bleibt sichtbar
            b2 = await env.miner("Paddr.rigB")
            await env.share(b2)
            await env.settle()
            row = env.miners.get("rigB")
            self.assertEqual((row["status"], row["connects"], row["disconnects"], row["accepted"]), ("online", 2, 1, 4))
            self.assertEqual(len(env.miners.snapshot()), 1)
        finally:
            await env.stop()

    async def test_failed_authorize_is_logged_without_creating_a_miner(self):
        env = await Env().start()
        try:
            c = await env.miner("bad name!", authorize=False)
            r = await c.call("mining.authorize", ["bad name!", "x"], 9)
            self.assertEqual(r["error"][0], 24)
            await env.settle()
            self.assertEqual(env.miners.snapshot(), [])
            last = env.miners.recent_attempts()[0]
            self.assertEqual((last["outcome"], last["username"], last["ip"]), ("auth_failed", "bad name!", "127.0.0.1"))
        finally:
            await env.stop()

    async def test_rejected_connection_is_logged(self):
        env = await Env().start(max_connections=1, max_connections_per_ip=5)
        try:
            await env.miner("Paddr.first")
            r, w = await asyncio.open_connection("127.0.0.1", env.server.port)
            await asyncio.sleep(0.15)
            w.close()
            self.assertIn("rejected_limit", [a["outcome"] for a in env.miners.recent_attempts()])
        finally:
            await env.stop()

    async def test_vardiff_and_registry_both_receive_every_share(self):
        env = await Env().start()
        try:
            a = await env.miner("Paddr.rigA")
            for _ in range(6):
                await env.share(a)
            await env.settle()
            self.assertEqual(env.miners.get("rigA")["accepted"], 6)
            st = next(iter(env.vardiff.controller.states.values()))
            self.assertEqual(st.total_shares, 6)
        finally:
            await env.stop()

    async def test_snapshot_is_json_serialisable_with_live_data(self):
        env = await Env().start()
        try:
            a = await env.miner("Paddr.rigA")
            await env.share(a)
            await env.settle()
            json.dumps(env.miners.snapshot())
            json.dumps(env.miners.totals())
            json.dumps(env.miners.recent_attempts())
        finally:
            await env.stop()


if __name__ == "__main__":
    unittest.main()
