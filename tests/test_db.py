import os
import sqlite3
import tempfile
import threading
import unittest

from app.db import Database, DatabaseError
from app.migrations import LATEST_VERSION, MIGRATIONS

M1 = MIGRATIONS[0]
M2_GOOD = (2, "add note table", ["CREATE TABLE notes (id INTEGER PRIMARY KEY, text TEXT)"])
M2_BAD = (2, "broken", ["CREATE TABLE half_done (id INTEGER)", "THIS IS NOT SQL"])


class Tmp(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "sub", "pool.db")

    def tearDown(self):
        self.tmp.cleanup()


class OpenAndSchemaTest(Tmp):
    def test_in_memory_has_full_schema(self):
        with Database(":memory:") as db:
            self.assertEqual(db.schema_version(), LATEST_VERSION)
            tables = set(db.table_counts())
            for t in ("settings", "payout_history", "admin", "sessions", "miners", "miner_connections", "shares",
                      "difficulty_changes", "blocks", "block_events", "node_status", "pool_events", "error_log"):
                self.assertIn(t, tables)

    def test_creates_directory_uses_wal_and_foreign_keys(self):
        with Database(self.path) as db:
            self.assertTrue(os.path.exists(self.path))
            self.assertEqual(db.query_one("PRAGMA journal_mode")["journal_mode"], "wal")
            self.assertEqual(db.query_one("PRAGMA foreign_keys")["foreign_keys"], 1)

    def test_reopen_is_idempotent_and_keeps_data(self):
        with Database(self.path) as db:
            db.execute("INSERT INTO settings(key,value,updated_at) VALUES ('a','1',0)")
        with Database(self.path) as db:
            self.assertEqual(db.schema_version(), LATEST_VERSION)
            self.assertEqual(db.query_one("SELECT value FROM settings WHERE key='a'")["value"], "1")
            self.assertEqual(db.query_one("SELECT COUNT(*) AS c FROM schema_migrations")["c"], len(MIGRATIONS))

    def test_not_open_and_bad_sql_raise_database_error(self):
        db = Database(":memory:")
        with self.assertRaises(DatabaseError):
            db.query("SELECT 1")
        db.open()
        with self.assertRaises(DatabaseError):
            db.execute("SELECT * FROM does_not_exist")
        with self.assertRaises(DatabaseError):
            db.execute("INSERT INTO settings(key) VALUES ('x')")      # NOT NULL verletzt

    def test_garbage_file_is_reported_not_crashing(self):
        os.makedirs(os.path.dirname(self.path))
        with open(self.path, "wb") as fh:
            fh.write(b"this is not a sqlite database at all" * 100)
        with self.assertRaises(DatabaseError):
            Database(self.path).open()

    def test_integrity_check_and_counts(self):
        with Database(self.path) as db:
            ok, msgs = db.integrity_check()
            self.assertTrue(ok, msgs)
            db.execute("INSERT INTO pool_events(time,level,type) VALUES (1,'INFO','x')")
            self.assertEqual(db.table_counts()["pool_events"], 1)


class MigrationTest(Tmp):
    def test_failed_migration_rolls_back_completely(self):
        with Database(self.path, migrations=[M1]) as db:
            db.execute("INSERT INTO settings(key,value,updated_at) VALUES ('keep','me',0)")
        with self.assertRaises(DatabaseError) as ctx:
            Database(self.path, migrations=[M1, M2_BAD]).open()
        self.assertIn("rolled back", str(ctx.exception))
        with Database(self.path, migrations=[M1]) as db:
            self.assertEqual(db.schema_version(), 1)
            self.assertNotIn("half_done", db.table_counts())               # nichts halb angewendet
            self.assertEqual(db.query_one("SELECT value FROM settings WHERE key='keep'")["value"], "me")

    def test_upgrade_creates_a_pre_migration_backup_with_the_old_schema(self):
        with Database(self.path, migrations=[M1]) as db:
            db.execute("INSERT INTO settings(key,value,updated_at) VALUES ('k','v',0)")
        with Database(self.path, migrations=[M1, M2_GOOD]) as db:
            self.assertEqual(db.schema_version(), 2)
            self.assertIn("notes", db.table_counts())
        backup = self.path + ".pre-migration-v1"
        self.assertTrue(os.path.exists(backup))
        with Database(backup, migrations=[M1], backup_before_migrate=False) as old:
            self.assertEqual(old.schema_version(), 1)
            self.assertNotIn("notes", old.table_counts())
            self.assertEqual(old.query_one("SELECT value FROM settings WHERE key='k'")["value"], "v")

    def test_fresh_install_makes_no_backup(self):
        Database(self.path, migrations=[M1, M2_GOOD]).open().close()
        self.assertFalse(any("pre-migration" in f for f in os.listdir(os.path.dirname(self.path))))

    def test_newer_database_is_refused_and_untouched(self):
        with Database(self.path, migrations=[M1, M2_GOOD]) as db:
            db.execute("INSERT INTO notes(text) VALUES ('precious')")
        with open(self.path, "rb") as fh:
            before = fh.read()
        with self.assertRaises(DatabaseError) as ctx:
            Database(self.path, migrations=[M1]).open()
        self.assertIn("newer", str(ctx.exception))
        con = sqlite3.connect(self.path)
        self.assertEqual(con.execute("SELECT text FROM notes").fetchone()[0], "precious")
        self.assertEqual(con.execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0], 2)
        con.close()

    def test_migrations_are_append_only_sequence(self):
        versions = [m[0] for m in MIGRATIONS]
        self.assertEqual(versions, list(range(1, len(versions) + 1)))
        for _, _, stmts in MIGRATIONS:
            self.assertTrue(all(isinstance(s, str) and s.strip() for s in stmts))


class TransactionAndConcurrencyTest(Tmp):
    def test_transaction_commits_and_rolls_back(self):
        with Database(self.path) as db:
            with db.transaction() as c:
                c.execute("INSERT INTO settings(key,value,updated_at) VALUES ('a','1',0)")
            with self.assertRaises(RuntimeError):
                with db.transaction() as c:
                    c.execute("INSERT INTO settings(key,value,updated_at) VALUES ('b','2',0)")
                    raise RuntimeError("boom")
            keys = {r["key"] for r in db.query("SELECT key FROM settings")}
            self.assertEqual(keys, {"a"})
            db.execute("INSERT INTO settings(key,value,updated_at) VALUES ('c','3',0)")   # DB bleibt nutzbar

    def test_execute_returns_rowid_and_executemany(self):
        with Database(":memory:") as db:
            rid = db.execute("INSERT INTO pool_events(time,level,type) VALUES (1,'INFO','a')")
            self.assertEqual(rid, 1)
            db.executemany("INSERT INTO pool_events(time,level,type) VALUES (?,?,?)", [(2, "INFO", "b"), (3, "WARN", "c")])
            self.assertEqual(db.table_counts()["pool_events"], 3)

    def test_parallel_writers_do_not_lose_rows(self):
        with Database(self.path) as db:
            errors = []

            def worker(n):
                try:
                    for i in range(200):
                        db.execute("INSERT INTO pool_events(time,level,type,message) VALUES (?,?,?,?)", (i, "INFO", "t", str(n)))
                except Exception as exc:  # noqa: BLE001
                    errors.append(exc)
            threads = [threading.Thread(target=worker, args=(n,)) for n in range(8)]
            [t.start() for t in threads]
            [t.join() for t in threads]
            self.assertEqual(errors, [])
            self.assertEqual(db.table_counts()["pool_events"], 1600)

    def test_online_backup_is_consistent_while_writing(self):
        with Database(self.path) as db:
            stop = threading.Event()

            def writer():
                i = 0
                while not stop.is_set():
                    db.execute("INSERT INTO pool_events(time,level,type) VALUES (?,?,?)", (i, "INFO", "w"))
                    i += 1
            t = threading.Thread(target=writer)
            t.start()
            try:
                for n in range(3):
                    db.backup_to(os.path.join(self.tmp.name, f"b{n}.db"))
            finally:
                stop.set()
                t.join()
            for n in range(3):
                with Database(os.path.join(self.tmp.name, f"b{n}.db"), backup_before_migrate=False) as b:
                    ok, msgs = b.integrity_check()
                    self.assertTrue(ok, msgs)
                    self.assertGreater(b.table_counts()["pool_events"], 0)
            self.assertFalse(any(f.endswith(".tmp") for f in os.listdir(self.tmp.name)))

    def test_vacuum_runs(self):
        with Database(self.path) as db:
            db.vacuum()


if __name__ == "__main__":
    unittest.main()
