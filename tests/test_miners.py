import json
import math
import unittest

from xecpool.miners import (MIN_SHARES_FOR_RATE, MinerRegistry, RateRings, fanout)
from xecpool.shares import ShareRecord
from xecpool.vardiff import HASHES_PER_DIFF1


class Clock:
    def __init__(self, t=1_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


def rec(worker="rig1", status="accepted", credited=100.0, t=0.0, reason="share-ok", session="s1", hash_="0" * 8 + "f" * 56):
    return ShareRecord(time=t, session=session, ip="10.0.0.5", worker=worker, job_id="j", height=1, template_id="t",
                       difficulty=credited or 1.0, nonce=1, extranonce1="00", extranonce2="00", ntime=1, version=6,
                       version_bits=None, header_hex=None, hash=hash_, share_target=None, network_target=None,
                       meets_share_target=True, meets_network_target=False, status=status, reason=reason,
                       credited_difficulty=credited)


def connect(reg, clock, session="s1", worker="rig1", ip="10.0.0.5", address="Padr", agent="bitaxe/1.0"):
    reg.on_event({"type": "connected", "time": clock.t, "session": session, "ip": ip, "port": 1000})
    reg.on_event({"type": "subscribed", "time": clock.t, "session": session, "user_agent": agent})
    reg.on_event({"type": "authorized", "time": clock.t, "session": session, "worker": worker, "address": address, "ip": ip})


def disconnect(reg, clock, session="s1", reason="eof", workers=("rig1",)):
    reg.on_event({"type": "disconnected", "time": clock.t, "session": session, "ip": "10.0.0.5", "reason": reason,
                  "workers": list(workers), "accepted": 0, "rejected": 0, "stale": 0, "duration": 1})


def feed(reg, clock, seconds, interval, difficulty, worker="rig1", session="s1"):
    """Konstanter Share-Strom: alle `interval` s ein Share mit `difficulty`."""
    end = clock.t + seconds
    while clock.t < end:
        clock.t += interval
        reg.on_share(rec(worker=worker, credited=difficulty, t=clock.t, session=session))


class RingTest(unittest.TestCase):
    def test_sum_and_count_in_windows(self):
        r = RateRings()
        base = 10_000.0
        for i in range(100):                       # ein Share je 10 s, Wert 2
            r.add(base + i * 10, 2.0)
        now = base + 995
        total, n, length = r.window(now, 300)
        self.assertEqual(n, 30)
        self.assertAlmostEqual(total, 60.0)
        self.assertTrue(295 <= length <= 300)

    def test_old_data_is_ignored_and_slots_are_reused(self):
        r = RateRings()
        r.add(1000.0, 5.0)
        total, n, _ = r.window(1000.0 + 7200, 3600)       # 2 h spaeter
        self.assertEqual((total, n), (0.0, 0))
        r.add(1000.0 + 3600 + 1000, 7.0)                   # gleicher Slot (720 x 5 s spaeter): alter Wert muss weg
        total, n, _ = r.window(1000.0 + 3600 + 1001, 60)
        self.assertEqual((total, n), (7.0, 1))

    def test_24h_window_uses_coarse_ring(self):
        r = RateRings()
        for h in range(25):
            r.add(5000.0 + h * 3600, 1.0)
        total, n, length = r.window(5000.0 + 24 * 3600 + 10, 86400)
        self.assertEqual(n, 24)                             # das aelteste (25 h her) ist raus
        self.assertTrue(86340 < length <= 86400 + 60)

    def test_memory_is_bounded_regardless_of_rate(self):
        r = RateRings()
        for i in range(200_000):
            r.add(i * 0.01, 1.0)
        self.assertEqual(len(r._rings["fine"][2]), 720)
        self.assertEqual(len(r._rings["coarse"][2]), 1440)

    def test_future_and_past_shares_do_not_crash(self):
        r = RateRings()
        r.add(5000.0, 1.0)
        r.add(100.0, 1.0)                                   # Uhr springt zurueck
        total, n, _ = r.window(5000.0, 60)
        self.assertEqual((total, n), (1.0, 1))


class HashrateTest(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.reg = MinerRegistry(clock=self.clock, cache_seconds=0)
        connect(self.reg, self.clock)

    def hr(self, window):
        return self.reg.get("rig1")["hashrate"][window]

    def test_constant_stream_gives_the_true_hashrate_in_all_windows(self):
        D, interval = 1024.0, 10.0
        true = D * HASHES_PER_DIFF1 / interval
        feed(self.reg, self.clock, 25 * 3600, interval, D)
        for w in ("1m", "5m", "15m", "1h", "24h"):
            e = self.hr(w)
            self.assertIsNotNone(e["hashrate"], w)
            tol = 0.20 if w == "1m" else 0.07 if w == "5m" else 0.03
            self.assertAlmostEqual(e["hashrate"] / true, 1.0, delta=tol, msg=w)
            self.assertFalse(e["partial"], w)
        self.assertTrue(self.hr("1h")["reliable"])
        self.assertEqual(self.reg.get("rig1")["hashrate_current"], self.hr("5m")["hashrate"])
        self.assertTrue(self.reg.get("rig1")["hashrate_is_estimate"])

    def test_single_share_never_produces_a_value(self):
        feed(self.reg, self.clock, 1, 1, 500_000.0)         # ein einziger riesiger Share
        e = self.hr("1m")
        self.assertIsNone(e["hashrate"])
        self.assertEqual(e["shares"], 1)

    def test_two_shares_still_no_value_three_is_the_minimum(self):
        for n in (1, 2):
            reg = MinerRegistry(clock=self.clock, cache_seconds=0)
            connect(reg, self.clock, worker="x", session="sx")
            for i in range(n):
                self.clock.t += 1
                reg.on_share(rec(worker="x", credited=1000.0, t=self.clock.t))
            self.assertIsNone(reg.get("x")["hashrate"]["1m"]["hashrate"], n)
        self.assertEqual(MIN_SHARES_FOR_RATE, 3)
        for i in range(3):
            self.clock.t += 1
            self.reg.on_share(rec(credited=1000.0, t=self.clock.t))
        e = self.hr("1m")
        self.assertIsNotNone(e["hashrate"])
        self.assertFalse(e["reliable"])
        self.assertAlmostEqual(e["rel_error"], 1 / math.sqrt(3), places=3)

    def test_uncertainty_shrinks_with_more_shares(self):
        feed(self.reg, self.clock, 600, 5, 100.0)
        self.assertLess(self.hr("5m")["rel_error"], 0.15)
        self.assertTrue(self.hr("5m")["reliable"])

    def test_new_miner_is_not_underestimated_partial_window(self):
        D = 512.0
        feed(self.reg, self.clock, 120, 10, D)               # erst 2 Minuten beobachtet
        true = D * HASHES_PER_DIFF1 / 10
        e = self.hr("1h")
        self.assertTrue(e["partial"])
        self.assertAlmostEqual(e["hashrate"] / true, 1.0, delta=0.12)     # nicht durch 3600 s geteilt

    def test_no_shares_in_a_fully_observed_window_is_zero_not_none(self):
        feed(self.reg, self.clock, 400, 10, 100.0)
        self.clock.t += 400                                  # lange keine Shares mehr
        self.assertEqual(self.hr("1m")["hashrate"], 0.0)
        self.assertEqual(self.hr("5m")["hashrate"], 0.0)
        self.assertIsNotNone(self.hr("15m")["hashrate"])     # darin liegen noch Shares

    def test_unknown_while_window_not_fully_observed_and_empty(self):
        e = self.hr("1m")
        self.assertIsNone(e["hashrate"])                     # gerade erst gesehen, noch nichts beobachtet
        self.assertTrue(e["partial"])

    def test_rejected_shares_do_not_count(self):
        for i in range(20):
            self.clock.t += 5
            self.reg.on_share(rec(status="rejected", credited=None, t=self.clock.t, reason="low-difficulty"))
        self.assertEqual(self.hr("5m")["shares"], 0)

    def test_hashrate_follows_a_change(self):
        feed(self.reg, self.clock, 3600, 10, 1000.0)
        before = self.hr("5m")["hashrate"]
        feed(self.reg, self.clock, 900, 10, 4000.0)          # 4x schneller (gleiches Intervall, hoehere Diff)
        after = self.hr("5m")["hashrate"]
        self.assertAlmostEqual(after / before, 4.0, delta=0.4)

    def test_lifetime_average_uses_online_time_only(self):
        D = 1024.0
        feed(self.reg, self.clock, 1200, 10, D)
        disconnect(self.reg, self.clock)
        self.clock.t += 7200                                  # 2 h offline
        connect(self.reg, self.clock, session="s2")
        feed(self.reg, self.clock, 1200, 10, D, session="s2")
        m = self.reg.get("rig1")
        true = D * HASHES_PER_DIFF1 / 10
        self.assertAlmostEqual(m["hashrate_average"] / true, 1.0, delta=0.05)
        self.assertAlmostEqual(m["online_seconds"], 2400, delta=30)

    def test_average_needs_data(self):
        self.assertIsNone(self.reg.get("rig1")["hashrate_average"])
        feed(self.reg, self.clock, 30, 10, 100.0)
        self.assertIsNone(self.reg.get("rig1")["hashrate_average"])    # unter 60 s Online-Zeit


class ConnectionTest(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.reg = MinerRegistry(clock=self.clock, cache_seconds=0, silent_after=600)

    def test_miner_is_detected_automatically(self):
        self.assertEqual(self.reg.snapshot(), [])
        connect(self.reg, self.clock)
        m = self.reg.get("rig1")
        self.assertEqual((m["worker"], m["ip"], m["status"], m["online"], m["address"]), ("rig1", "10.0.0.5", "online", True, "Padr"))
        self.assertEqual((m["connects"], m["sessions"], m["user_agent"]), (1, 1, "bitaxe/1.0"))

    def test_connection_duration_and_offline_marking(self):
        connect(self.reg, self.clock)
        self.clock.t += 90
        m = self.reg.get("rig1")
        self.assertAlmostEqual(m["connected_for"], 90, delta=0.1)
        disconnect(self.reg, self.clock, reason="timeout")
        m = self.reg.get("rig1")
        self.assertEqual((m["status"], m["online"], m["connected_for"], m["sessions"]), ("offline", False, None, 0))
        self.assertEqual((m["disconnects"], m["abnormal_disconnects"], m["last_disconnect_reason"]), (1, 1, "timeout"))

    def test_clean_close_is_a_drop_but_not_abnormal(self):
        connect(self.reg, self.clock)
        disconnect(self.reg, self.clock, reason="eof")
        m = self.reg.get("rig1")
        self.assertEqual((m["disconnects"], m["abnormal_disconnects"]), (1, 0))

    def test_reconnect_keeps_counters_and_counts_connects(self):
        connect(self.reg, self.clock)
        self.reg.on_share(rec(t=self.clock.t))
        disconnect(self.reg, self.clock)
        self.clock.t += 30
        connect(self.reg, self.clock, session="s2", ip="10.0.0.9")
        m = self.reg.get("rig1")
        self.assertEqual((m["connects"], m["disconnects"], m["accepted"], m["ip"], m["status"]), (2, 1, 1, "10.0.0.9", "online"))
        self.assertEqual(len(self.reg.snapshot()), 1)

    def test_two_connections_with_the_same_worker_are_one_miner(self):
        connect(self.reg, self.clock, session="a", ip="10.0.0.1")
        connect(self.reg, self.clock, session="b", ip="10.0.0.2")
        m = self.reg.get("rig1")
        self.assertEqual((m["sessions"], m["ips"]), (2, ["10.0.0.1", "10.0.0.2"]))
        disconnect(self.reg, self.clock, session="a")
        self.assertTrue(self.reg.get("rig1")["online"])                  # b laeuft noch
        disconnect(self.reg, self.clock, session="b")
        self.assertFalse(self.reg.get("rig1")["online"])

    def test_one_connection_with_several_workers(self):
        self.reg.on_event({"type": "connected", "time": self.clock.t, "session": "p", "ip": "10.0.0.7", "port": 1})
        for w in ("w1", "w2"):
            self.reg.on_event({"type": "authorized", "time": self.clock.t, "session": "p", "worker": w, "address": "A", "ip": "10.0.0.7"})
        self.assertEqual({r["worker"] for r in self.reg.snapshot() if r["online"]}, {"w1", "w2"})
        disconnect(self.reg, self.clock, session="p", workers=("w1", "w2"))
        self.assertEqual(self.reg.totals()["miners_online"], 0)

    def test_unknown_disconnect_is_ignored(self):
        disconnect(self.reg, self.clock, session="ghost")
        self.assertEqual(self.reg.snapshot(), [])

    def test_silent_status_when_connected_but_no_shares(self):
        connect(self.reg, self.clock)
        self.clock.t += 300
        self.assertEqual(self.reg.get("rig1")["status"], "online")
        self.clock.t += 400
        self.assertEqual(self.reg.get("rig1")["status"], "silent")
        self.reg.on_share(rec(t=self.clock.t))
        self.assertEqual(self.reg.get("rig1")["status"], "online")
        self.clock.t += 700
        self.assertEqual(self.reg.get("rig1")["status"], "silent")

    def test_attempts_log_and_last_attempt(self):
        self.reg.on_event({"type": "connected", "time": 10.0, "session": "x", "ip": "1.2.3.4", "port": 1})
        self.reg.on_event({"type": "authorize_failed", "time": 11.0, "session": "x", "ip": "1.2.3.4", "reason": "invalid worker name", "username": "bad name"})
        self.reg.on_event({"type": "connection_rejected", "time": 12.0, "ip": "5.6.7.8"})
        outcomes = [a["outcome"] for a in self.reg.recent_attempts()]
        self.assertEqual(outcomes, ["rejected_limit", "auth_failed", "connected"])             # neueste zuerst
        self.assertEqual(self.reg.recent_attempts()[1]["username"], "bad name")
        self.clock.t = 100.0
        connect(self.reg, self.clock, session="y", ip="1.2.3.4")
        self.clock.t = 150.0
        self.reg.on_event({"type": "connected", "time": 150.0, "session": "z", "ip": "1.2.3.4", "port": 2})   # neuer Versuch derselben IP
        self.assertEqual(self.reg.get("rig1")["last_attempt_at"], 150.0)
        self.assertEqual(self.reg.get("rig1")["last_connect_at"], 100.0)

    def test_attempt_log_is_bounded(self):
        reg = MinerRegistry(clock=self.clock, max_attempts=50)
        for i in range(500):
            reg.on_event({"type": "connection_rejected", "time": float(i), "ip": f"9.9.{i % 250}.1"})
        self.assertEqual(len(reg.attempts), 50)
        self.assertLessEqual(len(reg._ip_last_attempt), 2000)

    def test_share_difficulty_is_tracked_from_events(self):
        connect(self.reg, self.clock)
        self.reg.on_event({"type": "difficulty_changed", "session": "s1", "worker": "rig1", "ip": "10.0.0.5",
                           "old": None, "new": 256.0, "reason": "initial", "hashrate": None})
        self.assertEqual(self.reg.get("rig1")["share_difficulty"], 256.0)
        self.reg.on_event({"type": "difficulty_changed", "session": "s1", "worker": "rig1", "ip": "10.0.0.5",
                           "old": 256.0, "new": 1024.0, "reason": "retarget", "hashrate": 1e12})
        self.assertEqual(self.reg.get("rig1")["share_difficulty"], 1024.0)


class ShareCounterTest(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.reg = MinerRegistry(clock=self.clock, cache_seconds=0)
        connect(self.reg, self.clock)

    def test_counters_and_breakdown(self):
        self.reg.on_share(rec(t=1.0))
        self.reg.on_share(rec(t=2.0, status="block_candidate", reason="network-target-reached"))
        self.reg.on_share(rec(t=3.0, status="rejected", credited=None, reason="low-difficulty"))
        self.reg.on_share(rec(t=4.0, status="stale", credited=None, reason="stale-job"))
        self.reg.on_share(rec(t=5.0, status="duplicate", credited=None, reason="duplicate-share"))
        m = self.reg.get("rig1")
        self.assertEqual((m["accepted"], m["rejected"], m["stale"], m["duplicates"], m["block_candidates"]), (2, 3, 1, 1, 1))
        self.assertEqual(m["rejected_by_reason"], {"low-difficulty": 1, "stale-job": 1, "duplicate-share": 1})
        self.assertEqual(m["last_share_at"], 5.0)

    def test_blocks_accepted_only_counted_when_node_accepted(self):
        self.reg.on_block_event({"type": "block_candidate", "worker": "rig1"})
        self.reg.on_block_event({"type": "block_rejected", "worker": "rig1"})
        self.assertEqual(self.reg.get("rig1")["blocks_accepted"], 0)
        self.reg.on_block_event({"type": "block_accepted", "worker": "rig1"})
        self.reg.on_block_event({"type": "block_accepted", "worker": "nobody"})
        self.assertEqual(self.reg.get("rig1")["blocks_accepted"], 1)

    def test_best_share_difficulty_from_hash(self):
        small = "00000000" + "00ff" + "0" * 52               # sehr kleiner Hash = hohe Difficulty
        big = "0000ffff" + "f" * 56
        self.reg.on_share(rec(t=1.0, hash_=big))
        low = self.reg.get("rig1")["best_share_difficulty"]
        self.reg.on_share(rec(t=2.0, hash_=small))
        high = self.reg.get("rig1")["best_share_difficulty"]
        self.assertGreater(high, low)
        self.reg.on_share(rec(t=3.0, hash_=big))
        self.assertEqual(self.reg.get("rig1")["best_share_difficulty"], high)    # bleibt das Maximum

    def test_share_from_unknown_miner_creates_it_offline(self):
        self.reg.on_share(rec(worker="late", t=7.0))
        m = self.reg.get("late")
        self.assertEqual((m["status"], m["accepted"]), ("offline", 1))

    def test_garbage_hash_is_ignored(self):
        self.reg.on_share(rec(t=1.0, hash_="not-hex"))
        self.reg.on_share(rec(t=2.0, hash_=None))
        self.assertEqual(self.reg.get("rig1")["accepted"], 2)


class TotalsTest(unittest.TestCase):
    def test_pool_totals_equal_sum_of_miners(self):
        clock = Clock()
        reg = MinerRegistry(clock=clock, cache_seconds=0)
        connect(reg, clock, "a", "ra", "10.0.0.1")
        connect(reg, clock, "b", "rb", "10.0.0.2")
        feed(reg, clock, 1200, 10, 1000.0, worker="ra", session="a")
        end = clock.t
        clock.t -= 1200
        feed(reg, clock, 1200, 5, 500.0, worker="rb", session="b")
        clock.t = end
        t = reg.totals()
        ha, hb = reg.get("ra")["hashrate"]["5m"]["hashrate"], reg.get("rb")["hashrate"]["5m"]["hashrate"]
        self.assertAlmostEqual(t["hashrate"]["5m"]["hashrate"], ha + hb, delta=(ha + hb) * 0.02)
        self.assertEqual((t["miners_total"], t["miners_online"], t["miners_offline"]), (2, 2, 0))
        self.assertEqual(t["accepted"], reg.get("ra")["accepted"] + reg.get("rb")["accepted"])
        disconnect(reg, clock, "b", workers=("rb",))
        self.assertEqual(reg.totals()["miners_offline"], 1)
        self.assertTrue(t["hashrate_is_estimate"])

    def test_empty_pool(self):
        t = MinerRegistry(clock=Clock()).totals()
        self.assertEqual((t["miners_total"], t["accepted"]), (0, 0))
        self.assertIsNone(t["hashrate"]["1h"]["hashrate"])


class LimitsAndPersistenceTest(unittest.TestCase):
    def test_miner_table_is_bounded_and_evicts_offline_first(self):
        clock = Clock()
        reg = MinerRegistry(clock=clock, max_miners=5, cache_seconds=0)
        connect(reg, clock, "keep", "online1", "10.0.0.1")
        for i in range(10):
            clock.t += 1
            reg.on_share(rec(worker=f"junk{i}", t=clock.t))
        self.assertLessEqual(len(reg.miners), 5)
        self.assertIn("online1", reg.miners)                                     # Online-Miner werden nie verdraengt

    def test_all_online_table_refuses_new_miners_without_crashing(self):
        clock = Clock()
        reg = MinerRegistry(clock=clock, max_miners=2, cache_seconds=0)
        connect(reg, clock, "a", "r1")
        connect(reg, clock, "b", "r2")
        connect(reg, clock, "c", "r3")
        reg.on_share(rec(worker="r4", t=clock.t))
        self.assertEqual(len(reg.miners), 2)
        self.assertEqual(reg.dropped_miners, 2)

    def test_export_import_roundtrip_keeps_counters_not_windows(self):
        clock = Clock()
        reg = MinerRegistry(clock=clock, cache_seconds=0)
        connect(reg, clock)
        feed(reg, clock, 1200, 10, 1000.0)
        disconnect(reg, clock, reason="timeout")
        state = json.loads(json.dumps(reg.export_state()))       # muss JSON-tauglich sein
        new = MinerRegistry(clock=clock, cache_seconds=0)
        self.assertEqual(new.import_state(state), 1)
        a, b = reg.get("rig1"), new.get("rig1")
        for key in ("accepted", "rejected", "disconnects", "abnormal_disconnects", "online_seconds", "first_seen",
                    "best_share_difficulty", "connects", "last_disconnect_reason"):
            self.assertEqual(a[key], b[key], key)
        self.assertEqual(b["status"], "offline")
        self.assertEqual(b["hashrate"]["5m"]["shares"], 0)                       # Fenster beginnen leer

    def test_import_is_tolerant_with_incomplete_and_garbage_rows(self):
        clock = Clock(5000.0)
        reg = MinerRegistry(clock=clock)
        rows = [1, "x", {}, {"worker": 5}, {"worker": ""}, {"worker": "ok", "accepted": 3},
                {"worker": "typed", "accepted": "many", "rejected": -4, "connects": True, "ip": 7,
                 "rejected_by_reason": {"low-difficulty": 2, 5: 1, "bad": -1, "x": "y"}, "credited_sum": float("nan")}]
        self.assertEqual(reg.import_state(rows), 2)
        ok = reg.get("ok")
        self.assertEqual((ok["accepted"], ok["first_seen"], ok["last_seen"], ok["status"]), (3, 5000.0, 5000.0, "offline"))
        t = reg.get("typed")
        self.assertEqual((t["accepted"], t["rejected"], t["connects"], t["ip"]), (0, 0, 0, None))
        self.assertEqual(t["rejected_by_reason"], {"low-difficulty": 2})
        json.dumps(reg.snapshot())

    def test_import_respects_the_miner_limit(self):
        reg = MinerRegistry(clock=Clock(), max_miners=3)
        self.assertEqual(reg.import_state([{"worker": f"w{i}"} for i in range(10)]), 3)

    def test_snapshot_is_json_serialisable_sorted_and_cached(self):
        clock = Clock()
        reg = MinerRegistry(clock=clock, cache_seconds=1.0)
        connect(reg, clock, "a", "zeta", "10.0.0.1")
        connect(reg, clock, "b", "alpha", "10.0.0.2")
        disconnect(reg, clock, "b", workers=("alpha",))
        rows = reg.snapshot()
        json.dumps(rows)
        self.assertEqual([r["worker"] for r in rows], ["zeta", "alpha"])        # online zuerst
        self.assertIs(reg.snapshot(), rows)                                       # Cache
        reg.on_share(rec(worker="zeta", t=clock.t))
        self.assertIsNot(reg.snapshot(), rows)                                    # Ereignis leert den Cache

    def test_fanout_isolates_failures(self):
        got = []

        def boom(x):
            raise RuntimeError("x")
        import logging
        logging.getLogger("xecpool.miners").setLevel(logging.CRITICAL)
        try:
            fanout(boom, got.append)("v")
        finally:
            logging.getLogger("xecpool.miners").setLevel(logging.NOTSET)
        self.assertEqual(got, ["v"])


if __name__ == "__main__":
    unittest.main()


class BlockCountTest(unittest.TestCase):
    def test_the_same_block_is_never_counted_twice_even_if_announced_twice(self):
        reg = MinerRegistry(clock=Clock(), cache_seconds=0)
        connect(reg, Clock(), worker="rig1")
        ev = {"type": "block_accepted", "worker": "rig1", "hash": "aa" * 32}
        reg.on_block_event(ev)
        reg.on_block_event(dict(ev))
        self.assertEqual(reg.get("rig1")["blocks_accepted"], 1)
        reg.on_block_event({**ev, "hash": "bb" * 32})
        self.assertEqual(reg.get("rig1")["blocks_accepted"], 2)

    def test_counted_block_memory_is_bounded(self):
        reg = MinerRegistry(clock=Clock(), cache_seconds=0)
        connect(reg, Clock(), worker="rig1")
        for i in range(1500):
            reg.on_block_event({"type": "block_accepted", "worker": "rig1", "hash": f"{i:064x}"})
        self.assertLessEqual(len(reg._counted_blocks), 1000)
