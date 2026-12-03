import asyncio
import json
import unittest

from gbt_fixture import gbt
from xecpool.address import decode_address
from xecpool.job_factory import CoinbaseJobFactory
from xecpool.jobs import JobRegistry
from xecpool.session import Session
from xecpool.shares import ShareValidator
from xecpool.stratum_server import StratumConfig, StratumServer, SubmitParams
from xecpool.template import parse_template
from xecpool.vardiff import Change, VarDiffConfig, VarDiffController, VarDiffManager
from test_address import cashaddr
from test_shares import Client, HASH160


class Env:
    async def start(self, config: VarDiffConfig, bits="1d00ffff"):
        self.clock = {"t": 1000.0}
        tpl = parse_template(gbt(bits=bits))
        self.job = CoinbaseJobFactory(decode_address(cashaddr("p2pkh", HASH160), "main")).build(
            tpl, "00000abc", True, 1_700_000_000)
        self.reg = JobRegistry()
        self.reg.add(self.job)
        self.events = []
        self.controller = VarDiffController(config)
        self.server = StratumServer(StratumConfig(host="127.0.0.1", port=0), registry=self.reg,
                                    on_event=self.events.append)
        self.manager = VarDiffManager(self.server, self.controller, clock=lambda: self.clock["t"])
        self.validator = ShareValidator(self.reg, on_share=self.manager.on_share, clock=lambda: self.clock["t"])
        self.server.share_handler = self.validator
        await self.server.start()
        self.clients = []
        return self

    async def client(self, worker="Paddr.rig1", authorize=True, suggest=None):
        r, w = await asyncio.open_connection("127.0.0.1", self.server.port)
        c = Client(r, w)
        self.clients.append(c)
        sub = await c.call("mining.subscribe", [], 1)
        c.en1 = bytes.fromhex(sub["result"][1])
        if suggest is not None:
            await c.call("mining.suggest_difficulty", [suggest], 2)
        if authorize:
            await c.call("mining.authorize", [worker, "x"], 3)
        return c

    async def stop(self):
        for c in self.clients:
            c.w.close()
        await self.manager.wait_idle()
        await self.server.stop()

    def session_of(self, c):
        return next(s for s in self.server.sessions.values() if s.extranonce1 == c.en1)


async def next_msg(c, method, timeout=2.0):
    while True:
        m = json.loads(await asyncio.wait_for(c.r.readline(), timeout))
        if m.get("method") == method:
            return m


async def nothing_for(c, method, seconds=0.25):
    try:
        await next_msg(c, method, seconds)
    except asyncio.TimeoutError:
        return True
    return False


class InitialDifficultyTest(unittest.IsolatedAsyncioTestCase):
    async def test_start_difficulty_from_controller_is_sent_after_authorize(self):
        env = await Env().start(VarDiffConfig(start_difficulty=256))
        try:
            c = await env.client()
            m = await next_msg(c, "mining.set_difficulty")
            self.assertEqual(m["params"], [256])
            self.assertEqual(env.session_of(c).difficulty, 256.0)
            self.assertIn(env.session_of(c).session_id, env.controller.states)
        finally:
            await env.stop()

    async def test_suggested_difficulty_used_in_auto_mode(self):
        env = await Env().start(VarDiffConfig(start_difficulty=256, max_difficulty=None))
        try:
            c = await env.client(suggest=1024)
            self.assertEqual((await next_msg(c, "mining.set_difficulty"))["params"], [1024])
        finally:
            await env.stop()

    async def test_suggested_difficulty_ignored_in_fixed_mode(self):
        env = await Env().start(VarDiffConfig(mode="fixed", start_difficulty=512, max_difficulty=None))
        try:
            c = await env.client(suggest=1024)
            self.assertEqual((await next_msg(c, "mining.set_difficulty"))["params"], [512])
        finally:
            await env.stop()

    async def test_each_miner_gets_start_value_independently(self):
        env = await Env().start(VarDiffConfig(start_difficulty=64))
        try:
            a, b = await env.client("Pa.a"), await env.client("Pb.b")
            self.assertEqual((await next_msg(a, "mining.set_difficulty"))["params"], [64])
            self.assertEqual((await next_msg(b, "mining.set_difficulty"))["params"], [64])
            self.assertEqual(len(env.controller.states), 2)
        finally:
            await env.stop()


class ChangeIsPerMinerTest(unittest.IsolatedAsyncioTestCase):
    async def test_change_reaches_only_the_affected_miner(self):
        env = await Env().start(VarDiffConfig(start_difficulty=256, max_difficulty=None))
        try:
            a, b = await env.client("Pa.a"), await env.client("Pb.b")
            await next_msg(a, "mining.set_difficulty"); await next_msg(a, "mining.notify")
            await next_msg(b, "mining.set_difficulty"); await next_msg(b, "mining.notify")
            sa = env.session_of(a)
            await env.manager.apply(Change(sa.session_id, 256.0, 1024.0, "retarget", 1e12))
            m = await next_msg(a, "mining.set_difficulty")
            self.assertEqual(m["params"], [1024])
            n = await next_msg(a, "mining.notify")
            self.assertIs(n["params"][-1], False)                        # clean_jobs=False: laufende Arbeit bleibt gueltig
            self.assertTrue(await nothing_for(b, "mining.set_difficulty"))
            self.assertEqual(env.session_of(b).difficulty, 256.0)
            self.assertEqual((sa.difficulty, sa.prev_difficulty), (1024.0, 256.0))   # Karenz fuer Shares unterwegs
            initial = [e for e in env.events if e["type"] == "difficulty_changed" and e["reason"] == "initial"]
            self.assertEqual(sorted((e["worker"], e["new"], e["old"]) for e in initial), [("a", 256.0, None), ("b", 256.0, None)])
            ev = [e for e in env.events if e["type"] == "difficulty_changed" and e["reason"] != "initial"]
            self.assertEqual(len(ev), 1)
            self.assertEqual((ev[0]["old"], ev[0]["new"], ev[0]["reason"], ev[0]["worker"]), (256.0, 1024.0, "retarget", "a"))
        finally:
            await env.stop()

    async def test_apply_for_closed_or_unknown_session_is_harmless(self):
        env = await Env().start(VarDiffConfig())
        try:
            await env.manager.apply(Change("nope", 1.0, 2.0, "retarget", None))
            c = await env.client()
            sid = env.session_of(c).session_id
            c.w.close()
            await asyncio.sleep(0.1)
            await env.manager.apply(Change(sid, 1.0, 2.0, "retarget", None))
        finally:
            await env.stop()


class FullChainTest(unittest.IsolatedAsyncioTestCase):
    async def test_fast_miner_gets_difficulty_raised_through_the_whole_chain(self):
        """Echte Shares -> ShareValidator (credited_difficulty) -> VarDiff -> mining.set_difficulty."""
        cfg = VarDiffConfig(start_difficulty=1e-10, min_difficulty=1e-10, max_difficulty=None)
        env = await Env().start(cfg)
        try:
            c = await env.client()
            first = await next_msg(c, "mining.set_difficulty")
            self.assertEqual(first["params"], [1e-10])
            await next_msg(c, "mining.notify")
            got = None
            for i in range(40):
                env.clock["t"] += 0.3
                res = await c.call("mining.submit", ["Paddr.rig1", env.job.job_id, f"{i:08x}",
                                                     f"{env.job.ntime:08x}", f"{i:08x}"], 10 + i)
                self.assertEqual((res["result"], res["error"]), (True, None), i)
                await env.manager.wait_idle()
                try:
                    got = await next_msg(c, "mining.set_difficulty", 0.05)
                    break
                except asyncio.TimeoutError:
                    continue
            self.assertIsNotNone(got, "keine Difficulty-Anhebung erhalten")
            self.assertGreater(got["params"][0], 1e-10)
            ev = [e for e in env.events if e["type"] == "difficulty_changed"]
            self.assertEqual(ev[-1]["reason"], "burst")
            self.assertLessEqual(i, 12)                                       # nach spaetestens ~12 Shares
            st = env.controller.states[env.session_of(c).session_id]
            self.assertEqual(st.changes, 1)
        finally:
            await env.stop()

    async def test_rejected_shares_are_not_credited(self):
        cfg = VarDiffConfig(start_difficulty=1e6, min_difficulty=1e6, max_difficulty=None)
        env = await Env().start(cfg)
        try:
            c = await env.client()
            await next_msg(c, "mining.set_difficulty")
            for i in range(30):
                res = await c.call("mining.submit", ["Paddr.rig1", env.job.job_id, f"{i:08x}",
                                                     f"{env.job.ntime:08x}", f"{i:08x}"], 10 + i)
                self.assertEqual(res["error"][0], 23)
            st = env.controller.states[env.session_of(c).session_id]
            self.assertEqual((st.window_count, st.total_shares), (0, 0))
        finally:
            await env.stop()

    async def test_idle_miner_gets_lower_difficulty_from_tick(self):
        env = await Env().start(VarDiffConfig(start_difficulty=4096, max_difficulty=None))
        try:
            c = await env.client()
            await next_msg(c, "mining.set_difficulty"); await next_msg(c, "mining.notify")
            for dt in (60, 120):                                              # Messzeitpunkte 1x, 2x Intervall
                env.clock["t"] = 1000.0 + dt
                await env.manager.tick()
            m = await next_msg(c, "mining.set_difficulty")
            self.assertEqual(m["params"], [1024])                             # 4096 / max_step 4
            self.assertEqual([e["reason"] for e in env.events if e["type"] == "difficulty_changed"], ["initial", "idle"])
        finally:
            await env.stop()


class ReconnectAndConfigTest(unittest.IsolatedAsyncioTestCase):
    async def test_reconnecting_miner_keeps_learned_difficulty(self):
        env = await Env().start(VarDiffConfig(start_difficulty=256, max_difficulty=None))
        try:
            a = await env.client("Paddr.rig1")
            await next_msg(a, "mining.set_difficulty")
            st = env.controller.states[env.session_of(a).session_id]
            st.difficulty, st.total_shares = 2048.0, 50
            a.w.close()
            for _ in range(100):
                if not env.server.sessions:
                    break
                await asyncio.sleep(0.02)
            b = await env.client("Paddr.rig1")
            self.assertEqual((await next_msg(b, "mining.set_difficulty"))["params"], [2048])
        finally:
            await env.stop()

    async def test_switching_to_fixed_pushes_new_value_to_all_miners(self):
        env = await Env().start(VarDiffConfig(start_difficulty=256, max_difficulty=None))
        try:
            a, b = await env.client("Pa.a"), await env.client("Pb.b")
            for c in (a, b):
                await next_msg(c, "mining.set_difficulty")
            await env.manager.update_config(VarDiffConfig(mode="fixed", start_difficulty=64, min_difficulty=1))
            for c in (a, b):
                self.assertEqual((await next_msg(c, "mining.set_difficulty"))["params"], [64])
            self.assertEqual({e["reason"] for e in env.events if e["type"] == "difficulty_changed"},
                             {"initial", "config"})
            self.assertEqual(len([e for e in env.events if e.get("reason") == "config"]), 2)
        finally:
            await env.stop()

    async def test_session_state_is_released_on_disconnect(self):
        env = await Env().start(VarDiffConfig())
        try:
            c = await env.client()
            await next_msg(c, "mining.set_difficulty")
            self.assertEqual(len(env.controller.states), 1)
            c.w.close()
            for _ in range(100):
                if not env.controller.states:
                    break
                await asyncio.sleep(0.02)
            self.assertEqual(env.controller.states, {})
        finally:
            await env.stop()

    async def test_background_loop_starts_and_stops_cleanly(self):
        env = await Env().start(VarDiffConfig())
        env.manager.tick_interval = 0.02
        try:
            await env.manager.start()
            await asyncio.sleep(0.1)
            await env.manager.stop()
            self.assertIsNone(env.manager._task)
        finally:
            await env.stop()

    async def test_failing_tick_does_not_kill_the_loop(self):
        env = await Env().start(VarDiffConfig())
        env.manager.tick_interval = 0.02
        calls = {"n": 0}
        orig = env.manager.tick

        async def flaky():
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("boom")
            await orig()
        env.manager.tick = flaky
        try:
            import logging
            logging.getLogger("xecpool.vardiff").setLevel(logging.CRITICAL)
            await env.manager.start()
            await asyncio.sleep(0.15)
            await env.manager.stop()
            self.assertGreaterEqual(calls["n"], 3)
        finally:
            logging.getLogger("xecpool.vardiff").setLevel(logging.NOTSET)
            await env.stop()


if __name__ == "__main__":
    unittest.main()
