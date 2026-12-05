"""Schema-Migrationen (Phase 11). Jede Migration ist eine Liste EINZELNER SQL-Anweisungen
(kein executescript, damit alles in einer Transaktion laeuft). Neue Migrationen werden nur
hinten angehaengt, bestehende nie veraendert."""
from __future__ import annotations

MIGRATIONS: list[tuple[int, str, list[str]]] = [
    (1, "initial schema", [
        """CREATE TABLE settings (
            key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at REAL NOT NULL)""",
        """CREATE TABLE payout_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT, changed_at REAL NOT NULL, address TEXT NOT NULL,
            previous_address TEXT, network TEXT NOT NULL, kind TEXT NOT NULL, script_hex TEXT NOT NULL,
            node_confirmed INTEGER NOT NULL DEFAULT 0, changed_by TEXT)""",
        """CREATE TABLE admin (
            id INTEGER PRIMARY KEY CHECK (id = 1), salt BLOB NOT NULL, hash BLOB NOT NULL, n INTEGER NOT NULL,
            r INTEGER NOT NULL, p INTEGER NOT NULL, created_at REAL NOT NULL, updated_at REAL NOT NULL)""",
        """CREATE TABLE sessions (
            token_hash TEXT PRIMARY KEY, created_at REAL NOT NULL, expires_at REAL NOT NULL, ip TEXT)""",
        """CREATE TABLE miners (
            worker TEXT PRIMARY KEY, first_seen REAL NOT NULL, last_seen REAL NOT NULL, address TEXT, ip TEXT,
            user_agent TEXT, connects INTEGER NOT NULL DEFAULT 0, disconnects INTEGER NOT NULL DEFAULT 0,
            abnormal_disconnects INTEGER NOT NULL DEFAULT 0, last_connect_at REAL, last_disconnect_at REAL,
            last_disconnect_reason TEXT, online_seconds REAL NOT NULL DEFAULT 0, accepted INTEGER NOT NULL DEFAULT 0,
            rejected INTEGER NOT NULL DEFAULT 0, stale INTEGER NOT NULL DEFAULT 0, duplicates INTEGER NOT NULL DEFAULT 0,
            rejected_by_reason TEXT NOT NULL DEFAULT '{}', block_candidates INTEGER NOT NULL DEFAULT 0,
            blocks_accepted INTEGER NOT NULL DEFAULT 0, last_share_at REAL, credited_sum REAL NOT NULL DEFAULT 0,
            best_share_difficulty REAL NOT NULL DEFAULT 0, share_difficulty REAL)""",
        """CREATE TABLE miner_connections (
            id INTEGER PRIMARY KEY AUTOINCREMENT, session TEXT NOT NULL, worker TEXT, ip TEXT, port INTEGER,
            connected_at REAL NOT NULL, authorized_at REAL, disconnected_at REAL, reason TEXT, user_agent TEXT,
            accepted INTEGER, rejected INTEGER, stale INTEGER, duration REAL)""",
        "CREATE INDEX idx_conn_session ON miner_connections(session)",
        "CREATE INDEX idx_conn_worker ON miner_connections(worker, connected_at)",
        """CREATE TABLE shares (
            id INTEGER PRIMARY KEY AUTOINCREMENT, time REAL NOT NULL, worker TEXT, session TEXT, ip TEXT,
            job_id TEXT, height INTEGER, template_id TEXT, difficulty REAL, credited_difficulty REAL,
            nonce INTEGER, extranonce1 TEXT, extranonce2 TEXT, ntime INTEGER, version INTEGER, version_bits INTEGER,
            header_hex TEXT, hash TEXT, share_target TEXT, network_target TEXT, meets_share_target INTEGER,
            meets_network_target INTEGER, status TEXT NOT NULL, reason TEXT NOT NULL)""",
        "CREATE INDEX idx_shares_time ON shares(time)",
        "CREATE INDEX idx_shares_worker ON shares(worker, time)",
        "CREATE INDEX idx_shares_status ON shares(status, time)",
        """CREATE TABLE difficulty_changes (
            id INTEGER PRIMARY KEY AUTOINCREMENT, time REAL NOT NULL, session TEXT, worker TEXT, ip TEXT,
            old REAL, new REAL NOT NULL, reason TEXT NOT NULL, hashrate REAL)""",
        "CREATE INDEX idx_diff_time ON difficulty_changes(time)",
        """CREATE TABLE blocks (
            hash TEXT PRIMARY KEY, height INTEGER NOT NULL, prev_hash TEXT, found_at REAL NOT NULL, worker TEXT,
            session TEXT, template_id TEXT, reward_units INTEGER, payout_script TEXT, payout_address TEXT,
            header_hex TEXT, block_hex TEXT, status TEXT NOT NULL, submit_result TEXT, reject_reason TEXT,
            rpc_code INTEGER, confirmations INTEGER, submit_attempts INTEGER NOT NULL DEFAULT 0,
            history TEXT NOT NULL DEFAULT '[]', updated_at REAL NOT NULL)""",
        "CREATE INDEX idx_blocks_height ON blocks(height)",
        """CREATE TABLE block_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT, time REAL NOT NULL, hash TEXT NOT NULL, type TEXT NOT NULL,
            status TEXT, note TEXT)""",
        "CREATE INDEX idx_block_events_hash ON block_events(hash, time)",
        """CREATE TABLE node_status (
            id INTEGER PRIMARY KEY AUTOINCREMENT, time REAL NOT NULL, state TEXT NOT NULL, chain TEXT, blocks INTEGER,
            headers INTEGER, peers INTEGER, sync_percent REAL, difficulty REAL, data TEXT)""",
        "CREATE INDEX idx_node_status_time ON node_status(time)",
        """CREATE TABLE pool_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT, time REAL NOT NULL, level TEXT NOT NULL, type TEXT NOT NULL,
            message TEXT, data TEXT)""",
        "CREATE INDEX idx_pool_events_time ON pool_events(time)",
        """CREATE TABLE error_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT, time REAL NOT NULL, source TEXT NOT NULL, message TEXT NOT NULL,
            detail TEXT)""",
        "CREATE INDEX idx_error_time ON error_log(time)",
    ]),
    (2, "best share since last block", [
        """CREATE TABLE pool_round (
            id INTEGER PRIMARY KEY CHECK (id = 1), since REAL NOT NULL, best_difficulty REAL NOT NULL DEFAULT 0,
            best_worker TEXT, best_time REAL, block_hash TEXT, prev_best_difficulty REAL, prev_best_worker TEXT)""",
    ]),
]

LATEST_VERSION = MIGRATIONS[-1][0]
