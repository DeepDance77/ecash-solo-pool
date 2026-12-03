"""Server-Tests ueber echte TCP-Verbindungen auf localhost, mit einem Test-Client wie ein Miner."""
import asyncio
import json
import unittest

from xecpool import protocol as P
from xecpool.jobs import JobRegistry
from xecpool.stratum_server import (AuthResult, DefaultAuthorizer, ShareResult, StratumConfig, StratumServer)
from stub_jobs import StubJobFactory, make_template


class Client:
    def __init__(self, reader, writer):
        self.r, self.w = reader, writer

    @classmethod
    async def connect(cls, port):
        r, w = await asyncio.open_connection("127.0.0.1", port)
        return cls(r, w)

    async def send(self, obj):
        raw = obj if isinstance(obj, bytes) else (json.dumps(obj) + "\n").encode()
        self.w.write(raw)
        await self.w.drain()

    async def recv(self, timeout=2.0):
        line = await asyncio.wait_for(self.r.readline(), timeout)
        if not line:
            raise EOFError("closed")
        return json.loads(line)

    async def call(self, method, params, mid=1):
        await self.send({"id": mid, "method": method, "params": params})
        while True:
            m = await self.recv()
            if m.get("id") == mid and "method" not in m:
                return m

    async def closed(self, timeout=2.0):
        try:
            data = await asyncio.wait_for(self.r.read(), timeout)
            return data == b"" or True
        except (ConnectionError, asyncio.TimeoutError):
            return False

    def close(self):
        self.w.close()


def cfg(**kw):
    base = dict(host="127.0.0.1", port=0, initial_difficulty=8.0)
    base.update(kw)
    return StratumConfig(**base)


class Recorder:
    def __init__(self, result=None):
        self.calls, self.result = [], result or ShareResult(True)

    async def handle_submit(self, session, params):
        self.calls.append((session, params))
        return self.result


class ServerTestCase(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.events = []
        self.factory = StubJobFactory()
        self.registry = JobRegistry()
        self.clients = []

    async def asyncTearDown(self):
        for c in self.clients:
            c.close()
        if getattr(self, "server", None):
            await self.server.stop()

    async def start(self, config=None, **kw):
        self.server = StratumServer(config or cfg(), registry=self.registry, on_event=self.events.append, **kw)
        await self.server.start()
        return self.server

    async def client(self):
        c = await Client.connect(self.server.port)
        self.clients.append(c)
        return c

    def add_job(self, clean=True, **tplkw):
        job = self.factory.build(make_template(**tplkw), f"{len(self.factory.built):08x}", clean, 1_700_000_000)
        self.registry.add(job)
        return job

    async def ready_client(self, name="PaddrXYZ.rig1"):
        c = await self.client()
        sub = await c.call("mining.subscribe", ["testminer/1.0"], 1)
        auth = await c.call("mining.authorize", [name, "x"], 2)
        return c, sub, auth


class SubscribeAuthorizeTest(ServerTestCase):
    async def test_subscribe_response_shape(self):
        await self.start()
        c = await self.client()
        r = await c.call("mining.subscribe", ["cgminer/4.10"], 7)
        self.assertEqual(r["id"], 7)
        self.assertIsNone(r["error"])
        subs, en1, en2size = r["result"]
        self.assertEqual([x[0] for x in subs], ["mining.set_difficulty", "mining.notify"])
        self.assertEqual(len(bytes.fromhex(en1)), 4)
        self.assertEqual(en2size, 4)
        self.assertEqual(self.server.sessions[subs[0][1]].user_agent, "cgminer/4.10")

    async def test_extranonce1_is_unique_per_connection(self):
        await self.start()
        seen = set()
        for _ in range(20):
            c = await self.client()
            r = await c.call("mining.subscribe", [], 1)
            seen.add(r["result"][1])
        self.assertEqual(len(seen), 20)

    async def test_extranonce2_size_is_configurable(self):
        await self.start(cfg(extranonce2_size=6))
        c = await self.client()
        r = await c.call("mining.subscribe", [], 1)
        self.assertEqual(r["result"][2], 6)

    async def test_authorize_ok_and_failures(self):
        await self.start()
        c = await self.client()
        self.assertTrue((await c.call("mining.authorize", ["Padr.w1", "x"], 1))["result"])
        for bad in ("", "a b", "x;rm", "."):
            r = await c.call("mining.authorize", [bad, "x"], 2)
            self.assertEqual(r["error"][0], P.ERR_UNAUTHORIZED, bad)
        r = await c.call("mining.authorize", [], 3)
        self.assertEqual(r["error"][0], P.ERR_UNAUTHORIZED)

    async def test_address_match_enforced_when_configured(self):
        await self.start(authorizer=DefaultAuthorizer("Pmine", require_address_match=True))
        c = await self.client()
        self.assertTrue((await c.call("mining.authorize", ["Pmine.rig", "x"], 1))["result"])
        r = await c.call("mining.authorize", ["Pother.rig", "x"], 2)
        self.assertEqual(r["error"][0], P.ERR_UNAUTHORIZED)

    async def test_address_part_is_display_only_by_default(self):
        await self.start(authorizer=DefaultAuthorizer("Pmine"))
        c = await self.client()
        self.assertTrue((await c.call("mining.authorize", ["Pother.rig", "x"], 1))["result"])

    async def test_initial_difficulty_and_job_after_subscribe_and_authorize(self):
        await self.start()
        job = self.add_job()
        c = await self.client()
        await c.call("mining.subscribe", [], 1)
        await c.call("mining.authorize", ["Padr.rig", "x"], 2)
        m1, m2 = await c.recv(), await c.recv()
        self.assertEqual((m1["method"], m1["params"]), ("mining.set_difficulty", [8]))
        self.assertEqual(m2["method"], "mining.notify")
        self.assertEqual(m2["params"], job.notify_params())
        self.assertIsNone(m1["id"])

    async def test_authorize_before_subscribe_also_works(self):
        await self.start()
        self.add_job()
        c = await self.client()
        await c.call("mining.authorize", ["Padr.rig", "x"], 1)
        await c.call("mining.subscribe", [], 2)
        self.assertEqual((await c.recv())["method"], "mining.set_difficulty")
        self.assertEqual((await c.recv())["method"], "mining.notify")

    async def test_no_job_yet_only_difficulty(self):
        await self.start()
        c, _, _ = await self.ready_client()
        self.assertEqual((await c.recv())["method"], "mining.set_difficulty")
        with self.assertRaises(asyncio.TimeoutError):
            await c.recv(timeout=0.2)


class ConfigureTest(ServerTestCase):
    async def test_version_rolling_negotiated(self):
        await self.start()
        c = await self.client()
        r = await c.call("mining.configure", [["version-rolling"], {"version-rolling.mask": "ffffffff", "version-rolling.min-bit-count": 2}], 1)
        self.assertEqual(r["result"], {"version-rolling": True, "version-rolling.mask": "1fffe000"})
        sess = next(iter(self.server.sessions.values()))
        self.assertEqual(sess.version_mask, 0x1FFFE000)

    async def test_unsupported_extensions_answered_false(self):
        await self.start()
        c = await self.client()
        r = await c.call("mining.configure", [["minimum-difficulty", "subscribe-extranonce"], {}], 1)
        self.assertEqual(r["result"], {"minimum-difficulty": False, "subscribe-extranonce": False})

    async def test_suggest_difficulty_and_extranonce_subscribe(self):
        await self.start()
        c = await self.client()
        self.assertTrue((await c.call("mining.suggest_difficulty", [512], 1))["result"])
        self.assertTrue((await c.call("mining.extranonce.subscribe", [], 2))["result"])
        self.assertEqual(next(iter(self.server.sessions.values())).suggested_difficulty, 512.0)
        self.assertTrue((await c.call("mining.suggest_difficulty", ["junk"], 3))["result"])
        self.assertIsNone(next(iter(self.server.sessions.values())).suggested_difficulty)


class TypicalAsicHandshakeTest(ServerTestCase):
    async def test_configure_subscribe_authorize_suggest_in_asic_order(self):
        """Typische Reihenfolge von ASIC-Firmware (z. B. Bitaxe): configure, subscribe, authorize, suggest."""
        await self.start()
        job = self.add_job()
        c = await self.client()
        cfg_r = await c.call("mining.configure", [["version-rolling"], {"version-rolling.mask": "1fffe000", "version-rolling.min-bit-count": 2}], 1)
        self.assertTrue(cfg_r["result"]["version-rolling"])
        sub = await c.call("mining.subscribe", ["bitaxe/BM1366/v2.4"], 2)
        self.assertEqual(len(sub["result"]), 3)
        await c.send({"id": 3, "method": "mining.authorize", "params": ["PaddrXYZ.bitaxe1", "x"]})
        await c.send({"id": 4, "method": "mining.suggest_difficulty", "params": [1024]})
        seen = {}
        while len(seen) < 4:
            m = await c.recv()
            seen[m.get("id") if "method" not in m else m["method"]] = m
        self.assertTrue(seen[3]["result"])
        self.assertTrue(seen[4]["result"])
        self.assertEqual(seen["mining.set_difficulty"]["params"], [8])
        self.assertEqual(seen["mining.notify"]["params"], job.notify_params())


class BroadcastTest(ServerTestCase):
    async def test_job_reaches_only_ready_sessions(self):
        await self.start()
        ready, _, _ = await self.ready_client()
        await ready.recv()                       # set_difficulty
        sub_only = await self.client()
        await sub_only.call("mining.subscribe", [], 1)
        fresh = await self.client()
        job = self.add_job()
        await self.server.broadcast_job(job)
        m = await ready.recv()
        self.assertEqual(m["method"], "mining.notify")
        for other in (sub_only, fresh):
            with self.assertRaises(asyncio.TimeoutError):
                await other.recv(timeout=0.2)

    async def test_broadcast_survives_dead_client(self):
        await self.start()
        a, _, _ = await self.ready_client("Padr.a")
        b, _, _ = await self.ready_client("Padr.b")
        a.close()
        await asyncio.sleep(0.05)
        await self.server.broadcast_job(self.add_job())
        await b.recv()   # set_difficulty
        self.assertEqual((await b.recv())["method"], "mining.notify")


class SubmitTest(ServerTestCase):
    async def ready(self, handler, **cfgkw):
        await self.start(cfg(**cfgkw), share_handler=handler)
        c, sub, _ = await self.ready_client("Padr.rig1")
        await c.recv()
        return c

    async def test_default_handler_rejects_everything_explicitly(self):
        await self.start()
        c, _, _ = await self.ready_client("Padr.rig1")
        r = await c.call("mining.submit", ["Padr.rig1", "0001", "00000001", "65a1b2c3", "deadbeef"], 5)
        self.assertEqual(r["error"][0], P.ERR_OTHER)
        self.assertNotEqual(r["result"], True)

    async def test_params_parsed_and_forwarded(self):
        h = Recorder()
        c = await self.ready(h)
        r = await c.call("mining.submit", ["Padr.rig1", "job1", "0000002a", "65a1b2c3", "deadbeef"], 9)
        self.assertEqual((r["result"], r["error"]), (True, None))
        sess, sp = h.calls[0]
        self.assertEqual((sp.worker, sp.job_id, sp.extranonce2, sp.ntime, sp.nonce, sp.version_bits),
                         ("rig1", "job1", b"\x00\x00\x00\x2a", 0x65A1B2C3, 0xDEADBEEF, None))
        self.assertEqual(sess.accepted, 1)

    async def test_version_bits_inside_mask_accepted_outside_rejected(self):
        h = Recorder()
        c = await self.ready(h)
        await c.call("mining.configure", [["version-rolling"], {"version-rolling.mask": "ffffffff"}], 3)
        ok = await c.call("mining.submit", ["Padr.rig1", "j", "00000001", "65a1b2c3", "00000001", "00002000"], 4)
        self.assertTrue(ok["result"])
        self.assertEqual(h.calls[0][1].version_bits, 0x2000)
        bad = await c.call("mining.submit", ["Padr.rig1", "j", "00000001", "65a1b2c3", "00000001", "00000001"], 5)
        self.assertEqual(bad["error"][0], P.ERR_OTHER)
        self.assertEqual(len(h.calls), 1)

    async def test_version_bits_without_negotiation_rejected(self):
        h = Recorder()
        c = await self.ready(h)
        r = await c.call("mining.submit", ["Padr.rig1", "j", "00000001", "65a1b2c3", "00000001", "00002000"], 4)
        self.assertEqual(r["error"][0], P.ERR_OTHER)
        self.assertEqual(h.calls, [])

    async def test_malformed_submit_never_reaches_handler(self):
        h = Recorder()
        c = await self.ready(h)
        bad = [
            ["Padr.rig1", "j", "0001", "65a1b2c3", "deadbeef"],          # extranonce2 zu kurz
            ["Padr.rig1", "j", "00000001", "65a1b2", "deadbeef"],        # ntime zu kurz
            ["Padr.rig1", "j", "00000001", "65a1b2c3", "zzzzzzzz"],      # nonce kein Hex
            ["Padr.rig1", "", "00000001", "65a1b2c3", "deadbeef"],       # leere Job-ID
            ["Padr.rig1", "j"],                                            # zu wenig Parameter
            [1, 2, 3, 4, 5],                                               # falsche Typen
            ["Padr.rig1", "x" * 65, "00000001", "65a1b2c3", "deadbeef"], # Job-ID zu lang
        ]
        for i, params in enumerate(bad):
            r = await c.call("mining.submit", params, 100 + i)
            self.assertIsNotNone(r["error"], params)
        self.assertEqual(h.calls, [])

    async def test_unknown_worker_is_unauthorized(self):
        h = Recorder()
        c = await self.ready(h)
        r = await c.call("mining.submit", ["Padr.other", "j", "00000001", "65a1b2c3", "deadbeef"], 5)
        self.assertEqual(r["error"][0], P.ERR_UNAUTHORIZED)
        self.assertEqual(h.calls, [])

    async def test_submit_before_subscribe_rejected(self):
        await self.start(share_handler=Recorder())
        c = await self.client()
        await c.call("mining.authorize", ["Padr.rig1", "x"], 1)
        r = await c.call("mining.submit", ["Padr.rig1", "j", "00000001", "65a1b2c3", "deadbeef"], 2)
        self.assertEqual(r["error"][0], P.ERR_NOT_SUBSCRIBED)

    async def test_result_mapping_and_counters(self):
        h = Recorder()
        c = await self.ready(h)
        args = ["Padr.rig1", "j", "00000001", "65a1b2c3", "deadbeef"]
        h.result = ShareResult(False, P.ERR_JOB_NOT_FOUND, "Job not found")
        r = await c.call("mining.submit", args, 1)
        self.assertEqual(r["error"], [21, "Job not found", None])
        h.result = ShareResult(False, P.ERR_LOW_DIFFICULTY, "Low difficulty share")
        r = await c.call("mining.submit", args, 2)
        self.assertEqual(r["error"][0], 23)
        h.result = ShareResult(False)
        r = await c.call("mining.submit", args, 3)
        self.assertEqual((r["result"], r["error"]), (False, None))
        sess = next(iter(self.server.sessions.values()))
        self.assertEqual((sess.stale, sess.rejected, sess.accepted), (1, 2, 0))

    async def test_handler_exception_rejects_share_but_keeps_connection(self):
        class Boom:
            async def handle_submit(self, s, p):
                raise RuntimeError("boom")
        await self.start(share_handler=Boom())
        c, _, _ = await self.ready_client("Padr.rig1")
        await c.recv()
        with self.assertLogs("xecpool.stratum", level="ERROR"):
            r = await c.call("mining.submit", ["Padr.rig1", "j", "00000001", "65a1b2c3", "deadbeef"], 1)
        self.assertEqual(r["error"], [P.ERR_OTHER, "internal error", None])
        self.assertIn("internal_error", [e["type"] for e in self.events])
        # Verbindung lebt weiter, Server auch
        self.assertEqual((await c.call("mining.suggest_difficulty", [4], 2))["result"], True)

    async def test_repeated_internal_errors_disconnect(self):
        class Boom:
            async def handle_submit(self, s, p):
                raise RuntimeError("boom")
        await self.start(cfg(max_protocol_errors=3), share_handler=Boom())
        c, _, _ = await self.ready_client("Padr.rig1")
        await c.recv()
        with self.assertLogs("xecpool.stratum", level="ERROR"):
            for i in range(3):
                await c.call("mining.submit", ["Padr.rig1", "j", "00000001", "65a1b2c3", "deadbeef"], i)
        self.assertTrue(await c.closed())


class RobustnessTest(ServerTestCase):
    async def test_malformed_messages_get_errors_and_connection_survives(self):
        await self.start()
        c = await self.client()
        for raw in (b"garbage\n", b"[1]\n", b'{"id":1,"method":5}\n', b'{"id":1,"method":"nope"}\n',
                    b'{"id":1,"method":"mining.subscribe","params":{"a":1}}\n', b'{"id":[1],"method":"x"}\n'):
            await c.send(raw)
            m = await c.recv()
            self.assertIsNotNone(m["error"], raw)
        self.assertEqual((await c.call("mining.subscribe", [], 9))["id"], 9)

    async def test_disconnect_after_too_many_protocol_errors(self):
        await self.start(cfg(max_protocol_errors=3))
        c = await self.client()
        for _ in range(3):
            await c.send(b"garbage\n")
        for _ in range(3):
            await c.recv()
        self.assertTrue(await c.closed())
        await asyncio.sleep(0.05)
        self.assertEqual(self.server.sessions, {})
        self.assertEqual([e["reason"] for e in self.events if e["type"] == "disconnected"], ["too-many-protocol-errors"])

    async def test_oversized_line_disconnects(self):
        await self.start(cfg(max_line_bytes=512))
        c = await self.client()
        await c.send(b"x" * 2000 + b"\n")
        self.assertTrue(await c.closed())
        await asyncio.sleep(0.05)
        self.assertEqual([e["reason"] for e in self.events if e["type"] == "disconnected"], ["line-too-long"])

    async def test_idle_timeout_disconnects(self):
        await self.start(cfg(miner_timeout=0.3))
        c = await self.client()
        self.assertTrue(await c.closed(timeout=3))
        await asyncio.sleep(0.05)
        self.assertEqual([e["reason"] for e in self.events if e["type"] == "disconnected"], ["timeout"])

    async def test_max_connections(self):
        await self.start(cfg(max_connections=2, max_connections_per_ip=10))
        a, b = await self.client(), await self.client()
        await a.call("mining.subscribe", [], 1)
        await b.call("mining.subscribe", [], 1)
        c = await self.client()
        self.assertTrue(await c.closed())
        self.assertEqual(self.server.rejected_connections, 1)

    async def test_max_connections_per_ip(self):
        await self.start(cfg(max_connections=10, max_connections_per_ip=1))
        a = await self.client()
        await a.call("mining.subscribe", [], 1)
        b = await self.client()
        self.assertTrue(await b.closed())

    async def test_slot_is_freed_after_disconnect(self):
        await self.start(cfg(max_connections_per_ip=1))
        a = await self.client()
        await a.call("mining.subscribe", [], 1)
        a.close()
        await asyncio.sleep(0.1)
        b = await self.client()
        self.assertEqual((await b.call("mining.subscribe", [], 1))["id"], 1)

    async def test_miner_reconnect_gets_new_session_and_job(self):
        await self.start()
        job = self.add_job()
        first, sub1, _ = await self.ready_client("Padr.rig1")
        en1_a = sub1["result"][1]
        first.close()
        await asyncio.sleep(0.1)
        second, sub2, _ = await self.ready_client("Padr.rig1")
        self.assertNotEqual(en1_a, sub2["result"][1])
        self.assertEqual((await second.recv())["method"], "mining.set_difficulty")
        self.assertEqual((await second.recv())["params"], job.notify_params())

    async def test_events_are_emitted(self):
        await self.start()
        c, _, _ = await self.ready_client("Padr.rig1")
        await asyncio.sleep(0.05)
        types = [e["type"] for e in self.events]
        self.assertEqual(types[:3], ["connected", "subscribed", "authorized"])
        c.close()
        await asyncio.sleep(0.1)
        self.assertEqual(self.events[-1]["type"], "disconnected")

    async def test_failing_event_callback_does_not_break_server(self):
        def boom(_e):
            raise RuntimeError("callback error")
        self.server = StratumServer(cfg(), on_event=boom)
        await self.server.start()
        with self.assertLogs("xecpool.stratum", level="ERROR") as logs:
            c = await self.client()
            self.assertEqual((await c.call("mining.subscribe", [], 1))["id"], 1)
        self.assertTrue(any("event callback failed" in m for m in logs.output))
        self.server.on_event = None   # Teardown-Ereignisse nicht mehr loggen

    async def test_difficulty_change_message_and_history(self):
        await self.start()
        c, _, _ = await self.ready_client()
        await c.recv()
        sess = next(iter(self.server.sessions.values()))
        await sess.send_difficulty(64)
        m = await c.recv()
        self.assertEqual((m["method"], m["params"]), ("mining.set_difficulty", [64]))
        self.assertEqual((sess.difficulty, sess.prev_difficulty), (64.0, 8.0))
        with self.assertRaises(ValueError):
            await sess.send_difficulty(0)

    async def test_stop_closes_all_sessions(self):
        await self.start()
        c = await self.client()
        await c.call("mining.subscribe", [], 1)
        await self.server.stop()
        self.assertTrue(await c.closed())


class ConfigValidationTest(unittest.TestCase):
    def test_invalid_configs(self):
        for kw in ({"extranonce2_size": 1}, {"extranonce2_size": 9}, {"port": 70000}, {"initial_difficulty": 0},
                   {"max_connections": 0}, {"miner_timeout": 0}, {"max_line_bytes": 10}):
            with self.assertRaises(ValueError, msg=kw):
                StratumServer(StratumConfig(**kw))


if __name__ == "__main__":
    unittest.main()
