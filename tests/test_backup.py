import json
import os
import sqlite3
import tempfile
import unittest

from app.backup import (BackupError, create_backup, export_config, import_config, list_backups, restore_backup,
                        verify_backup, write_config_backup)
from app.db import Database
from app.migrations import LATEST_VERSION
from app.settings import SettingsStore
from test_address import cashaddr

ADDR_A = cashaddr("p2pkh", bytes(range(20)))
ADDR_B = cashaddr("p2pkh", bytes(range(1, 21)))

def write_file(path, data):
    with open(path, "wb" if isinstance(data, bytes) else "w") as fh:
        fh.write(data)


def read_file(path):
    with open(path, "rb") as fh:
        return fh.read()



class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        self.path = os.path.join(self.dir, "data", "pool.db")
        self.db = Database(self.path).open()
        self.t = [1_700_000_000.0]
        self.store = SettingsStore(self.db)
        self.bdir = os.path.join(self.dir, "backups")

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def tick(self, s=1):
        self.t[0] += s

    def backup(self, **kw):
        self.tick()
        return create_backup(self.db, self.bdir, clock=lambda: self.t[0], **kw)


class BackupTest(Base):
    def test_backup_is_verified_listed_and_restorable(self):
        self.store.update({"stratum_port": 4321, "payout_address": ADDR_A})
        info = self.backup()
        self.assertTrue(os.path.isfile(info.path))
        self.assertEqual(verify_backup(info.path), (True, "ok", LATEST_VERSION))
        self.assertEqual([b.name for b in list_backups(self.bdir)], [info.name])
        self.assertRegex(info.name, r"^xec-pool-\d{8}-\d{6}\.db$")

    def test_same_second_does_not_overwrite(self):
        a = create_backup(self.db, self.bdir, clock=lambda: 1_700_000_000.0)
        b = create_backup(self.db, self.bdir, clock=lambda: 1_700_000_000.0)
        self.assertNotEqual(a.path, b.path)
        self.assertEqual(len(list_backups(self.bdir)), 2)

    def test_only_the_newest_keep_backups_remain(self):
        names = [self.backup(keep=3).name for _ in range(6)]
        self.assertEqual([b.name for b in list_backups(self.bdir)], names[::-1][:3])

    def test_list_ignores_foreign_files_and_missing_dir(self):
        self.assertEqual(list_backups(os.path.join(self.dir, "nowhere")), [])
        os.makedirs(self.bdir)
        for n in ("notes.txt", "xec-pool-garbage.db", "other.db"):
            write_file(os.path.join(self.bdir, n), "x")
        self.assertEqual(list_backups(self.bdir), [])

    def test_keep_must_be_positive(self):
        with self.assertRaises(BackupError):
            create_backup(self.db, self.bdir, keep=0)

    def test_backup_while_database_is_in_use(self):
        for i in range(500):
            self.db.execute("INSERT INTO pool_events(time,level,type) VALUES (?,?,?)", (i, "INFO", "x"))
        info = self.backup()
        with Database(info.path, backup_before_migrate=False) as copy:
            self.assertEqual(copy.table_counts()["pool_events"], 500)


class VerifyTest(Base):
    def test_rejects_missing_garbage_foreign_and_newer_files(self):
        self.assertFalse(verify_backup(os.path.join(self.dir, "none.db"))[0])
        junk = os.path.join(self.dir, "junk.db")
        write_file(junk, b"not a database" * 200)
        self.assertFalse(verify_backup(junk)[0])
        foreign = os.path.join(self.dir, "foreign.db")
        con = sqlite3.connect(foreign); con.execute("CREATE TABLE t(x)"); con.commit(); con.close()
        ok, msg, _ = verify_backup(foreign)
        self.assertFalse(ok)
        self.assertIn("not an eCash Solo Pool database", msg)
        newer = os.path.join(self.dir, "newer.db")
        con = sqlite3.connect(newer)
        con.execute("CREATE TABLE schema_migrations(version INTEGER PRIMARY KEY, name TEXT, applied_at REAL)")
        con.execute("INSERT INTO schema_migrations VALUES (?,?,?)", (LATEST_VERSION + 5, "future", 0)); con.commit(); con.close()
        ok, msg, v = verify_backup(newer)
        self.assertFalse(ok)
        self.assertIn("newer", msg)

    def test_truncated_backup_is_detected(self):
        info = self.backup()
        data = read_file(info.path)
        bad = os.path.join(self.dir, "truncated.db")
        write_file(bad, data[: len(data) // 2])
        self.assertFalse(verify_backup(bad)[0])


class RestoreTest(Base):
    def make_backup_with_marker(self, marker):
        self.store.update({"coinbase_tag": marker})
        return self.backup()

    def test_restore_brings_back_old_state_and_saves_the_current_one_first(self):
        old = self.make_backup_with_marker("/OLD/")
        self.store.update({"coinbase_tag": "/NEW/", "payout_address": ADDR_A})
        self.tick()
        result = restore_backup(self.path, old.path, current_db=self.db, safety_dir=os.path.join(self.dir, "safety"),
                                clock=lambda: self.t[0])
        self.assertIsNone(self.db._conn)                                          # Verbindung wurde geschlossen
        self.assertEqual(result.schema_version, LATEST_VERSION)
        with Database(self.path) as restored:
            self.assertEqual(SettingsStore(restored).get("coinbase_tag"), "/OLD/")
            self.assertIsNone(SettingsStore(restored).get("payout_address"))
        with Database(result.safety_backup, backup_before_migrate=False) as safety:
            self.assertEqual(SettingsStore(safety).get("coinbase_tag"), "/NEW/")  # nichts geht verloren
            self.assertEqual(SettingsStore(safety).get("payout_address"), ADDR_A)

    def test_bad_backup_is_refused_before_touching_anything(self):
        self.store.update({"coinbase_tag": "/KEEP/"})
        bad = os.path.join(self.dir, "bad.db")
        write_file(bad, b"garbage" * 500)
        with self.assertRaises(BackupError) as ctx:
            restore_backup(self.path, bad, current_db=self.db, safety_dir=os.path.join(self.dir, "safety"))
        self.assertIn("refusing", str(ctx.exception))
        self.assertIsNotNone(self.db._conn)                                       # weiterhin offen und unveraendert
        self.assertEqual(self.store.get("coinbase_tag"), "/KEEP/")
        self.assertFalse(os.path.exists(os.path.join(self.dir, "safety")))

    def test_no_stale_wal_files_remain_after_restore(self):
        old = self.make_backup_with_marker("/OLD/")
        self.store.update({"coinbase_tag": "/NEW/"})
        restore_backup(self.path, old.path, current_db=self.db)
        for suffix in ("-wal", "-shm"):
            self.assertFalse(os.path.exists(self.path + suffix))
        with Database(self.path) as d:
            self.assertEqual(SettingsStore(d).get("coinbase_tag"), "/OLD/")

    def test_restore_into_a_fresh_location_without_current_database(self):
        old = self.make_backup_with_marker("/OLD/")
        target = os.path.join(self.dir, "fresh", "pool.db")
        res = restore_backup(target, old.path)
        self.assertIsNone(res.safety_backup)
        with Database(target) as d:
            self.assertEqual(SettingsStore(d).get("coinbase_tag"), "/OLD/")

    def test_restore_of_an_older_schema_is_migrated_on_open(self):
        from app.migrations import MIGRATIONS
        old_path = os.path.join(self.dir, "oldschema.db")
        with Database(old_path, migrations=MIGRATIONS[:1], backup_before_migrate=False) as d:
            d.execute("INSERT INTO settings(key,value,updated_at) VALUES ('stratum_port','1234',0)")
        extra = (LATEST_VERSION + 1, "x", ["CREATE TABLE extra (id INTEGER)"])
        target = os.path.join(self.dir, "t", "pool.db")
        restore_backup(target, old_path)
        with Database(target, migrations=MIGRATIONS + [extra]) as d:
            self.assertEqual(d.schema_version(), LATEST_VERSION + 1)
            self.assertEqual(SettingsStore(d).get("stratum_port"), 1234)


class ConfigBackupTest(Base):
    def test_export_contains_settings_but_no_secrets(self):
        self.store.update({"payout_address": ADDR_A, "stratum_port": 4000})
        data = export_config(self.store, clock=lambda: 5.0)
        self.assertEqual((data["format"], data["version"], data["exported_at"]), ("ecash-solo-pool-config", 1, 5.0))
        self.assertEqual((data["settings"]["payout_address"], data["settings"]["stratum_port"]), (ADDR_A, 4000))
        text = json.dumps(data).lower()
        for word in ("password", "rpc", "secret", "token", "private"):
            self.assertNotIn(word, text)

    def test_roundtrip_to_a_fresh_installation(self):
        self.store.update({"payout_address": ADDR_A, "stratum_port": 4000, "diff_mode": "fixed", "start_difficulty": 64})
        path = write_config_backup(self.store, os.path.join(self.dir, "cfg"), clock=lambda: self.t[0])
        with open(path) as fh:
            data = json.load(fh)
        db2 = Database(os.path.join(self.dir, "other.db")).open()
        store2 = SettingsStore(db2)
        result = import_config(store2, data)
        self.assertTrue(result.payout_changed)
        self.assertEqual(store2.get_all(), self.store.get_all())
        db2.close()

    def test_import_needs_confirmation_to_replace_an_existing_payout_address(self):
        self.store.update({"payout_address": ADDR_A})
        data = export_config(self.store)
        data["settings"]["payout_address"] = ADDR_B
        with self.assertRaises(BackupError) as ctx:
            import_config(self.store, data)
        self.assertIn("confirm", str(ctx.exception))
        self.assertEqual(self.store.get("payout_address"), ADDR_A)
        import_config(self.store, data, confirm_payout=True)
        self.assertEqual(self.store.get("payout_address"), ADDR_B)

    def test_bad_configs_are_rejected_completely(self):
        good = export_config(self.store)
        cases = [None, [], {"format": "other"}, {**good, "version": 99}, {**good, "settings": "x"},
                 {**good, "settings": {"stratum_port": 0}}, {**good, "settings": {"unknown_key": 1}},
                 {**good, "settings": {"payout_address": "bitcoincash:qpm2qsznhks23z7629mms6s4cwef74vcwvy22gdx6a"}}]
        for data in cases:
            with self.assertRaises(BackupError, msg=repr(data)[:60]):
                import_config(self.store, data)
        self.assertEqual(self.store.get_all(), SettingsStore(self.db).get_all())
        self.assertEqual(self.store.get("stratum_port"), 9877)

    def test_partial_config_changes_only_the_given_keys(self):
        self.store.update({"stratum_port": 5555})
        import_config(self.store, {"format": "ecash-solo-pool-config", "version": 1, "settings": {"miner_timeout": 120}})
        self.assertEqual((self.store.get("stratum_port"), self.store.get("miner_timeout")), (5555, 120.0))


if __name__ == "__main__":
    unittest.main()
