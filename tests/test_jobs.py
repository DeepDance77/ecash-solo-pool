import asyncio
import unittest

from gbt_fixture import PREV_A, PREV_B
from xecpool.jobs import JobDispatcher, JobRegistry
from stub_jobs import StubJobFactory, make_template


def job(factory, jid, clean, tpl=None):
    return factory.build(tpl or make_template(), jid, clean, 1_700_000_000)


class RegistryTest(unittest.TestCase):
    def test_lookup_states(self):
        f, r = StubJobFactory(), JobRegistry()
        r.add(job(f, "a", True))
        self.assertEqual(r.lookup("a")[1], "ok")
        self.assertEqual(r.lookup("zzz"), (None, "unknown"))
        self.assertEqual(r.current.job_id, "a")

    def test_clean_job_invalidates_all_older(self):
        f, r = StubJobFactory(), JobRegistry()
        r.add(job(f, "a", True))
        r.add(job(f, "b", False))
        r.add(job(f, "c", True))
        self.assertEqual(r.lookup("a"), (None, "stale"))
        self.assertEqual(r.lookup("b"), (None, "stale"))
        self.assertEqual(r.lookup("c")[1], "ok")
        self.assertEqual(r.current.job_id, "c")

    def test_non_clean_keeps_older_valid(self):
        f, r = StubJobFactory(), JobRegistry()
        r.add(job(f, "a", True))
        r.add(job(f, "b", False))
        self.assertEqual(r.lookup("a")[1], "ok")
        self.assertEqual(r.lookup("b")[1], "ok")

    def test_eviction_makes_old_jobs_stale_not_unknown(self):
        f, r = StubJobFactory(), JobRegistry(max_jobs=3)
        r.add(job(f, "0", True))
        for i in range(1, 6):
            r.add(job(f, str(i), False))
        self.assertEqual(r.lookup("0"), (None, "stale"))
        self.assertEqual(r.lookup("1"), (None, "stale"))
        self.assertEqual(r.lookup("5")[1], "ok")
        self.assertEqual(sum(1 for i in range(6) if r.lookup(str(i))[1] == "ok"), 3)

    def test_stale_memory_is_bounded(self):
        f, r = StubJobFactory(), JobRegistry(max_jobs=1, max_stale_ids=4)
        for i in range(10):
            r.add(job(f, str(i), False))
        self.assertLessEqual(len(r._stale_set), 4)
        self.assertEqual(r.lookup("0"), (None, "unknown"))   # laengst vergessen
        self.assertEqual(r.lookup("8"), (None, "stale"))

    def test_invalidate_all_makes_every_job_stale(self):
        f, r = StubJobFactory(), JobRegistry()
        r.add(job(f, "a", True))
        r.add(job(f, "b", False))
        r.invalidate_all()
        self.assertEqual((r.lookup("a"), r.lookup("b")), ((None, "stale"), (None, "stale")))
        self.assertIsNone(r.current)
        r.add(job(f, "c", True))
        self.assertEqual(r.lookup("c")[1], "ok")

    def test_invalid_size(self):
        with self.assertRaises(ValueError):
            JobRegistry(max_jobs=0)


class NotifyParamsTest(unittest.TestCase):
    def test_shape(self):
        tpl = make_template(prev=PREV_A, bits="1d00ffff")
        j = StubJobFactory().build(tpl, "0000002a", True, 0x65A1B2C3)
        p = j.notify_params()
        self.assertEqual(len(p), 9)
        self.assertEqual(p[0], "0000002a")
        self.assertEqual(p[1], "11" * 32)   # symmetrisches Muster bleibt unveraendert
        self.assertEqual(p[2], "01" * 10)
        self.assertEqual(p[3], "02" * 8)
        self.assertEqual(p[4], ["aa" * 32])
        self.assertEqual(p[5], "20000000")
        self.assertEqual(p[6], "1d00ffff")
        self.assertEqual(p[7], "65a1b2c3")
        self.assertIs(p[8], True)


class DispatcherTest(unittest.IsolatedAsyncioTestCase):
    async def make(self, **kw):
        sent = []
        factory = StubJobFactory()
        clock = {"t": 1000.0}

        async def broadcast(j):
            sent.append(j)
        d = JobDispatcher(factory, broadcast, clock=lambda: clock["t"], **kw)
        return d, sent, clock

    async def test_new_block_is_clean_update_is_not(self):
        d, sent, _ = await self.make()
        await d.on_template(make_template(prev=PREV_A), "new_block")
        await d.on_template(make_template(prev=PREV_A, txs=(1,)), "update")
        self.assertEqual([j.clean_jobs for j in sent], [True, False])
        self.assertEqual(len({j.job_id for j in sent}), 2)

    async def test_new_block_makes_previous_jobs_stale(self):
        d, sent, _ = await self.make()
        await d.on_template(make_template(prev=PREV_A), "new_block")
        first = sent[0].job_id
        await d.on_template(make_template(prev=PREV_B, height=1001), "new_block")
        self.assertEqual(d.registry.lookup(first), (None, "stale"))

    async def test_ntime_follows_node_clock_not_local_clock(self):
        d, sent, clock = await self.make()
        tpl = make_template(curtime=1_700_000_000, mintime=1_699_999_000)
        await d.on_template(tpl, "new_block")
        self.assertEqual(sent[0].ntime, 1_700_000_000)
        clock["t"] += 25
        await d.rebroadcast()
        self.assertEqual(sent[1].ntime, 1_700_000_025)
        self.assertFalse(sent[1].clean_jobs)
        self.assertEqual(sent[1].template.template_id, sent[0].template.template_id)

    async def test_ntime_never_below_mintime(self):
        d, sent, _ = await self.make()
        await d.on_template(make_template(curtime=1_700_000_000, mintime=1_700_000_000), "new_block")
        self.assertGreaterEqual(sent[0].ntime, 1_700_000_000)

    async def test_rebroadcast_without_template_does_nothing(self):
        d, sent, _ = await self.make()
        self.assertIsNone(await d.rebroadcast())
        self.assertEqual(sent, [])

    async def test_periodic_rebroadcast_and_stop(self):
        d, sent, _ = await self.make(rebroadcast_interval=0.05)
        await d.on_template(make_template(), "new_block")
        await d.start()
        for _ in range(100):
            if len(sent) >= 3:
                break
            await asyncio.sleep(0.02)
        await d.stop()
        self.assertGreaterEqual(len(sent), 3)
        n = len(sent)
        await asyncio.sleep(0.15)
        self.assertEqual(len(sent), n)

    async def test_rebroadcast_survives_factory_error(self):
        d, sent, _ = await self.make(rebroadcast_interval=0.03)
        await d.on_template(make_template(), "new_block")
        calls = {"n": 0}
        orig = d.factory.build

        def flaky(*a, **k):
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("boom")
            return orig(*a, **k)
        d.factory.build = flaky
        await d.start()
        for _ in range(100):
            if len(sent) >= 2:
                break
            await asyncio.sleep(0.02)
        await d.stop()
        self.assertGreaterEqual(len(sent), 2)


if __name__ == "__main__":
    unittest.main()
