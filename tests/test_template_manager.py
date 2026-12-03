import asyncio
import threading
import time
import unittest

from fake_node import FakeNode, FakeRpcError, PASSWORD, USER
from gbt_fixture import PREV_A, PREV_B, gbt
from xeccommon.rpc import RpcClient
from xecpool.template_manager import TemplateManager


class State:
    """Veraenderlicher Zustand der Fake-Node (bildet Long-Poll realistisch nach: blockiert)."""

    def __init__(self):
        self.height, self.prev, self.txs = 1000, PREV_A, ()
        self.version = 0                  # Zaehler fuer Transaktionsaenderungen (wie im longpollid)
        self.cond = threading.Condition()
        self.longpoll_sleep = 0.0         # >0: Long-Poll antwortet erst nach dieser Zeit
        self.longpoll_hold = 5.0          # maximale Haltezeit eines Long-Polls

    def lpid(self):
        return self.prev + str(self.version)

    def template(self):
        return gbt(height=self.height, prev=self.prev, txs=self.txs, longpollid=self.lpid())

    def bump(self, **changes):
        """Aenderung MIT Weckruf (Core meldet neuen Block per Long-Poll)."""
        with self.cond:
            self.silent(**changes)
            self.version += 1
            self.cond.notify_all()

    def silent(self, **changes):
        """Aenderung OHNE Weckruf (Long-Poll bemerkt sie nicht)."""
        for k, v in changes.items():
            setattr(self, k, v)


def make_fake(fake, st):
    def gbt_handler(params):
        req = params[0]
        lp = req.get("longpollid")
        if lp:
            if st.longpoll_sleep:
                time.sleep(st.longpoll_sleep)
            else:
                with st.cond:
                    st.cond.wait_for(lambda: st.lpid() != lp, timeout=st.longpoll_hold)
        return st.template()
    fake.handlers["getblocktemplate"] = gbt_handler
    fake.handlers["getbestblockhash"] = lambda p: st.prev


def new_manager(fake, events, **kw):
    rpc = RpcClient(fake.url, USER, PASSWORD, timeout=5)
    opts = dict(use_longpoll=True, longpoll_timeout=2.0, watch_interval=0.05, retry_delay=0.05, rpc_timeout=3.0)
    opts.update(kw)
    return TemplateManager(rpc, "main", lambda t, k: events.append((k, t.height, t.prev_hash)), **opts)


async def wait_for(cond, timeout=4.0):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        await asyncio.sleep(0.02)
    return False


class ManagerTest(unittest.IsolatedAsyncioTestCase):
    async def test_initial_template_is_new_block(self):
        with FakeNode() as fake:
            st = State()
            make_fake(fake, st)
            events = []
            m = new_manager(fake, events)
            await m.start()
            self.assertTrue(await wait_for(lambda: events))
            await m.stop()
            self.assertEqual(events[0][0], "new_block")
            self.assertEqual(m.current.height, 1000)
            self.assertIsNotNone(m.status()["target"])

    async def test_new_block_via_longpoll(self):
        with FakeNode() as fake:
            st = State()
            make_fake(fake, st)
            events = []
            m = new_manager(fake, events, watch_interval=30)  # Watchdog praktisch aus
            await m.start()
            self.assertTrue(await wait_for(lambda: len(events) == 1))
            st.bump(height=1001, prev=PREV_B)
            self.assertTrue(await wait_for(lambda: len(events) == 2))
            await m.stop()
            self.assertEqual(events[1], ("new_block", 1001, PREV_B))

    async def test_watchdog_detects_block_while_longpoll_hangs(self):
        with FakeNode() as fake:
            st = State()
            st.longpoll_hold = 30      # Long-Poll liefert nie von selbst
            make_fake(fake, st)
            events = []
            m = new_manager(fake, events, longpoll_timeout=30)
            await m.start()
            self.assertTrue(await wait_for(lambda: len(events) == 1))
            st.silent(height=1001, prev=PREV_B)   # Long-Poll wird NICHT geweckt
            self.assertTrue(await wait_for(lambda: len(events) == 2))
            await m.stop()
            self.assertEqual(events[1][0], "new_block")
            self.assertGreaterEqual(m.stats["watchdog_triggers"], 1)

    async def test_default_is_no_longpoll_and_never_blocks_a_node_thread(self):
        """Messung auf dem Pi: Long-Polls belegen RPC-Threads der Node dauerhaft. Standard darf keinen senden."""
        with FakeNode() as fake:
            st = State()
            make_fake(fake, st)
            events = []
            rpc = RpcClient(fake.url, USER, PASSWORD, timeout=5)
            m = TemplateManager(rpc, "main", lambda t, k: events.append((k, t.height)),
                                watch_interval=0.05, retry_delay=0.05, rpc_timeout=3.0, refresh_interval=0.1)
            self.assertFalse(m.use_longpoll)
            await m.start()
            self.assertTrue(await wait_for(lambda: len(events) == 1))
            await asyncio.sleep(0.6)                         # mehrere Auffrischungen
            st.silent(height=1001, prev=PREV_B)                # neuer Block: Watchdog muss ihn ohne Long-Poll finden
            self.assertTrue(await wait_for(lambda: len(events) == 2))
            await m.stop()
            gbt_calls = [p[0] for name, p in fake.calls if name == "getblocktemplate"]
            self.assertGreaterEqual(len(gbt_calls), 3)
            self.assertTrue(all("longpollid" not in req for req in gbt_calls), "es darf kein Long-Poll gesendet werden")
            self.assertEqual(events[1], ("new_block", 1001))

    async def test_no_longpoll_mode_picks_up_transactions_by_refresh(self):
        with FakeNode() as fake:
            st = State()
            make_fake(fake, st)
            events = []
            rpc = RpcClient(fake.url, USER, PASSWORD, timeout=5)
            m = TemplateManager(rpc, "main", lambda t, k: events.append(k), watch_interval=30, retry_delay=0.05,
                                rpc_timeout=3.0, refresh_interval=0.1)
            await m.start()
            self.assertTrue(await wait_for(lambda: len(events) == 1))
            st.silent(txs=(1,))
            self.assertTrue(await wait_for(lambda: len(events) == 2))
            await m.stop()
            self.assertEqual(events, ["new_block", "update"])

    async def test_transaction_change_is_update_not_new_block(self):
        with FakeNode() as fake:
            st = State()
            make_fake(fake, st)
            events = []
            m = new_manager(fake, events, watch_interval=30)
            await m.start()
            self.assertTrue(await wait_for(lambda: len(events) == 1))
            st.silent(txs=(1,))
            self.assertEqual(await m.refresh("test"), "update")
            await m.stop()
            self.assertEqual([e[0] for e in events], ["new_block", "update"])

    async def test_identical_template_creates_no_event(self):
        with FakeNode() as fake:
            st = State()
            make_fake(fake, st)
            events = []
            m = new_manager(fake, events, watch_interval=30)
            await m.start()
            self.assertTrue(await wait_for(lambda: len(events) == 1))
            self.assertIsNone(await m.refresh("again"))
            await m.stop()
            self.assertEqual(len(events), 1)

    async def test_longpoll_timeout_is_not_an_error(self):
        with FakeNode() as fake:
            st = State()
            make_fake(fake, st)
            events = []
            st.longpoll_sleep = 0.6   # laenger als longpoll_timeout
            m = new_manager(fake, events, longpoll_timeout=0.2, watch_interval=30)
            await m.start()
            self.assertTrue(await wait_for(lambda: m.stats["longpoll_timeouts"] >= 1))
            await m.stop()
            self.assertEqual(m.stats["errors"], 0)
            self.assertEqual(len(events), 1)

    async def test_stale_template_is_ignored(self):
        with FakeNode() as fake:
            st = State()
            make_fake(fake, st)
            events = []
            m = new_manager(fake, events, watch_interval=30)
            await m.start()
            self.assertTrue(await wait_for(lambda: len(events) == 1))
            st.silent(height=1001, prev=PREV_B)
            self.assertEqual(await m.refresh("new"), "new_block")
            st.silent(height=1000, prev=PREV_A)   # verspaetete, aeltere Antwort
            self.assertIsNone(await m.refresh("late"))
            await m.stop()
            self.assertEqual(m.current.height, 1001)
            self.assertEqual(m.stats["stale_ignored"], 1)

    async def test_not_ready_then_recovers(self):
        with FakeNode() as fake:
            st = State()
            make_fake(fake, st)
            ready = {"v": False}
            inner = fake.handlers["getblocktemplate"]

            def gate(p):
                if not ready["v"]:
                    raise FakeRpcError(-9, "eCash is not connected!")
                return inner(p)
            fake.handlers["getblocktemplate"] = gate
            events = []
            m = new_manager(fake, events, watch_interval=30)
            await m.start()
            self.assertTrue(await wait_for(lambda: m.stats["not_ready"] >= 2))
            self.assertIsNotNone(m.status()["not_ready_reason"])
            self.assertEqual(events, [])
            ready["v"] = True
            self.assertTrue(await wait_for(lambda: len(events) == 1))
            await m.stop()
            self.assertIsNone(m.status()["not_ready_reason"])

    async def test_invalid_template_is_error_not_crash(self):
        with FakeNode() as fake:
            st = State()
            make_fake(fake, st)
            fake.handlers["getblocktemplate"] = lambda p: gbt(version=3)
            events = []
            m = new_manager(fake, events, watch_interval=30)
            await m.start()
            self.assertTrue(await wait_for(lambda: m.stats["errors"] >= 2))
            await m.stop()
            self.assertEqual(events, [])
            self.assertIn("bad-version", m.status()["last_error"])

    async def test_node_offline_is_survivable(self):
        rpc = RpcClient("http://127.0.0.1:1/", USER, PASSWORD, timeout=0.5)
        events = []
        m = TemplateManager(rpc, "main", lambda t, k: events.append(k), retry_delay=0.05, watch_interval=30)
        await m.start()
        self.assertTrue(await wait_for(lambda: m.stats["errors"] >= 2))
        await m.stop()
        self.assertEqual(events, [])

    def test_unknown_chain_rejected(self):
        with self.assertRaises(ValueError):
            TemplateManager(RpcClient("http://x/", "u", "p"), "signet")


if __name__ == "__main__":
    unittest.main()
