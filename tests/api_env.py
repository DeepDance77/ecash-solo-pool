"""Gemeinsamer Teststand fuer die API: echte SQLite-Datenbank, echter Dienst, Pool als Attrappe."""
import json
import os
import tempfile

from app.db import Database
from app.events import EventSink
from app.routes import handle_request
from app.service import ApiService
from app.settings import SettingsStore


class FakePool:
    def __init__(self):
        self.applied = []
        self.fail_status = False
        self.miner_rows = [
            {"worker": "rig1", "status": "online", "online": True, "hashrate_current": 1e12, "share_difficulty": 256.0,
             "accepted": 10, "rejected": 1},
            {"worker": "rig2", "status": "offline", "online": False, "hashrate_current": None, "share_difficulty": 64.0,
             "accepted": 3, "rejected": 0}]

    async def status(self):
        if self.fail_status:
            raise RuntimeError("boom secret detail")
        return {"running": True,
                "template": {"height": 1000, "bits": "1d00ffff", "target": "00000000ffff" + "0" * 52,
                             "coinbase_value": 17_000_000, "miner_value": 12_000_000,
                             "minerfund_value": 2_000_000, "staking_value": 3_000_000},
                "validator": {"checked": 40, "accepted": 35}, "submitter": {"candidates": 1}}

    async def miners(self):
        return list(self.miner_rows)

    async def miner_totals(self):
        return {"miners_online": 1, "miners_offline": 1, "accepted": 13, "rejected": 1, "hashrate": {"5m": {"hashrate": 1e12}}}

    async def attempts(self, limit):
        return [{"time": 1.0, "ip": "10.0.0.5", "outcome": "authorized"}][:limit]

    async def apply_settings(self, changed, settings):
        self.applied.append((dict(changed), settings["diff_mode"]))
        return {"applied": sorted(changed), "restart_required": [k for k in changed if k == "stratum_port"]}


class Env:
    def __init__(self, node_rpc=None, env=None):
        self.tmp = tempfile.TemporaryDirectory()
        d = self.tmp.name
        self.db = Database(os.path.join(d, "data", "pool.db")).open()
        self.clock = [1_700_000_000.0]
        self.settings = SettingsStore(self.db, clock=lambda: self.clock[0])
        self.sink = EventSink(self.db, self.settings.get_all, clock=lambda: self.clock[0])
        self.pool = FakePool()
        self.node = {"state": "synced", "chain": "main", "blocks": 1000, "headers": 1000, "peers": 8, "mining_ready": True,
                     "difficulty_tip": 7.5, "network_hashps": 1.5e12, "next_bits": None, "next_target": None}

        async def node_status():
            return dict(self.node)
        self.service = ApiService(db=self.db, settings=self.settings, pool=self.pool, node_status=node_status,
                                  sink=self.sink, node_rpc=node_rpc, backup_dir=os.path.join(d, "backups"),
                                  clock=lambda: self.clock[0], env=env if env is not None else {})

    def close(self):
        if self.db._conn is not None:
            self.db.close()
        self.tmp.cleanup()

    async def call(self, method, path, body=None, *, query=None, raw=None, host=None, ip="192.168.1.20", headers=None, **_ignored):
        h = dict(headers or {})
        if raw is None and body is not None:
            raw = json.dumps(body).encode()
        return await handle_request(self.service, method, path, query=query, raw_body=raw, headers=h, ip=ip, host=host)

    async def setup_and_login(self):
        """Frueher: Einrichtung und Anmeldung. Seit 0.2.0 gibt es kein Passwort mehr; der Name bleibt fuer die vielen Aufrufer."""
        return self
