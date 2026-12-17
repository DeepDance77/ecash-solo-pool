import json
import os
import tempfile
import unittest

from app.db import Database
from app.settings import (DEFAULTS, RESTART_KEYS, VALIDATORS, SettingsError, SettingsStore, stratum_config,
                          vardiff_config)
from xecpool.vardiff import VarDiffConfig
from test_address import b58encode, cashaddr

HASH_A, HASH_B = bytes(range(20)), bytes(range(1, 21))
ADDR_A, ADDR_B = cashaddr("p2pkh", HASH_A), cashaddr("p2pkh", HASH_B)
BITCOIN_ADDR = "bitcoincash:qpm2qsznhks23z7629mms6s4cwef74vcwvy22gdx6a"   # CashAddr einer anderen Muenze (falsches Praefix)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "pool.db")
        self.db = Database(self.path).open()
        self.clock = [1000.0]
        self.store = SettingsStore(self.db, clock=lambda: self.clock[0])

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def errors(self, patch, **kw):
        with self.assertRaises(SettingsError) as ctx:
            self.store.update(patch, **kw)
        return ctx.exception.errors


class DefaultsAndPersistenceTest(Base):
    def test_defaults_match_the_spec_example_and_are_valid(self):
        s = self.store.get_all()
        self.assertEqual((s["stratum_port"], s["diff_mode"], s["min_difficulty"], s["target_share_time"],
                          s["retarget_interval"]), (9877, "auto", 1.0, 15.0, 60.0))
        self.assertIsNone(s["payout_address"])
        for key, value in DEFAULTS.items():
            if key != "payout_address":
                self.assertEqual(VALIDATORS[key](value), value, key)
        vardiff_config(s).validate()

    def test_values_survive_a_restart(self):
        self.store.update({"stratum_port": 9999, "diff_mode": "fixed", "start_difficulty": 512,
                           "coinbase_tag": "/me/", "unlimited_max_difficulty": True})
        self.db.close()
        db2 = Database(self.path).open()
        s = SettingsStore(db2).get_all()
        db2.close()
        self.assertEqual((s["stratum_port"], s["diff_mode"], s["start_difficulty"], s["coinbase_tag"],
                          s["unlimited_max_difficulty"]), (9999, "fixed", 512.0, "/me/", True))

    def test_corrupt_stored_value_falls_back_to_default_instead_of_crashing(self):
        self.db.execute("INSERT INTO settings(key,value,updated_at) VALUES ('stratum_port','\"abc\"',0)")
        self.db.execute("INSERT INTO settings(key,value,updated_at) VALUES ('miner_timeout','not json',0)")
        self.db.execute("INSERT INTO settings(key,value,updated_at) VALUES ('legacy_removed','1',0)")
        s = self.store.get_all()
        self.assertEqual((s["stratum_port"], s["miner_timeout"]), (9877, 900.0))
        self.assertNotIn("legacy_removed", s)

    def test_no_change_returns_empty_result_and_writes_nothing(self):
        r = self.store.update({"stratum_port": 9877})
        self.assertEqual((r.changed, r.restart_required, r.payout_changed), ({}, [], False))
        self.assertEqual(self.db.table_counts()["settings"], 0)

    def test_no_secrets_among_the_settings(self):
        for key in DEFAULTS:
            self.assertNotIn("password", key)
            self.assertNotIn("rpc", key)
            self.assertNotIn("private", key)


class ValidationTest(Base):
    def test_every_bad_value_is_rejected_with_a_field_error(self):
        bad = {"stratum_port": [0, 70000, "9877", 9877.5, True, None], "network": ["signet", 5, ""],
               "start_difficulty": [0, -1, "x", float("nan"), 1e300, True], "diff_mode": ["turbo", None],
               "target_share_time": [0, 301, "15"], "retarget_interval": [1, 5000], "max_step": [1.0, 5000],
               "variance": [-0.1, 0.95], "min_shares": [0, 1.5, 101], "ema_alpha": [0, 2],
               "miner_timeout": [1, 100000], "max_miner_connections": [0, 20000, 1.5],
               "coinbase_tag": ["\x00bad", "x" * 41, "ä", 5], "node_dbcache_mb": [1, 99999],
               "log_level": ["TRACE", "info"], "share_retention_days": [0, 400],
               "store_accepted_shares": [1, "yes"], "unlimited_max_difficulty": ["true", 0],
               "pool_hostname": ["bad host", "a" * 300, "x;y", 5], "payout_address": ["", 5, "   "]}
        for key, values in bad.items():
            for v in values:
                with self.assertRaises(SettingsError, msg=f"{key}={v!r}") as ctx:
                    self.store.update({key: v})
                self.assertTrue(ctx.exception.errors, f"{key}={v!r}")
        self.assertEqual(self.store.get_all(), DEFAULTS)

    def test_unknown_keys_and_non_dicts(self):
        self.assertEqual(self.errors({"rpc_password": "x"}), {"rpc_password": "unknown setting"})
        for bad in (None, [], "x", 5):
            with self.assertRaises(SettingsError):
                self.store.update(bad)

    def test_one_bad_field_rejects_the_whole_change_atomically(self):
        errs = self.errors({"stratum_port": 9999, "target_share_time": 0, "miner_timeout": 5})
        self.assertEqual(set(errs), {"target_share_time", "miner_timeout"})
        self.assertEqual(self.store.get("stratum_port"), 9877)                      # nichts halb angewendet

    def test_valid_edge_values(self):
        self.store.update({"stratum_port": 1, "max_step": 1.1, "variance": 0.0, "min_shares": 100, "ema_alpha": 1,
                           "node_prune_mb": 0, "log_level": "DEBUG", "pool_hostname": "pool.example.org"})
        self.store.update({"stratum_port": 65535, "pool_hostname": "192.168.178.50"})
        self.assertEqual(self.store.get("pool_hostname"), "192.168.178.50")

    def test_cross_field_error_is_attributed_to_the_field_that_was_wrong(self):
        self.assertEqual(set(self.errors({"start_difficulty": 0.5, "min_difficulty": 1})), {"start_difficulty"})
        self.assertEqual(set(self.errors({"start_difficulty": 2_000_000})), {"start_difficulty"})
        self.assertEqual(set(self.errors({"min_difficulty": 10, "max_difficulty": 5, "start_difficulty": 10})), {"max_difficulty"})

    def test_cross_field_difficulty_rules(self):
        self.assertIn("max_difficulty", self.errors({"min_difficulty": 100, "max_difficulty": 10, "start_difficulty": 100}))
        self.assertIn("start_difficulty", self.errors({"start_difficulty": 0.5, "min_difficulty": 1}))
        self.assertIn("start_difficulty", self.errors({"start_difficulty": 2_000_000}))
        self.store.update({"min_difficulty": 1, "max_difficulty": 1, "start_difficulty": 1})

    def test_unlimited_maximum_removes_the_operator_limit_but_keeps_the_technical_one(self):
        self.store.update({"unlimited_max_difficulty": True, "start_difficulty": 5_000_000})
        cfg = vardiff_config(self.store.get_all())
        self.assertIsNone(cfg.max_difficulty)
        self.assertGreater(cfg.effective_max, 1e15)
        self.store.update({"unlimited_max_difficulty": False, "start_difficulty": 100})
        self.assertEqual(vardiff_config(self.store.get_all()).max_difficulty, 1_000_000.0)
        self.assertIn("start_difficulty", self.errors({"start_difficulty": 2e6}))     # Grenze wieder aktiv

    def test_int_floats_are_normalised(self):
        self.store.update({"start_difficulty": 512, "stratum_port": 9000})
        s = self.store.get_all()
        self.assertIsInstance(s["start_difficulty"], float)
        self.assertIsInstance(s["stratum_port"], int)


class MappingTest(Base):
    def test_vardiff_and_stratum_config_mapping(self):
        self.store.update({"diff_mode": "fixed", "start_difficulty": 64, "min_difficulty": 8, "max_difficulty": 4096,
                           "target_share_time": 10, "retarget_interval": 30, "max_step": 2, "miner_timeout": 600,
                           "max_miner_connections": 50, "stratum_port": 3333})
        s = self.store.get_all()
        v = vardiff_config(s)
        self.assertEqual((v.mode, v.start_difficulty, v.min_difficulty, v.max_difficulty, v.target_share_time,
                          v.retarget_interval, v.max_step), ("fixed", 64.0, 8.0, 4096.0, 10.0, 30.0, 2.0))
        self.assertEqual(VarDiffConfig.from_dict(v.to_dict()), v)
        c = stratum_config(s, host="127.0.0.1")
        self.assertEqual((c.host, c.port, c.max_connections, c.miner_timeout, c.initial_difficulty), ("127.0.0.1", 3333, 50, 600.0, 64.0))
        c.validate()

    def test_restart_required_keys(self):
        r = self.store.update({"stratum_port": 4444, "node_dbcache_mb": 500, "start_difficulty": 128, "miner_timeout": 700})
        self.assertEqual(r.restart_required, ["node_dbcache_mb", "stratum_port"])
        self.assertTrue(RESTART_KEYS >= {"network", "stratum_port"})


class PayoutAddressTest(Base):
    def test_first_address_needs_no_confirmation_and_is_recorded(self):
        r = self.store.update({"payout_address": ADDR_A}, changed_by="admin")
        self.assertTrue(r.payout_changed)
        self.assertEqual((r.payout.kind, r.payout.script), ("p2pkh", b"\x76\xa9\x14" + HASH_A + b"\x88\xac"))
        h = self.store.payout_history()
        self.assertEqual((len(h), h[0]["address"], h[0]["previous_address"], h[0]["changed_by"]), (1, ADDR_A, None, "admin"))
        self.assertEqual(h[0]["script_hex"], r.payout.script_hex)
        self.assertEqual(self.store.payout_target().address, ADDR_A)

    def test_changing_needs_explicit_confirmation(self):
        self.store.update({"payout_address": ADDR_A})
        self.assertIn("confirm", self.errors({"payout_address": ADDR_B})["payout_address"])
        self.assertEqual(self.store.get("payout_address"), ADDR_A)
        r = self.store.update({"payout_address": ADDR_B}, confirm_payout=True)
        self.assertTrue(r.payout_changed)
        h = self.store.payout_history()
        self.assertEqual([(x["address"], x["previous_address"]) for x in h], [(ADDR_B, ADDR_A), (ADDR_A, None)])

    def test_same_address_is_not_a_change(self):
        self.store.update({"payout_address": ADDR_A})
        r = self.store.update({"payout_address": ADDR_A})
        self.assertFalse(r.payout_changed)
        self.assertEqual(len(self.store.payout_history()), 1)

    def test_wrong_network_bitcoin_and_garbage_are_rejected(self):
        for addr in (BITCOIN_ADDR, b58encode(111, HASH_A), "q" + "1" * 30, "hello"):
            self.assertIn("payout_address", self.errors({"payout_address": addr}))
        self.assertIsNone(self.store.get("payout_address"))
        self.assertEqual(self.store.payout_history(), [])

    def test_address_must_match_the_network_in_the_same_patch(self):
        self.store.update({"payout_address": ADDR_A})
        self.assertIn("payout_address", self.errors({"network": "test"}))             # Mainnet-Adresse auf Testnet
        self.assertEqual(self.store.get("network"), "main")
        self.store.update({"network": "test", "payout_address": b58encode(111, HASH_A)}, confirm_payout=True)
        self.assertEqual(self.store.payout_target().kind, "p2pkh")

    def test_node_verifier_can_veto_and_is_recorded(self):
        self.assertIn("node does not confirm", self.errors({"payout_address": ADDR_A}, node_verifier=lambda t: (False, "script differs"))["payout_address"])
        self.assertIsNone(self.store.get("payout_address"))
        self.store.update({"payout_address": ADDR_A}, node_verifier=lambda t: (True, "ok"))
        self.assertEqual(self.store.payout_history()[0]["node_confirmed"], 1)

    def test_without_verifier_history_marks_not_node_confirmed(self):
        self.store.update({"payout_address": ADDR_A})
        self.assertEqual(self.store.payout_history()[0]["node_confirmed"], 0)

    def test_failed_change_leaves_old_address_and_history_untouched(self):
        self.store.update({"payout_address": ADDR_A})
        self.errors({"payout_address": BITCOIN_ADDR}, confirm_payout=True)
        self.assertEqual(self.store.get("payout_address"), ADDR_A)
        self.assertEqual(len(self.store.payout_history()), 1)

    def test_clearing_the_address_is_possible_but_not_confirmed_as_new(self):
        self.store.update({"payout_address": ADDR_A})
        r = self.store.update({"payout_address": None})
        self.assertFalse(r.payout_changed)
        self.assertIsNone(self.store.payout_target())

    def test_p2sh_and_legacy_payouts(self):
        r = self.store.update({"payout_address": cashaddr("p2sh", HASH_A)})
        self.assertEqual(r.payout.kind, "p2sh")
        r = self.store.update({"payout_address": b58encode(0, HASH_A)}, confirm_payout=True)
        self.assertEqual(r.payout.kind, "p2pkh")


if __name__ == "__main__":
    unittest.main()


class SchemaTest(unittest.TestCase):
    """Das fuer die Oberflaeche veroeffentlichte Schema muss exakt zu den echten Pruefern passen."""

    def test_every_setting_has_a_schema_with_default_and_restart_flag(self):
        from app.settings import SCHEMA
        self.assertEqual(set(SCHEMA), set(DEFAULTS))
        for key, sc in SCHEMA.items():
            self.assertIn(sc["type"], ("integer", "number", "boolean", "choice", "text", "address"), key)
            self.assertEqual(sc["default"], DEFAULTS[key], key)
            self.assertEqual(sc["restart"], key in RESTART_KEYS, key)
        json.dumps(SCHEMA)

    def test_numeric_bounds_match_the_validators_exactly(self):
        from app.settings import SCHEMA
        for key, sc in SCHEMA.items():
            if sc["type"] not in ("integer", "number"):
                continue
            check = VALIDATORS[key]
            lo, hi = sc["min"], sc["max"]
            check(int(lo) if sc["type"] == "integer" else lo)
            check(int(hi) if sc["type"] == "integer" else hi)
            for bad in (lo - 1, hi + 1) if sc["type"] == "integer" else (lo * 0.5 if lo > 0 else lo - 1, hi * 2 + 1):
                with self.assertRaises(ValueError, msg=f"{key}={bad}"):
                    check(bad)

    def test_choices_match_the_validators(self):
        from app.settings import SCHEMA
        for key, sc in SCHEMA.items():
            if sc["type"] == "choice":
                for opt in sc["options"]:
                    VALIDATORS[key](opt)
                with self.assertRaises(ValueError):
                    VALIDATORS[key]("not-an-option")

    def test_api_returns_the_schema(self):
        import asyncio
        from api_env import Env

        async def run():
            env = Env()
            try:
                await env.setup_and_login()
                st, data, _ = await env.call("GET", "/api/settings")
                self.assertEqual(st, 200)
                self.assertEqual(data["schema"]["stratum_port"]["max"], 65535)
                self.assertEqual(data["schema"]["diff_mode"]["options"], ["auto", "fixed"])
                self.assertTrue(data["schema"]["network"]["restart"])
            finally:
                env.close()
        asyncio.run(run())


class NodeTuningStartupTest(unittest.TestCase):
    def test_non_default_values_are_written_at_start(self):
        from app.settings import DEFAULTS, NODE_TUNING_ENV, write_node_tuning
        with tempfile.TemporaryDirectory() as d:
            cfg = {**DEFAULTS, "node_prune_mb": 5000, "node_dbcache_mb": 2000}                              # so wie bei Nutzern von 0.1.2
            keys = {k: 1 for k in NODE_TUNING_ENV if cfg.get(k) != DEFAULTS[k]}
            self.assertEqual(sorted(write_node_tuning(d, keys, cfg)), ["node_dbcache_mb", "node_prune_mb"])
            self.assertEqual(open(os.path.join(d, "node-tuning.env")).read(), "DBCACHE_MB=2000\nPRUNE_MB=5000\n")


class NodeTuningFileTest(unittest.TestCase):
    def test_changed_node_settings_reach_the_node_file(self):
        import tempfile
        from app.settings import NODE_TUNING_FILE, write_node_tuning
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(write_node_tuning(d, {"payout_address": "x"}, {}), [])                       # nichts Node-Bezogenes: keine Datei
            self.assertFalse(os.path.exists(os.path.join(d, NODE_TUNING_FILE)))
            self.assertEqual(write_node_tuning(d, {"node_prune_mb": 50000}, {"node_prune_mb": 50000, "node_dbcache_mb": 300}), ["node_prune_mb"])
            text = open(os.path.join(d, NODE_TUNING_FILE)).read()
            self.assertEqual(text, "PRUNE_MB=50000\n")                                                     # dbcache wurde nicht angefasst
            write_node_tuning(d, {"node_dbcache_mb": 3000}, {"node_dbcache_mb": 3000, "node_prune_mb": 50000})
            self.assertEqual(open(os.path.join(d, NODE_TUNING_FILE)).read(), "DBCACHE_MB=3000\nPRUNE_MB=50000\n")
            self.assertEqual(oct(os.stat(os.path.join(d, NODE_TUNING_FILE)).st_mode & 0o777), "0o600")
