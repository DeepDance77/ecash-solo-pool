import json
import os
import unittest

from api_env import Env
from app.migrations import LATEST_VERSION
from app.service import ApiError
from xecpool.address import verify_with_node
from test_address import b58encode, cashaddr

ADDR_A, ADDR_B = cashaddr("p2pkh", bytes(range(20))), cashaddr("p2pkh", bytes(range(1, 21)))


class Case(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.env = Env()

    async def asyncTearDown(self):
        self.env.close()

    async def logged_in(self):
        return await self.env.setup_and_login()


class NoPasswordTest(Case):
    """Seit 0.2.0 gibt es kein Passwort. Geschuetzt wird per Host- und Origin-Pruefung."""

    async def test_api_is_open_without_login_and_old_auth_routes_are_gone(self):
        from app.routes import ROUTES
        st, data, _ = await self.env.call("GET", "/api/overview")
        self.assertEqual(st, 200)
        self.assertFalse([r for r in ROUTES if "/auth/" in r.pattern])
        for path in ("/api/auth/state", "/api/auth/login", "/api/auth/setup"):
            st, _, _ = await self.env.call("GET", path)
            self.assertIn(st, (404, 405), path)

    async def test_authorization_header_is_ignored(self):
        st, _, _ = await self.env.call("GET", "/api/overview", headers={"Authorization": "Bearer whatever"})
        self.assertEqual(st, 200)

    async def test_foreign_host_names_are_rejected_against_dns_rebinding(self):
        for host in ("evil.example.com", "evil.example.com:8781", "a.b.c.example.org"):
            st, data, _ = await self.env.call("GET", "/api/overview", host=host)
            self.assertEqual((st, data["error"]), (403, "host_not_allowed"), host)

    async def test_local_host_names_are_accepted(self):
        for host in ("192.168.1.5:8781", "10.0.0.2", "localhost:8781", "[::1]:8781", "umbrel", "umbrel.local:8781",
                     "5tratumos.local", "pi.lan", None):
            st, _, _ = await self.env.call("GET", "/api/overview", host=host)
            self.assertEqual(st, 200, host)

    async def test_allowed_hosts_env_adds_names(self):
        os.environ["ALLOWED_HOSTS"] = "pool.example.com, other.example.net"
        try:
            self.assertEqual((await self.env.call("GET", "/api/overview", host="pool.example.com:443"))[0], 200)
            self.assertEqual((await self.env.call("GET", "/api/overview", host="evil.example.com"))[0], 403)
        finally:
            del os.environ["ALLOWED_HOSTS"]

    async def test_cross_site_changes_are_rejected(self):
        body = {"settings": {"coinbase_tag": "/x/"}}
        host = "192.168.1.5:8781"
        for hdr in ({"Origin": "http://evil.example.com"}, {"Origin": "http://192.168.1.99:8781"}, {"Origin": "null"},
                    {"Sec-Fetch-Site": "cross-site"}):
            st, data, _ = await self.env.call("PUT", "/api/settings", body, host=host, headers=hdr)
            self.assertEqual((st, data["error"]), (403, "cross_site"), hdr)
        self.assertNotEqual(self.env.settings.get("coinbase_tag"), "/x/")

    async def test_same_origin_and_non_browser_changes_work(self):
        host = "192.168.1.5:8781"
        for hdr in ({"Origin": "http://192.168.1.5:8781", "Sec-Fetch-Site": "same-origin"}, {}):
            st, _, _ = await self.env.call("PUT", "/api/settings", {"settings": {"coinbase_tag": "/ok/"}}, host=host, headers=hdr)
            self.assertEqual(st, 200)

    async def test_payout_change_still_needs_confirmation(self):
        self.assertEqual((await self.env.call("PUT", "/api/payout", {"address": ADDR_A}))[0], 200)
        st, d, _ = await self.env.call("PUT", "/api/payout", {"address": ADDR_B})        # Aendern: nur mit Bestaetigung
        self.assertEqual(st, 409)
        self.assertEqual((await self.env.call("PUT", "/api/payout", {"address": ADDR_B, "confirm": True}))[0], 200)


class StatusTest(Case):
    async def test_overview_node_pool(self):
        await self.logged_in()
        st, data, _ = await self.env.call("GET", "/api/overview")
        self.assertEqual(st, 200)
        self.assertEqual(data["node"]["state"], "synced")
        self.assertEqual(data["node"]["next_bits"], "1d00ffff")
        self.assertEqual((data["node"]["next_reward_units"], data["node"]["next_reward_xec"]), (17_000_000, "170000"))
        self.assertEqual(data["pool"]["stratum_port"], 9877)
        self.assertEqual(data["payout"]["configured"], False)
        st, node, _ = await self.env.call("GET", "/api/node")
        self.assertEqual(node["next_target"], "00000000ffff" + "0" * 52)
        st, pool, _ = await self.env.call("GET", "/api/pool")
        self.assertEqual(pool["totals"]["miners_online"], 1)

    async def test_miners(self):
        await self.logged_in()
        st, data, _ = await self.env.call("GET", "/api/miners")
        self.assertEqual([m["worker"] for m in data["miners"]], ["rig1", "rig2"])
        st, m, _ = await self.env.call("GET", "/api/miners/rig2")
        self.assertEqual((st, m["status"]), (200, "offline"))
        self.assertEqual((await self.env.call("GET", "/api/miners/ghost"))[0], 404)
        self.assertEqual((await self.env.call("GET", "/api/miners/bad%20name"))[0], 400)
        st, a, _ = await self.env.call("GET", "/api/attempts", query={"limit": "1"})
        self.assertEqual(len(a["attempts"]), 1)

    async def test_health(self):
        await self.logged_in()
        st, data, _ = await self.env.call("GET", "/api/health")
        self.assertEqual((st, data["ok"], data["node"]["mining_ready"], data["pool"]["running"], data["database"]["version"]), (200, True, True, True, LATEST_VERSION))
        st, live, _ = await self.env.call("GET", "/api/health/live")
        self.assertEqual((st, live), (200, {"ok": True}))


class SettingsApiTest(Case):
    async def test_get_and_update_apply_to_the_pool(self):
        await self.logged_in()
        st, data, _ = await self.env.call("GET", "/api/settings")
        self.assertEqual(data["settings"]["stratum_port"], 9877)
        from app import __version__
        self.assertEqual(data["version"], __version__)
        self.assertIn("stratum_port", data["restart_required_keys"])
        st, data, _ = await self.env.call("PUT", "/api/settings", {"settings": {"diff_mode": "fixed", "stratum_port": 4000, "start_difficulty": 64}})
        self.assertEqual(st, 200)
        self.assertEqual(data["changed"], ["diff_mode", "start_difficulty", "stratum_port"])
        self.assertEqual(data["restart_required"], ["stratum_port"])
        self.assertEqual(self.env.pool.applied[-1][1], "fixed")
        self.assertEqual(self.env.settings.get("stratum_port"), 4000)
        types = [e["type"] for e in self.env.sink._events]
        self.assertIn("settings_changed", types)

    async def test_unchanged_update_does_not_touch_the_pool(self):
        await self.logged_in()
        st, data, _ = await self.env.call("PUT", "/api/settings", {"settings": {"stratum_port": 9877}})
        self.assertEqual((st, data["changed"]), (200, []))
        self.assertEqual(self.env.pool.applied, [])

    async def test_validation_errors_are_fieldwise_and_atomic(self):
        await self.logged_in()
        st, data, _ = await self.env.call("PUT", "/api/settings", {"settings": {"stratum_port": 0, "target_share_time": 0, "bogus": 1}})
        self.assertEqual((st, data["error"]), (400, "invalid_settings"))
        self.assertEqual(set(data["details"]), {"stratum_port", "target_share_time", "bogus"})
        self.assertEqual(self.env.settings.get("stratum_port"), 9877)

    async def test_bad_bodies(self):
        await self.logged_in()
        for body in (None, [], "x", {"settings": []}, {"nope": 1}, {"settings": {}, "confirm_payout": "yes"}):
            st, data, _ = await self.env.call("PUT", "/api/settings", body, raw=None if body is not None else b"")
            self.assertEqual(st, 400, body)

    async def test_payout_flow_with_confirmation_and_history(self):
        await self.logged_in()
        st, data, _ = await self.env.call("PUT", "/api/payout", {"address": ADDR_A})
        self.assertEqual((st, data["payout_changed"], data["configured"], data["address"]), (200, True, True, ADDR_A))
        self.assertEqual(data["kind"], "p2pkh")
        st, data, _ = await self.env.call("PUT", "/api/payout", {"address": ADDR_B})
        self.assertEqual((st, data["error"]), (409, "invalid_settings"))
        self.assertEqual(self.env.settings.get("payout_address"), ADDR_A)
        st, data, _ = await self.env.call("PUT", "/api/payout", {"address": ADDR_B, "confirm": True})
        self.assertEqual((st, data["address"]), (200, ADDR_B))
        st, data, _ = await self.env.call("GET", "/api/payout")
        self.assertEqual([(h["address"], h["previous_address"]) for h in data["history"]], [(ADDR_B, ADDR_A), (ADDR_A, None)])
        self.assertIn("payout_changed", [e["type"] for e in self.env.sink._events])
        self.assertTrue(any(c[0].get("payout_address") for c in self.env.pool.applied))

    async def test_invalid_payout_addresses(self):
        await self.logged_in()
        for addr in (cashaddr("p2pkh", bytes(20), "bitcoincash"), "hello", b58encode(111, bytes(20))):
            st, data, _ = await self.env.call("PUT", "/api/payout", {"address": addr, "confirm": True})
            self.assertEqual((st, data["error"]), (400, "invalid_settings"), addr)
        self.assertEqual((await self.env.call("PUT", "/api/payout", {"address": 5}))[0], 400)
        self.assertEqual((await self.env.call("PUT", "/api/payout", {}))[0], 400)

    async def test_node_confirmation_of_payout_script(self):
        class Rpc:
            def __init__(self, script):
                self.script = script

            def call(self, method, params=None, timeout=None):
                return {"isvalid": True, "address": params[0], "scriptPubKey": self.script}
        good = "76a914" + bytes(range(20)).hex() + "88ac"
        for script, expect in ((good, 200), ("a914" + "00" * 20 + "87", 400)):
            env = Env(node_rpc=Rpc(script))
            try:
                await env.setup_and_login()
                st, data, _ = await env.call("PUT", "/api/payout", {"address": ADDR_A})
                self.assertEqual(st, expect)
                if expect == 200:
                    self.assertEqual(env.settings.payout_history()[0]["node_confirmed"], 1)
                else:
                    self.assertIsNone(env.settings.get("payout_address"))
            finally:
                env.close()

    async def test_connection_info(self):
        await self.logged_in()
        st, c, _ = await self.env.call("GET", "/api/connection", host="192.168.178.50:8781")
        self.assertEqual((st, c["recommended_host"], c["stratum_port"], c["password"]), (200, "192.168.178.50", 9877, "x"))
        self.assertEqual(c["stratum_url"], "stratum+tcp://192.168.178.50:9877")
        self.assertEqual(c["username"], "DEINE_XEC_ADRESSE.worker1")
        self.assertIn("Portfreigabe", c["router_hint"])
        self.assertIsNone(c["public_ip"])
        self.assertEqual(c["candidates"][0]["source"], "request-host")
        self.assertIn("stratum+tcp://192.168.178.50:9877", c["miner_config"]["text"])
        await self.env.call("PUT", "/api/settings", {"settings": {"payout_address": ADDR_A, "pool_hostname": "pool.example.org", "stratum_port": 3333}})
        st, c, _ = await self.env.call("GET", "/api/connection", host="192.168.178.50:8781")
        self.assertEqual((c["recommended_host"], c["stratum_url"], c["username"]), ("pool.example.org", "stratum+tcp://pool.example.org:3333", f"{ADDR_A.split(':', 1)[-1]}.worker1"))

    async def test_connection_info_env_override_and_no_host(self):
        env = Env(env={"POOL_HOST": "pool.lan"})
        try:
            await env.setup_and_login()
            st, c, _ = await env.call("GET", "/api/connection", host="10.1.1.1:80")
            self.assertEqual(c["recommended_host"], "pool.lan")
            st, c, _ = await env.call("GET", "/api/connection", host="bad host!!")
            self.assertEqual(c["recommended_host"], "pool.lan")
        finally:
            env.close()

    async def test_public_ip_only_when_a_provider_is_given(self):
        await self.logged_in()
        self.env.service.public_ip_provider = lambda: "203.0.113.7"
        st, c, _ = await self.env.call("GET", "/api/connection", host="a.lan")
        self.assertEqual(c["public_ip"], "203.0.113.7")
        self.env.service.public_ip_provider = lambda: 1 / 0
        st, c, _ = await self.env.call("GET", "/api/connection", host="a.lan")
        self.assertIsNone(c["public_ip"])


class PublicPortTest(Case):
    async def test_public_stratum_port_from_environment(self):
        await self.logged_in()
        self.env.service.env = {"PUBLIC_STRATUM_PORT": "3333"}
        st, c, _ = await self.env.call("GET", "/api/connection", host="a.lan")
        self.assertEqual((c["stratum_port"], c["miner_config"]["port"]), (3333, 3333))
        self.assertTrue(c["stratum_url"].endswith(":3333"))
        for bad in ("0", "70000", "abc", ""):
            self.env.service.env = {"PUBLIC_STRATUM_PORT": bad}
            st, c, _ = await self.env.call("GET", "/api/connection", host="a.lan")
            self.assertEqual(c["stratum_port"], 9877, bad)


class BlocksAndSharesTest(Case):
    def seed_block(self, status="node_accepted", conf=1, h="aa"):
        self.env.sink.on_block_event({"type": "block_accepted", "time": 5.0, "hash": h * 32, "height": 1234, "prev_hash": "bb" * 32,
                                      "found_at": 4.0, "worker": "rig1", "session": "s", "template_id": "t", "reward_units": 17_000_000,
                                      "payout_script": "76a914" + "00" * 20 + "88ac", "payout_address": ADDR_A, "header_hex": "cd" * 80,
                                      "block_hex": "ee" * 10, "status": status, "confirmations": conf,
                                      "history": [[4.0, "candidate", "x"], [5.0, status, "accepted by node"]], "updated_at": 5.0})
        self.env.sink.flush()

    async def test_block_list_detail_and_payout_semantics(self):
        await self.logged_in()
        self.seed_block("node_accepted", 1)
        st, data, _ = await self.env.call("GET", "/api/blocks")
        b = data["blocks"][0]
        self.assertEqual((b["height"], b["status"], b["payout_status"], b["reward_xec"], b["blocks_to_maturity"], b["maturity_confirmations"]),
                         (1234, "node_accepted", "immature", "170000", 100, 101))
        self.assertEqual(data["summary"]["by_status"], {"node_accepted": 1})
        self.assertEqual(data["total"], 1)
        st, d, _ = await self.env.call("GET", f"/api/blocks/{'aa' * 32}")
        self.assertEqual((st, d["has_block_hex"], d["events"][0]["type"]), (200, True, "block_accepted"))
        self.assertEqual(d["history"][-1][1], "node_accepted")
        for h in ("zz", "a" * 63, "g" * 64):
            self.assertEqual((await self.env.call("GET", f"/api/blocks/{h}"))[0], 400, h)
        self.assertEqual((await self.env.call("GET", "/api/blocks/../etc"))[0], 404)       # kein gueltiger Pfad
        self.assertEqual((await self.env.call("GET", f"/api/blocks/{'cc' * 32}"))[0], 404)

    async def test_no_payout_before_node_accepted_and_mature_state(self):
        await self.logged_in()
        self.seed_block("rejected", None, "11")
        self.seed_block("mature", 501, "22")
        st, data, _ = await self.env.call("GET", "/api/blocks")
        by = {b["hash"][:2]: b for b in data["blocks"]}
        self.assertEqual((by["11"]["payout_status"], by["11"]["blocks_to_maturity"]), ("none", None))
        self.assertEqual((by["22"]["payout_status"], by["22"]["blocks_to_maturity"]), ("mature", 0))

    async def test_regtest_uses_its_own_maturity(self):
        await self.logged_in()
        self.env.settings.update({"network": "regtest"})
        self.seed_block("node_accepted", 1)
        st, data, _ = await self.env.call("GET", "/api/blocks")
        self.assertEqual((data["blocks"][0]["blocks_to_maturity"], data["blocks"][0]["maturity_confirmations"]), (100, 101))

    def seed_shares(self):
        from test_events import share
        for i in range(30):
            self.env.sink.on_share(share("accepted", t=100.0 + i, worker="rig1", nonce=i))
        self.env.sink.on_share(share("rejected", t=200.0, worker="rig2", reason="low-difficulty", credited=None))
        self.env.sink.on_share(share("stale", t=201.0, worker="rig2", reason="stale-job", credited=None))
        self.env.sink.on_share(share("block_candidate", t=202.0, worker="rig1", reason="network-target-reached", meets_network_target=True))
        self.env.sink.flush()

    async def test_share_queries_and_filters(self):
        await self.logged_in()
        self.seed_shares()
        st, d, _ = await self.env.call("GET", "/api/shares", query={"limit": "5"})
        self.assertEqual((len(d["shares"]), d["total"], d["shares"][0]["status"]), (5, 33, "block_candidate"))
        self.assertNotIn("header_hex", d["shares"][0])                      # Liste bleibt schlank
        st, d, _ = await self.env.call("GET", "/api/shares", query={"status": "rejected"})
        self.assertEqual([s["reason"] for s in d["shares"]], ["low-difficulty"])
        st, d, _ = await self.env.call("GET", "/api/shares", query={"worker": "rig2"})
        self.assertEqual(d["total"], 2)
        st, d, _ = await self.env.call("GET", "/api/shares", query={"since": "200"})
        self.assertEqual(d["total"], 3)
        st, d, _ = await self.env.call("GET", "/api/shares", query={"limit": "99999"})
        self.assertEqual(len(d["shares"]), 33)                              # begrenzt, kein Fehler
        for q in ({"status": "bogus"}, {"worker": "bad name"}, {"since": "x"}, {"limit": "abc"}):
            self.assertEqual((await self.env.call("GET", "/api/shares", query=q))[0], 400, q)

    async def test_share_detail_has_full_diagnostics(self):
        await self.logged_in()
        self.seed_shares()
        st, lst, _ = await self.env.call("GET", "/api/shares", query={"status": "block_candidate"})
        sid = lst["shares"][0]["id"]
        st, d, _ = await self.env.call("GET", f"/api/shares/{sid}")
        self.assertEqual((st, len(d["header_hex"]), d["network_target"], d["extranonce1"]), (200, 160, "00" * 32, "0a0b0c0d"))
        self.assertEqual((await self.env.call("GET", "/api/shares/999999"))[0], 404)
        self.assertEqual((await self.env.call("GET", "/api/shares/abc"))[0], 400)

    async def test_block_diagnostics_export(self):
        import hashlib
        await self.logged_in()
        header = bytes(range(80))
        good = hashlib.sha256(hashlib.sha256(header).digest()).digest()[::-1].hex()
        self.env.sink.on_block_event({"type": "block_accepted", "time": 5.0, "hash": good, "height": 7, "prev_hash": "bb" * 32,
                                      "found_at": 4.0, "worker": "rig1", "session": "s", "template_id": "t", "reward_units": 17_000_000,
                                      "payout_script": "76a914" + "00" * 20 + "88ac", "payout_address": ADDR_A, "header_hex": header.hex(),
                                      "block_hex": "ee" * 10, "status": "node_accepted", "confirmations": 1,
                                      "history": [[4.0, "candidate", "x"]], "updated_at": 5.0})
        from test_events import share
        sh = share("block_candidate", t=4.0, worker="rig1", reason="network-target-reached", meets_network_target=True, header=header.hex())
        self.env.sink.on_share(sh)
        self.env.sink.flush()
        st, d, _ = await self.env.call("GET", f"/api/blocks/{good}/diagnostics")
        self.assertEqual(st, 200)
        self.assertEqual(d["format"], "ecash-solo-pool-block-diagnostics/1")
        self.assertEqual(d["header_check"], {"computed_hash": good, "matches_block_hash": True})
        self.assertEqual(len(d["triggering_shares"]), 1)
        self.assertNotIn("block_hex", d)
        st, d2, _ = await self.env.call("GET", f"/api/blocks/{good}/diagnostics", query={"include_block_hex": "1"})
        self.assertEqual(d2["block_hex"], "ee" * 10)
        self.assertNotIn("password", str(d).lower())
        self.assertEqual((await self.env.call("GET", f"/api/blocks/{'cc' * 32}/diagnostics"))[0], 404)
        self.assertEqual((await self.env.call("GET", "/api/blocks/zz/diagnostics"))[0], 400)

    async def test_block_diagnostics_flags_header_hash_mismatch(self):
        await self.logged_in()
        self.seed_block("node_accepted", 1)                                # Header "cd"*80 passt nicht zum Hash "aa"*32
        st, d, _ = await self.env.call("GET", f"/api/blocks/{'aa' * 32}/diagnostics")
        self.assertEqual((st, d["header_check"]["matches_block_hash"]), (200, False))

    async def test_diagnostic_stats_match_the_spec_list(self):
        await self.logged_in()
        self.seed_shares()
        self.seed_block("node_accepted", 3, "aa")
        self.seed_block("rejected", None, "bb")
        st, d, _ = await self.env.call("GET", "/api/diagnostics/stats")
        s = d["stored"]
        self.assertEqual((s["checked"], s["accepted"], s["rejected"], s["reached_network_target"]), (33, 31, 2, 1))
        self.assertEqual((s["block_candidates"], s["blocks_submitted"], s["blocks_accepted"], s["blocks_rejected"]), (2, 2, 1, 1))
        self.assertEqual(s["rejected_by_reason"], {"low-difficulty": 1, "stale-job": 1})
        self.assertEqual(d["since_start"], {"checked": 40, "accepted": 35})

    async def test_events_errors_and_difficulty(self):
        await self.logged_in()
        self.env.sink.on_event({"type": "authorize_failed", "time": 1.0, "reason": "x", "ip": "1.1.1.1"})
        self.env.sink.on_event({"type": "difficulty_changed", "time": 2.0, "session": "a", "worker": "rig1", "ip": "i", "old": 256.0, "new": 512.0, "reason": "retarget", "hashrate": 1e12})
        self.env.sink.log_error("test", "something happened", {"x": 1})
        self.env.sink.flush()
        st, d, _ = await self.env.call("GET", "/api/events", query={"level": "WARNING"})
        self.assertEqual([e["type"] for e in d["events"]], ["authorize_failed"])
        st, d, _ = await self.env.call("GET", "/api/errors")
        self.assertEqual(d["errors"][0]["message"], "something happened")
        st, d, _ = await self.env.call("GET", "/api/difficulty")
        self.assertEqual(d["settings"]["target_share_time"], 15.0)
        self.assertEqual((d["recent_changes"][0]["new"], d["miners"][0]["worker"]), (512.0, "rig1"))


class BackupApiTest(Case):
    async def test_create_list_restore_roundtrip(self):
        await self.logged_in()
        await self.env.call("PUT", "/api/settings", {"settings": {"coinbase_tag": "/OLD/"}})
        st, b, _ = await self.env.call("POST", "/api/backups")
        self.assertEqual(st, 200)
        name = b["name"]
        st, lst, _ = await self.env.call("GET", "/api/backups")
        self.assertEqual([x["name"] for x in lst["backups"]], [name])
        await self.env.call("PUT", "/api/settings", {"settings": {"coinbase_tag": "/NEW/"}})
        st, d, _ = await self.env.call("POST", "/api/backups/restore", {"name": name})
        self.assertEqual((st, d["error"]), (409, "confirmation_required"))
        self.assertEqual(self.env.settings.get("coinbase_tag"), "/NEW/")
        st, d, _ = await self.env.call("POST", "/api/backups/restore", {"name": name, "confirm": True})
        self.assertEqual(st, 200, d)
        self.assertTrue(d["safety_backup"].startswith("xec-pool-before-restore-"))
        self.assertEqual(self.env.settings.get("coinbase_tag"), "/OLD/")            # Datenbank wieder offen und zurueckgesetzt
        self.assertEqual((await self.env.call("GET", "/api/overview"))[0], 200)

    async def test_restore_rejects_bad_names_and_unknown_backups(self):
        await self.logged_in()
        for name in ("../../etc/passwd", "x.db", "xec-pool-20240101-000000.db/../x", ""):
            st, d, _ = await self.env.call("POST", "/api/backups/restore", {"name": name, "confirm": True})
            self.assertEqual(st, 400, name)
        st, d, _ = await self.env.call("POST", "/api/backups/restore", {"name": "xec-pool-20240101-000000.db", "confirm": True})
        self.assertEqual(st, 404)

    async def test_corrupt_backup_file_is_refused_and_database_stays_usable(self):
        await self.logged_in()
        os.makedirs(self.env.service.backup_dir, exist_ok=True)
        bad = os.path.join(self.env.service.backup_dir, "xec-pool-20240101-000000.db")
        with open(bad, "wb") as fh:
            fh.write(b"garbage" * 300)
        await self.env.call("PUT", "/api/settings", {"settings": {"coinbase_tag": "/KEEP/"}})
        st, d, _ = await self.env.call("POST", "/api/backups/restore", {"name": "xec-pool-20240101-000000.db", "confirm": True})
        self.assertEqual((st, d["error"]), (400, "restore_failed"))
        self.assertEqual(self.env.settings.get("coinbase_tag"), "/KEEP/")
        self.assertEqual((await self.env.call("GET", "/api/overview"))[0], 200)

    async def test_config_export_and_import(self):
        await self.logged_in()
        await self.env.call("PUT", "/api/settings", {"settings": {"stratum_port": 5000, "payout_address": ADDR_A}})
        st, cfg, _ = await self.env.call("GET", "/api/config/export")
        self.assertEqual((st, cfg["format"], cfg["settings"]["stratum_port"]), (200, "ecash-solo-pool-config", 5000))
        self.assertNotIn("password", json.dumps(cfg).lower())
        await self.env.call("PUT", "/api/settings", {"settings": {"stratum_port": 6000}})
        st, d, _ = await self.env.call("POST", "/api/config/import", {"format": cfg["format"], "version": 1, "settings": cfg["settings"]})
        self.assertEqual((st, d["changed"]), (200, ["stratum_port"]))
        self.assertEqual(self.env.settings.get("stratum_port"), 5000)
        st, d, _ = await self.env.call("POST", "/api/config/import", {"format": "ecash-solo-pool-config", "version": 1, "settings": {"stratum_port": 0}})
        self.assertEqual((st, d["error"]), (400, "import_failed"))
        self.assertEqual((await self.env.call("POST", "/api/config/import", {"format": "x"}))[0], 400)


class DispatcherTest(Case):
    async def test_unknown_path_wrong_method_trailing_slash(self):
        await self.logged_in()
        self.assertEqual((await self.env.call("GET", "/api/nothing"))[0], 404)
        self.assertEqual((await self.env.call("GET", "/other"))[0], 404)
        st, d, h = await self.env.call("DELETE", "/api/settings")
        self.assertEqual((st, h["Allow"]), (405, "GET, PUT"))
        self.assertEqual((await self.env.call("GET", "/api/overview/"))[0], 200)
        self.assertEqual((await self.env.call("get", "/api/overview"))[0], 200)

    async def test_bad_json_non_object_and_too_large(self):
        await self.logged_in()
        self.assertEqual((await self.env.call("PUT", "/api/settings", raw=b"{not json"))[1]["error"], "bad_json")
        self.assertEqual((await self.env.call("PUT", "/api/settings", raw=b"\xff\xfe"))[0], 400)
        self.assertEqual((await self.env.call("PUT", "/api/settings", raw=b"[1,2]"))[0], 400)
        st, d, _ = await self.env.call("PUT", "/api/settings", raw=b'{"settings":{"coinbase_tag":"' + b"x" * 1_100_000 + b'"}}')
        self.assertEqual((st, d["error"]), (413, "too_large"))

    async def test_internal_errors_never_leak_details(self):
        await self.logged_in()
        self.env.pool.fail_status = True
        import logging
        logging.getLogger("xecpool.api").setLevel(logging.CRITICAL)
        try:
            st, d, _ = await self.env.call("GET", "/api/overview")
        finally:
            logging.getLogger("xecpool.api").setLevel(logging.NOTSET)
        self.assertEqual((st, d), (500, {"error": "internal", "message": "internal error"}))
        self.assertNotIn("boom", json.dumps(d))

    async def test_security_headers_on_every_response(self):
        await self.logged_in()
        for path in ("/api/overview", "/api/nothing", "/api/health/live"):
            _, _, h = await self.env.call("GET", path)
            self.assertEqual(h["X-Content-Type-Options"], "nosniff")
            self.assertEqual(h["Cache-Control"], "no-store")
            self.assertEqual(h["X-Frame-Options"], "DENY")

    async def test_non_finite_numbers_become_null_so_json_stays_valid(self):
        await self.logged_in()
        self.env.node["difficulty_tip"] = float("inf")
        self.env.node["network_hashps"] = float("nan")
        st, d, _ = await self.env.call("GET", "/api/node")
        self.assertEqual((d["difficulty_tip"], d["network_hashps"]), (None, None))
        json.dumps(d, allow_nan=False)

    async def test_all_responses_are_strict_json(self):
        await self.logged_in()
        for path in ("/api/overview", "/api/miners", "/api/settings", "/api/payout", "/api/connection", "/api/blocks",
                     "/api/shares", "/api/diagnostics/stats", "/api/events", "/api/errors", "/api/difficulty", "/api/backups",
                     "/api/config/export", "/api/health"):
            st, d, _ = await self.env.call("GET", path)
            self.assertEqual(st, 200, path)
            json.dumps(d, allow_nan=False)


if __name__ == "__main__":
    unittest.main()
