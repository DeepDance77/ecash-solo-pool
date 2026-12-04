"""Testet ecash-node/entrypoint.sh im Trockenlauf (XEC_DRYRUN=1), ohne Core."""
import hashlib
import hmac
import os
import re
import stat
import subprocess
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, "ecash-node", "entrypoint.sh")
HEALTH = os.path.join(ROOT, "ecash-node", "healthcheck.sh")


def read(path):
    with open(path) as fh:
        return fh.read()


def run(env_extra, data, secrets):
    env = {"PATH": os.environ["PATH"], "XEC_DRYRUN": "1", "DATA_DIR": data, "SECRETS_DIR": secrets}
    env.update(env_extra)
    return subprocess.run(["sh", SCRIPT], env=env, capture_output=True, text=True)


class AllowListTest(unittest.TestCase):
    def test_single_and_multiple_networks(self):
        with tempfile.TemporaryDirectory() as d:
            r = run({"RPC_ALLOW_IP": "10.21.0.0/16"}, os.path.join(d, "d"), os.path.join(d, "s"))
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("-rpcallowip=10.21.0.0/16", r.stdout)
            self.assertNotIn("172.16.0.0/12", r.stdout)
            r = run({"RPC_ALLOW_IP": "10.21.0.0/16,192.168.5.0/24"}, os.path.join(d, "d2"), os.path.join(d, "s2"))
            self.assertEqual(r.stdout.count("-rpcallowip="), 2)


class EntrypointTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data = os.path.join(self.tmp.name, "data")
        self.sec = os.path.join(self.tmp.name, "secrets")

    def tearDown(self):
        self.tmp.cleanup()

    def creds(self):
        out = {}
        for line in read(os.path.join(self.sec, "node-rpc.env")).splitlines():
            k, _, v = line.strip().partition("=")
            out[k] = v
        return out

    def test_syntax_ok(self):
        for s in (SCRIPT, HEALTH):
            r = subprocess.run(["dash", "-n", s], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)

    def test_dryrun_args_mainnet(self):
        r = run({}, self.data, self.sec)
        self.assertEqual(r.returncode, 0, r.stderr)
        line = r.stdout.strip()
        self.assertIn("-rpcport=8332", line)
        self.assertIn("-rpcbind=0.0.0.0", line)
        for net in ("172.16.0.0/12", "192.168.0.0/16", "10.0.0.0/8"):
            self.assertIn(f"-rpcallowip={net}", line)
        self.assertIn("-dbcache=300", line)
        self.assertIn("-rpcthreads=8", line)
        self.assertIn("-rpcworkqueue=64", line)
        self.assertNotIn("-nominting", line)  # Peercoin-Schalter, bei Bitcoin ABC unbekannt
        self.assertIn("-avalanchestakingrewards=1", line)
        self.assertNotIn("-testnet", line)
        self.assertNotIn("-regtest", line)
        self.assertNotIn("-prune", line)

    def test_rpcauth_hash_matches_core_scheme(self):
        run({}, self.data, self.sec)
        c = self.creds()
        conf = read(os.path.join(self.data, "bitcoin.conf"))
        m = re.search(r"^rpcauth=(\w+):([0-9a-f]+)\$([0-9a-f]{64})$", conf, re.M)
        self.assertIsNotNone(m, conf)
        user, salt, digest = m.groups()
        self.assertEqual(user, c["RPC_USER"])
        expected = hmac.new(salt.encode(), c["RPC_PASSWORD"].encode(), hashlib.sha256).hexdigest()
        self.assertEqual(digest, expected)

    def test_password_not_in_conf_or_stdout(self):
        r = run({}, self.data, self.sec)
        pw = self.creds()["RPC_PASSWORD"]
        self.assertEqual(len(pw), 64)
        self.assertNotIn(pw, read(os.path.join(self.data, "bitcoin.conf")))
        self.assertNotIn(pw, r.stdout + r.stderr)

    def test_file_permissions_are_private(self):
        run({}, self.data, self.sec)
        for p in (os.path.join(self.sec, "node-rpc.env"), os.path.join(self.data, "bitcoin.conf")):
            mode = stat.S_IMODE(os.stat(p).st_mode)
            self.assertEqual(mode, 0o600, f"{p}: {oct(mode)}")

    def test_password_is_stable_across_restarts_but_salt_changes(self):
        run({}, self.data, self.sec)
        pw1 = self.creds()["RPC_PASSWORD"]
        conf1 = read(os.path.join(self.data, "bitcoin.conf"))
        run({}, self.data, self.sec)
        self.assertEqual(self.creds()["RPC_PASSWORD"], pw1)
        self.assertNotEqual(read(os.path.join(self.data, "bitcoin.conf")), conf1)

    def test_networks_and_prune(self):
        self.assertIn("-testnet", run({"ECASH_NETWORK": "test"}, self.data, self.sec).stdout)
        self.assertIn("-regtest", run({"ECASH_NETWORK": "regtest"}, self.data, self.sec).stdout)
        self.assertIn("-prune=2000", run({"PRUNE_MB": "2000"}, self.data, self.sec).stdout)

    def test_invalid_input_rejected(self):
        bad = [
            {"ECASH_NETWORK": "signet"},
            {"DBCACHE_MB": "abc"},
            {"MAX_CONNECTIONS": "-1"},
            {"PRUNE_MB": "1;rm"},
            {"RPC_ALLOW_IP": "0.0.0.0/0\nrpcallowip=1.1.1.1"},
            {"RPC_ALLOW_IP": "10.0.0.0/8,evil"},
            {"RPC_ALLOW_IP": "10.0.0.0/8 -evil"},
        ]
        for env in bad:
            r = run(env, self.data, self.sec)
            self.assertNotEqual(r.returncode, 0, env)
            self.assertNotIn("DRYRUN", r.stdout, env)


class HealthcheckTest(unittest.TestCase):
    def check(self, cli_body):
        with tempfile.TemporaryDirectory() as d:
            sec = os.path.join(d, "s")
            os.makedirs(sec)
            with open(os.path.join(sec, "node-rpc.env"), "w") as fh:
                fh.write("RPC_USER=xecpool\nRPC_PASSWORD=pw\nRPC_PORT=8332\n")
            cli = os.path.join(d, "fakecli")
            with open(cli, "w") as fh:
                fh.write("#!/bin/sh\n" + cli_body)
            os.chmod(cli, 0o755)
            env = {"PATH": os.environ["PATH"], "SECRETS_DIR": sec, "ECASH_CLI": cli}
            return subprocess.run(["sh", HEALTH], env=env, capture_output=True).returncode

    def test_ok(self):
        self.assertEqual(self.check('echo "{}"; exit 0\n'), 0)

    def test_warmup_counts_as_healthy(self):
        self.assertEqual(self.check('echo "error code: -28"; echo "Loading block index..."; exit 1\n'), 0)

    def test_other_error_is_unhealthy(self):
        self.assertEqual(self.check('echo "error: Could not connect to the server"; exit 1\n'), 1)

    def test_missing_credentials_is_unhealthy(self):
        env = {"PATH": os.environ["PATH"], "SECRETS_DIR": "/nonexistent"}
        self.assertEqual(subprocess.run(["sh", HEALTH], env=env).returncode, 1)

    def test_password_is_passed_via_stdin_not_argv(self):
        marker = "#!/bin/sh\ncase \"$*\" in *pw*) echo LEAK; exit 1;; esac\nread l; [ \"$l\" = pw ] || exit 1\nexit 0\n"
        self.assertEqual(self.check(marker.split("\n", 1)[1]), 0)


if __name__ == "__main__":
    unittest.main()


class PeerKickTest(unittest.TestCase):
    """Die Hintergrund-Anschubhilfe ruft bei 0 Verbindungen addnode ... onetry fuer Adressen aus getnodeaddresses auf
    (gegen ein gefaelschtes bitcoin-cli getestet, NICHT gegen eine echte Node)."""

    def test_kicks_peers_when_no_connections(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "bin"))
            cli = os.path.join(d, "bin", "bitcoin-cli")
            with open(cli, "w") as fh:
                fh.write("#!/bin/sh\necho \"$@\" >> \"$FAKE_LOG\"\ncase \"$*\" in\n"
                         "  *getconnectioncount*) cat \"$FAKE_STATE\" 2>/dev/null || echo 0 ;;\n"
                         "  *getnodeaddresses*) printf '[\\n  {\\n    \"address\": \"172.93.221.151\",\\n    \"port\": 8333\\n  }\\n]\\n' ;;\n"
                         "  *addnode*) echo 5 > \"$FAKE_STATE\" ;;\nesac\n")
            daemon = os.path.join(d, "bin", "bitcoind")
            with open(daemon, "w") as fh:
                fh.write("#!/bin/sh\nsleep 6\n")
            os.chmod(cli, 0o755)
            os.chmod(daemon, 0o755)
            ep = os.path.join(d, "ep.sh")
            with open(ep, "w") as fh:
                fh.write(read(SCRIPT).replace("sleep 90", "sleep 1").replace("sleep 60", "sleep 1"))
            log = os.path.join(d, "log")
            env = {"PATH": os.path.join(d, "bin") + ":" + os.environ["PATH"], "ECASH_BIN": "bitcoind", "DATA_DIR": os.path.join(d, "data"),
                   "SECRETS_DIR": os.path.join(d, "sec"), "FAKE_LOG": log, "FAKE_STATE": os.path.join(d, "state")}
            r = subprocess.run(["sh", ep], env=env, capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            import time
            for _ in range(40):
                if os.path.exists(log) and "addnode" in read(log):
                    break
                time.sleep(0.25)
            self.assertIn("addnode 172.93.221.151:8333 onetry", read(log))

    def test_can_be_disabled(self):
        with tempfile.TemporaryDirectory() as d:
            r = run({"PEER_KICK": "0"}, os.path.join(d, "d"), os.path.join(d, "s"))
            self.assertEqual(r.returncode, 0, r.stderr)
