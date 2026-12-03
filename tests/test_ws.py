import asyncio
import logging
import unittest

from app.ws import Hub, Publisher


class HubTest(unittest.IsolatedAsyncioTestCase):
    async def test_publish_reaches_all_subscribers_in_order(self):
        hub = Hub()
        a, b = hub.subscribe(), hub.subscribe()
        self.assertEqual(hub.publish("overview", {"n": 1}), 2)
        hub.publish("overview", {"n": 2})
        self.assertEqual([(await a.get())["data"]["n"] for _ in range(2)], [1, 2])
        self.assertEqual((await b.get())["topic"], "overview")
        self.assertEqual(hub.clients, 2)

    async def test_topic_filter(self):
        hub = Hub()
        only_blocks, everything = hub.subscribe({"blocks"}), hub.subscribe()
        self.assertEqual(hub.publish("overview", {}), 1)
        self.assertEqual(hub.publish("blocks", {"h": 1}), 2)
        self.assertEqual((await only_blocks.get())["topic"], "blocks")
        self.assertEqual(everything.queue.qsize(), 2)

    async def test_max_clients_and_unsubscribe(self):
        hub = Hub(max_clients=2)
        a, b = hub.subscribe(), hub.subscribe()
        self.assertIsNone(hub.subscribe())
        a.close()
        self.assertEqual(hub.clients, 1)
        self.assertIsNotNone(hub.subscribe())
        a.close()                                         # doppeltes Schliessen ist harmlos
        self.assertEqual(hub.clients, 2)

    async def test_slow_client_loses_oldest_messages_and_never_blocks_others(self):
        hub = Hub(queue_size=5)
        slow, fast = hub.subscribe(), hub.subscribe()
        for i in range(20):
            hub.publish("t", {"i": i})
            await fast.get()                              # der schnelle Client liest alles
        self.assertEqual(slow.queue.qsize(), 5)
        self.assertEqual(slow.dropped, 15)
        self.assertEqual([(await slow.get())["data"]["i"] for _ in range(5)], [15, 16, 17, 18, 19])   # die neuesten bleiben
        self.assertEqual(fast.dropped, 0)

    async def test_publish_is_non_blocking_without_subscribers(self):
        hub = Hub()
        self.assertEqual(hub.publish("t", {}), 0)
        self.assertEqual(hub.published, 1)


class PublisherTest(unittest.IsolatedAsyncioTestCase):
    async def test_only_computes_snapshots_when_someone_listens(self):
        hub, calls = Hub(), []

        async def snap():
            calls.append(1)
            return {"x": len(calls)}
        pub = Publisher(hub, snap, interval=0.01)
        await pub.tick()
        self.assertEqual(calls, [])
        sub = hub.subscribe()
        await pub.tick()
        self.assertEqual((await sub.get())["data"], {"x": 1})

    async def test_loop_publishes_and_survives_errors(self):
        hub, state = Hub(), {"n": 0}

        async def snap():
            state["n"] += 1
            if state["n"] == 1:
                raise RuntimeError("boom")
            return {"n": state["n"]}
        sub = hub.subscribe()
        pub = Publisher(hub, snap, interval=0.01)
        logging.getLogger("xecpool.ws").setLevel(logging.CRITICAL)
        try:
            await pub.start()
            msg = await asyncio.wait_for(sub.get(), 2)
            await pub.stop()
        finally:
            logging.getLogger("xecpool.ws").setLevel(logging.NOTSET)
        self.assertEqual(msg["data"]["n"], 2)
        self.assertIsNone(pub._task)


if __name__ == "__main__":
    unittest.main()
