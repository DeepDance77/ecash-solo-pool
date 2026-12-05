import asyncio
import json
import os
import tempfile
import unittest

from app.db import Database
from app.events import EventSink
from xecpool.miners import MinerRegistry
from xecpool.shares import ShareRecord


def share(status="accepted", t=100.0, worker="rig1", reason="share-ok", credited=100.0, header="ab" * 80, **kw):
    base = dict(time=t, session="s1", ip="10.0.0.5", worker=worker, job_id="j1", height=7, template_id="t1",
                difficulty=100.0, nonce=5, extranonce1="0a0b0c0d", extranonce2="00000001", ntime=1700000000, version=6,
                version_bits=None, header_hex=header, hash="00" * 32, share_target="ff" * 32, network_target="00" * 32,
                meets_share_target=True, meets_network_target=False, status=status, reason=reason,
                credited_difficulty=credited)
    base.update(kw)
    return ShareRecord(**base)


def block_ev(typ="block_candidate", status="candidate", t=200.0, conf=None, history=None, block_hex="deadbeef", **kw):
    ev = dict(type=typ, time=t, hash="aa" * 32, height=1234, prev_hash="bb" * 32, found_at=190.0, worker="rig1",
              session="s1", template_id="t1", reward_units=17_000_000, payout_script="76a914" + "00" * 20 + "88ac",
              payout_address="Paddr", header_hex="cd" * 80, status=status, submit_result=None, reject_reason=None,
              rpc_code=None, confirmations=conf, submit_attempts=0, history=history or [[190.0, status, "note"]],
              updated_at=t)
    if block_hex is not None:
        ev["block_hex"] = block_hex
    ev.update(kw)
    return ev


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Database(os.path.join(self.tmp.name, "pool.db")).open()
        self.settings = {"store_accepted_shares": True, "share_retention_days": 7, "event_retention_days": 90}
        self.clock = [1000.0]
        self.sink = EventSink(self.db, lambda: self.settings, clock=lambda: self.clock[0])

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def rows(self, table, where="1=1"):
        return self.db.query(f"SELECT * FROM {table} WHERE {where}")


class ShareStorageTest(Base):
    def test_shares_are_written_in_one_batch(self):
        for i in range(50):
            self.sink.on_share(share(t=100.0 + i))
        self.assertEqual(self.db.table_counts()["shares"], 0)          # noch nichts: nie blockierend
        self.assertEqual(self.sink.flush(), 50)
        r = self.rows("shares", "time=100.0")[0]
        self.assertEqual((r["worker"], r["status"], r["reason"], r["height"], r["credited_difficulty"], r["nonce"],
                          r["meets_share_target"], r["meets_network_target"]), ("rig1", "accepted", "share-ok", 7, 100.0, 5, 1, 0))
        self.assertEqual(self.sink.flush(), 0)

    def test_accepted_shares_drop_the_bulky_header_but_diagnostics_keep_it(self):
        self.sink.on_share(share("accepted", t=1))
        self.sink.on_share(share("rejected", t=2, reason="low-difficulty", credited=None))
        self.sink.on_share(share("block_candidate", t=3, reason="network-target-reached"))
        self.sink.flush()
        by = {r["status"]: r for r in self.rows("shares")}
        self.assertIsNone(by["accepted"]["header_hex"])
        self.assertEqual(len(by["rejected"]["header_hex"]), 160)
        self.assertEqual(len(by["block_candidate"]["header_hex"]), 160)

    def test_setting_can_disable_storing_accepted_shares_only(self):
        self.settings["store_accepted_shares"] = False
        self.sink.on_share(share("accepted", t=1))
        self.sink.on_share(share("rejected", t=2, credited=None))
        self.sink.on_share(share("block_candidate", t=3))
        self.sink.on_share(share("stale", t=4, credited=None, reason="stale-job"))
        self.sink.flush()
        self.assertEqual(sorted(r["status"] for r in self.rows("shares")), ["block_candidate", "rejected", "stale"])
        self.assertEqual(self.sink.stats["skipped_shares"], 1)

    def test_overload_drops_oldest_shares_and_counts_them(self):
        sink = EventSink(self.db, lambda: self.settings, max_shares=100)
        for i in range(250):
            sink.on_share(share(t=float(i)))
        self.assertEqual(sink.stats["dropped_shares"], 150)
        sink.flush()
        times = sorted(r["time"] for r in self.rows("shares"))
        self.assertEqual((len(times), times[0], times[-1]), (100, 150.0, 249.0))          # die neuesten bleiben

    def test_accepts_dicts_as_well_as_records(self):
        self.sink.on_share(share(t=5).to_dict())
        self.sink.flush()
        self.assertEqual(self.db.table_counts()["shares"], 1)


class ConnectionAndEventTest(Base):
    def test_connection_lifecycle_is_one_row_per_session(self):
        s = self.sink
        s.on_event({"type": "connected", "time": 10.0, "session": "a1", "ip": "10.0.0.5", "port": 5555})
        s.on_event({"type": "subscribed", "time": 10.1, "session": "a1", "user_agent": "bitaxe/2.0"})
        s.on_event({"type": "authorized", "time": 10.2, "session": "a1", "worker": "rig1", "address": "P", "ip": "10.0.0.5"})
        s.flush()
        r = self.rows("miner_connections")[0]
        self.assertEqual((r["worker"], r["user_agent"], r["authorized_at"], r["disconnected_at"]), ("rig1", "bitaxe/2.0", 10.2, None))
        s.on_event({"type": "disconnected", "time": 70.0, "session": "a1", "ip": "10.0.0.5", "reason": "eof",
                    "accepted": 5, "rejected": 1, "stale": 0, "duration": 60.0})
        s.flush()
        rows = self.rows("miner_connections")
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["reason"], rows[0]["accepted"], rows[0]["duration"], rows[0]["disconnected_at"]), ("eof", 5, 60.0, 70.0))

    def test_disconnect_without_known_connect_still_recorded(self):
        self.sink.on_event({"type": "disconnected", "time": 100.0, "session": "zz", "ip": "1.1.1.1", "reason": "timeout",
                            "accepted": 0, "rejected": 0, "stale": 0, "duration": 30.0})
        self.sink.flush()
        r = self.rows("miner_connections")[0]
        self.assertEqual((r["session"], r["connected_at"], r["reason"]), ("zz", 70.0, "timeout"))

    def test_second_worker_on_same_session_does_not_overwrite_the_first(self):
        self.sink.on_event({"type": "connected", "time": 1.0, "session": "p", "ip": "i", "port": 1})
        for w in ("w1", "w2"):
            self.sink.on_event({"type": "authorized", "time": 2.0, "session": "p", "worker": w})
        self.sink.flush()
        self.assertEqual(self.rows("miner_connections")[0]["worker"], "w1")

    def test_difficulty_changes_and_warnings(self):
        s = self.sink
        s.on_event({"type": "difficulty_changed", "time": 5.0, "session": "a", "worker": "rig1", "ip": "i",
                    "old": None, "new": 256.0, "reason": "initial", "hashrate": None})
        s.on_event({"type": "difficulty_changed", "time": 65.0, "session": "a", "worker": "rig1", "ip": "i",
                    "old": 256.0, "new": 1024.0, "reason": "burst", "hashrate": 1e12})
        s.on_event({"type": "authorize_failed", "time": 7.0, "session": "a", "ip": "1.2.3.4", "reason": "invalid worker name",
                    "username": "bad name"})
        s.on_event({"type": "connection_rejected", "time": 8.0, "ip": "5.6.7.8"})
        s.on_event({"type": "something_new", "time": 9.0, "x": 1})
        s.flush()
        d = self.rows("difficulty_changes")
        self.assertEqual([(r["old"], r["new"], r["reason"]) for r in d], [(None, 256.0, "initial"), (256.0, 1024.0, "burst")])
        ev = {r["type"]: r for r in self.rows("pool_events")}
        self.assertEqual(ev["authorize_failed"]["level"], "WARNING")
        self.assertEqual(json.loads(ev["authorize_failed"]["data"])["username"], "bad name")
        self.assertEqual(ev["something_new"]["level"], "INFO")

    def test_internal_error_goes_to_error_log_and_events(self):
        self.sink.on_event({"type": "internal_error", "time": 3.0, "session": "a"})
        self.sink.flush()
        self.assertEqual(self.rows("error_log")[0]["source"], "stratum")
        self.assertEqual(self.rows("pool_events")[0]["level"], "ERROR")

    def test_event_payloads_are_size_limited(self):
        self.sink.on_event({"type": "weird", "time": 1.0, "blob": "x" * 100_000})
        self.sink.flush()
        self.assertLessEqual(len(self.rows("pool_events")[0]["data"]), 4000)


class BlockStorageTest(Base):
    def test_lifecycle_updates_one_row_and_keeps_the_block_hex(self):
        s = self.sink
        s.on_block_event(block_ev())
        s.on_block_event(block_ev("block_submitted", "submitted", t=201.0, block_hex=None))
        s.on_block_event(block_ev("block_accepted", "node_accepted", t=202.0, conf=1, block_hex=None,
                                  history=[[190.0, "candidate", "n"], [202.0, "node_accepted", "accepted by node"]]))
        s.on_block_event(block_ev("block_mature", "mature", t=999.0, conf=501, block_hex=None))
        s.flush()
        blocks = self.rows("blocks")
        self.assertEqual(len(blocks), 1)
        b = blocks[0]
        self.assertEqual((b["status"], b["confirmations"], b["block_hex"], b["height"], b["worker"], b["reward_units"]),
                         ("mature", 501, "deadbeef", 1234, "rig1", 17_000_000))        # Hex bleibt trotz spaeterer Updates
        events = self.rows("block_events")
        self.assertEqual([e["type"] for e in events], ["block_candidate", "block_submitted", "block_accepted", "block_mature"])
        self.assertEqual(json.loads(b["history"]), [[190.0, "mature", "note"]])      # Historie des letzten Ereignisses

    def test_rejected_block_keeps_reason(self):
        self.sink.on_block_event(block_ev("block_rejected", "rejected", reject_reason="CheckBlock failed (-100): bad-cb-amount",
                                          rpc_code=-100))
        self.sink.flush()
        b = self.rows("blocks")[0]
        self.assertEqual((b["status"], b["rpc_code"], "bad-cb-amount" in b["reject_reason"]), ("rejected", -100, True))

    def test_blocks_and_errors_are_never_dropped_under_overload(self):
        sink = EventSink(self.db, lambda: self.settings, max_shares=10, max_events=10)
        for i in range(500):
            sink.on_share(share(t=float(i)))
            sink.on_event({"type": "noise", "time": float(i)})
        sink.on_block_event(block_ev())
        sink.log_error("test", "something broke", {"a": 1})
        sink.flush()
        self.assertEqual(self.db.table_counts()["blocks"], 1)
        self.assertEqual(self.rows("error_log")[0]["message"], "something broke")
        self.assertEqual(sink.stats["dropped_shares"], 490)
        self.assertEqual(sink.stats["dropped_events"], 490)


class FailureTest(Base):
    def test_database_outage_keeps_everything_and_catches_up_later(self):
        s = self.sink
        for i in range(20):
            s.on_share(share(t=float(i)))
        s.on_event({"type": "connected", "time": 1.0, "session": "a", "ip": "i", "port": 1})
        s.on_block_event(block_ev())
        s.log_error("t", "m")
        path = self.db.path
        self.db.close()                                            # Datenbank "faellt aus"
        self.assertEqual(s.flush(), 0)
        self.assertEqual(s.stats["flush_errors"], 1)
        self.assertEqual(s.pending(), 20 + 1 + 1 + 1)
        s.on_share(share(t=99.0))                                 # waehrenddessen laeuft die Anwendung weiter
        self.db.open()
        self.assertEqual(s.flush(), 24)
        counts = self.db.table_counts()
        self.assertEqual((counts["shares"], counts["blocks"], counts["error_log"], counts["miner_connections"]), (21, 1, 1, 1))
        self.assertEqual(s.pending(), 0)

    def test_failed_transaction_is_rolled_back_completely(self):
        s = self.sink
        s.on_share(share(t=1.0))
        s.on_block_event({"type": "block_candidate", "time": 1.0, "hash": "aa" * 32})          # unvollstaendig: height fehlt
        self.assertEqual(s.flush(), 0)
        self.assertEqual(self.db.table_counts()["shares"], 0)                                # nichts halb geschrieben
        self.assertEqual(s.stats["flush_errors"], 1)


class NodeStatusAndMinersTest(Base):
    def test_node_status_is_rate_limited_but_state_changes_are_written(self):
        s = EventSink(self.db, lambda: self.settings, node_status_interval=60.0)
        base = {"state": "synced", "chain": "main", "blocks": 100, "headers": 100, "peers": 8, "sync_percent_estimate": 99.9,
                "difficulty_tip": 7.5}
        for i in range(30):
            s.record_node_status({**base, "updated_at": 1000.0 + i})
        s.record_node_status({**base, "state": "no_peers", "updated_at": 1031.0})
        s.record_node_status({**base, "updated_at": 1100.0})
        s.flush()
        rows = self.rows("node_status")
        self.assertEqual([r["state"] for r in rows], ["synced", "no_peers", "synced"])
        self.assertEqual((rows[0]["blocks"], rows[0]["peers"], rows[0]["difficulty"]), (100, 8, 7.5))
        self.assertEqual(json.loads(rows[0]["data"])["chain"], "main")

    def test_miner_counters_roundtrip_through_the_database(self):
        clock = [5000.0]
        reg = MinerRegistry(clock=lambda: clock[0], cache_seconds=0)
        reg.on_event({"type": "authorized", "time": 5000.0, "session": "s", "worker": "rig1", "address": "Padr", "ip": "10.0.0.5"})
        for i in range(5):
            reg.on_share(share(t=5001.0 + i))
        reg.on_share(share("rejected", t=5010.0, credited=None, reason="low-difficulty"))
        clock[0] = 5100.0
        reg.on_event({"type": "disconnected", "time": 5100.0, "session": "s", "reason": "timeout", "workers": ["rig1"]})
        self.sink.save_miners(reg.export_state())
        self.sink.flush()
        reg2 = MinerRegistry(clock=lambda: clock[0], cache_seconds=0)
        self.assertEqual(reg2.import_state(self.sink.load_miners()), 1)
        a, b = reg.get("rig1"), reg2.get("rig1")
        for k in ("accepted", "rejected", "disconnects", "abnormal_disconnects", "online_seconds", "first_seen", "address",
                  "rejected_by_reason", "best_share_difficulty", "last_disconnect_reason"):
            self.assertEqual(a[k], b[k], k)
        self.sink.save_miners(reg.export_state())                      # zweites Mal: Update statt Duplikat
        self.sink.flush()
        self.assertEqual(self.db.table_counts()["miners"], 1)


class PruneAndRunTest(Base):
    def test_prune_applies_retention_and_keeps_important_data(self):
        day = 86400.0
        now = 100 * day
        self.sink.on_share(share(t=now - 8 * day))
        self.sink.on_share(share(t=now - 1 * day))
        self.sink.on_event({"type": "difficulty_changed", "time": now - 100 * day, "new": 1.0, "reason": "x"})
        self.sink.on_event({"type": "difficulty_changed", "time": now - 10 * day, "new": 2.0, "reason": "x"})
        self.sink.on_block_event(block_ev(t=now - 99 * day, found_at=now - 99 * day))
        self.sink.log_error("t", "old", None)
        self.sink.flush()
        self.db.execute("UPDATE error_log SET time=?", (now - 200 * day,))
        out = self.sink.prune(now)
        self.assertEqual((out["shares"], out["difficulty_changes"], out["error_log"]), (1, 1, 1))
        self.assertEqual(self.db.table_counts()["shares"], 1)
        self.assertEqual(self.db.table_counts()["blocks"], 1)                      # Bloecke werden nie geloescht
        self.assertEqual(self.db.table_counts()["block_events"], 1)

    def test_shorter_retention_setting_is_honoured(self):
        now = 50 * 86400.0
        self.sink.on_share(share(t=now - 3 * 86400))
        self.sink.flush()
        self.settings["share_retention_days"] = 2
        self.assertEqual(self.sink.prune(now)["shares"], 1)

    def test_background_loop_flushes_and_final_flush_on_stop(self):
        async def scenario():
            await self.sink.start(interval=0.02)
            self.sink.on_share(share(t=1.0))
            await asyncio.sleep(0.15)
            self.assertEqual(self.db.table_counts()["shares"], 1)
            self.sink.on_share(share(t=2.0, nonce=6))
            await self.sink.stop()                                              # Rest wird noch geschrieben
            self.assertEqual(self.db.table_counts()["shares"], 2)
        asyncio.run(scenario())


if __name__ == "__main__":
    unittest.main()


class RoundBestTest(Base):
    """Beste Share-Difficulty seit dem letzten gefundenen Block."""

    @staticmethod
    def _hash_for(diff: float) -> str:
        from xecpool.target import DIFF1_TARGET
        return format(int(DIFF1_TARGET / diff), "064x")

    def test_tracks_maximum_of_valid_shares_only(self):
        self.sink.on_share(share(hash=self._hash_for(50.0)))
        self.sink.on_share(share(hash=self._hash_for(900.0), worker="rig2"))
        self.sink.on_share(share(hash=self._hash_for(300.0)))
        self.sink.on_share(share(status="rejected", reason="low-difficulty", hash=self._hash_for(99999.0)))
        info = self.sink.round_info()
        self.assertAlmostEqual(info["best_difficulty"], 900.0, delta=0.001)
        self.assertEqual(info["best_worker"], "rig2")

    def test_zero_hash_is_ignored(self):
        self.sink.on_share(share())
        self.assertEqual(self.sink.round_info()["best_difficulty"], 0.0)

    def test_new_block_restarts_count_and_keeps_previous(self):
        self.sink.on_share(share(hash=self._hash_for(900.0)))
        self.clock[0] = 2000.0
        self.sink.on_block_event(block_ev())
        info = self.sink.round_info()
        self.assertEqual(info["best_difficulty"], 0.0)
        self.assertEqual(info["since"], 2000.0)
        self.assertAlmostEqual(info["prev_best_difficulty"], 900.0, delta=0.001)
        self.sink.on_share(share(hash=self._hash_for(40.0)))
        self.assertAlmostEqual(self.sink.round_info()["best_difficulty"], 40.0, delta=0.001)

    def test_later_events_of_same_block_do_not_restart(self):
        self.sink.on_block_event(block_ev())
        self.sink.on_share(share(hash=self._hash_for(70.0)))
        self.sink.on_block_event(block_ev(typ="block_update", status="node_accepted"))
        self.assertAlmostEqual(self.sink.round_info()["best_difficulty"], 70.0, delta=0.001)

    def test_survives_restart(self):
        self.sink.on_share(share(hash=self._hash_for(123.0)))
        self.sink.flush()
        again = EventSink(self.db, lambda: self.settings, clock=lambda: self.clock[0])
        again.load_round()
        self.assertAlmostEqual(again.round_info()["best_difficulty"], 123.0, delta=0.001)
        self.assertEqual(again.round_info()["best_worker"], "rig1")

    def test_counts_even_when_accepted_shares_are_not_stored(self):
        self.settings["store_accepted_shares"] = False
        self.sink.on_share(share(hash=self._hash_for(10.0)))
        self.assertAlmostEqual(self.sink.round_info()["best_difficulty"], 10.0, delta=0.001)


class RoundBackfillTest(Base):
    def test_first_start_recomputes_from_stored_shares_since_last_block(self):
        from xecpool.target import DIFF1_TARGET
        h = lambda d: format(int(DIFF1_TARGET / d), "064x")
        self.sink.on_share(share(t=50.0, hash=h(5000.0)))        # vor dem Block, zaehlt nicht mehr
        self.sink.on_block_event(block_ev(found_at=100.0))
        self.sink.flush()
        self.sink.on_share(share(t=150.0, hash=h(800.0), worker="rigA"))
        self.sink.on_share(share(t=160.0, hash=h(300.0)))
        self.sink.flush()
        self.db.execute("DELETE FROM pool_round")
        again = EventSink(self.db, lambda: self.settings, clock=lambda: 9999.0)
        again.load_round()
        info = again.round_info()
        self.assertAlmostEqual(info["best_difficulty"], 800.0, delta=0.001)
        self.assertEqual(info["best_worker"], "rigA")
        self.assertEqual(info["block_hash"], "aa" * 32)
        again.on_block_event(block_ev())          # Wiederholung desselben Blocks setzt nicht zurueck
        self.assertAlmostEqual(again.round_info()["best_difficulty"], 800.0, delta=0.001)
