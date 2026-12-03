"""Phase 18: Die Umbrel-App wird aus den Vorlagen erzeugt und auf Format, Platzhalter und Widerspruchsfreiheit geprueft.
Nicht geprueft werden kann hier das Verhalten in umbrelOS selbst."""
import os
import subprocess
import sys
import tempfile
import unittest

try:
    import yaml
except ImportError:          # PyYAML ist keine Laufzeit-Abhaengigkeit; ohne sie wird dieser Test uebersprungen (nicht still bestanden)
    yaml = None

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import render_store                                                    # noqa: E402


@unittest.skipIf(yaml is None, "PyYAML nicht installiert: Umbrel-Store-Tests uebersprungen (pip install pyyaml)")
class UmbrelStoreTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.out = cls.tmp.name
        cls.files = render_store.render("example-user", "1.2.3", "ecash-solo-pool-store", cls.out)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def load(self, rel):
        with open(os.path.join(self.out, rel), encoding="utf-8") as fh:
            return yaml.safe_load(fh)

    def test_files_and_no_leftover_tokens(self):
        self.files = [f for f in self.files if f != "override.yml"]
        self.assertEqual(self.files, ["ecash-solo-pool/docker-compose.yml", "ecash-solo-pool/icon.svg", "ecash-solo-pool/umbrel-app.yml", "umbrel-app-store.yml"])
        for rel in self.files:
            with open(os.path.join(self.out, rel), encoding="utf-8") as fh:
                self.assertNotRegex(fh.read(), r"__[A-Z_]+__", rel)

    def test_store_and_app_ids_follow_the_umbrel_rule(self):
        store = self.load("umbrel-app-store.yml")
        app = self.load("ecash-solo-pool/umbrel-app.yml")
        self.assertRegex(store["id"], r"^[a-z-]+$")                    # nur a-z und Bindestrich
        self.assertTrue(app["id"].startswith(store["id"] + "-"))       # App-ID beginnt mit der Store-ID
        self.assertTrue(os.path.isdir(os.path.join(self.out, app["id"])))            # Ordnername == App-ID

    def test_manifest_fields(self):
        app = self.load("ecash-solo-pool/umbrel-app.yml")
        for key in ("manifestVersion", "id", "name", "tagline", "icon", "category", "version", "port", "description", "developer",
                    "website", "repo", "support", "dependencies", "path", "defaultUsername", "defaultPassword", "releaseNotes"):
            self.assertIn(key, app, key)
        self.assertEqual(app["manifestVersion"], 1)
        self.assertEqual(app["version"], "1.2.3")                      # als Text (YAML-Zahl waere falsch)
        self.assertIsInstance(app["version"], str)
        self.assertEqual(app["port"], 8781)
        self.assertIn("example-user", app["website"])

    def test_compose_wires_proxy_to_the_dashboard_and_hides_rpc(self):
        app = self.load("ecash-solo-pool/umbrel-app.yml")
        dc = self.load("ecash-solo-pool/docker-compose.yml")
        svc = dc["services"]
        self.assertEqual(svc["app_proxy"]["environment"]["APP_HOST"], f"{app['id']}_web_1")      # <app-id>_<dienst>_1
        self.assertEqual(svc["app_proxy"]["environment"]["APP_PORT"], app["port"])
        published = [p for s in svc.values() for p in s.get("ports", [])]
        self.assertTrue(all("8332" not in str(p) for p in published), "RPC-Port darf nie veroeffentlicht werden")
        self.assertEqual(sorted(published), ["8333:8333", "8781:8781", "9877:9877"])
        for name in ("node", "web"):
            self.assertEqual(svc[name]["user"], "1000:1000")
            self.assertTrue(svc[name]["init"])
            self.assertEqual(svc[name]["depends_on"]["init"]["condition"], "service_completed_successfully")
            self.assertIn(":v1.2.3", svc[name]["image"])           # Release-Workflow taggt mit "v"
            self.assertEqual(svc[name]["image"], svc[name]["image"].lower())   # Docker verlangt Kleinschreibung
        self.assertEqual(svc["web"]["environment"]["PUBLIC_STRATUM_PORT"], "9877")

    def test_data_lives_under_app_data_dir_and_survives_updates(self):
        dc = self.load("ecash-solo-pool/docker-compose.yml")
        for name in ("init", "node", "web"):
            for v in dc["services"][name]["volumes"]:
                self.assertTrue(v.startswith("${APP_DATA_DIR}/data"), v)
        self.assertNotIn("rm -rf", yaml.dump(dc))                       # die Init-Schritte loeschen nichts

    def test_node_and_pool_share_the_same_secrets_folder(self):
        dc = self.load("ecash-solo-pool/docker-compose.yml")
        sec = lambda n: [v for v in dc["services"][n]["volumes"] if v.endswith(":/secrets")]   # noqa: E731
        self.assertEqual(sec("node"), sec("web"))
        self.assertEqual(len(sec("node")), 1)

    def test_compose_resolves_with_docker_when_available(self):
        if subprocess.run(["sh", "-c", "command -v docker"], capture_output=True).returncode != 0:
            self.skipTest("docker nicht vorhanden")
        env = dict(os.environ, APP_DATA_DIR="/tmp/umbrel-test-app-data")
        # umbrelOS ergaenzt das Image des app_proxy beim Installieren selbst; fuer die Pruefung wird eine Attrappe ergaenzt.
        override = os.path.join(self.out, "override.yml")
        with open(override, "w") as fh:
            fh.write("services:\n  app_proxy:\n    image: example/app-proxy:test\n")
        r = subprocess.run(["docker", "compose", "-f", os.path.join(self.out, "ecash-solo-pool/docker-compose.yml"), "-f", override,
                            "-p", "t", "config", "-q"], capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_icon_is_valid_svg(self):
        import xml.etree.ElementTree as ET
        root = ET.parse(os.path.join(self.out, "ecash-solo-pool/icon.svg")).getroot()
        self.assertTrue(root.tag.endswith("svg"))

    def test_bad_arguments_are_refused(self):
        for owner, version in (("bad owner", "1.0.0"), ("ok", "v1"), ("-x", "1.0.0"), ("a/b", "1.0.0")):
            with self.assertRaises(SystemExit):
                render_store.render(owner, version, "s", os.path.join(self.out, "x"))

    def test_unreplaced_token_is_an_error(self):
        with tempfile.TemporaryDirectory() as src, tempfile.TemporaryDirectory() as out:
            with open(os.path.join(src, "a.yml"), "w") as fh:
                fh.write("x: __UNKNOWN__\n")
            with self.assertRaises(SystemExit):
                render_store.render("o", "1.0.0", "s", out, src=src)


class OwnerCaseTest(unittest.TestCase):
    def test_mixed_case_owner_gives_lowercase_images_but_keeps_urls(self):
        with tempfile.TemporaryDirectory() as d:
            render_store.render("DeepDance77", "0.1.0", "store", d)
            compose = open(os.path.join(d, "ecash-solo-pool", "docker-compose.yml"), encoding="utf-8").read()
            self.assertIn("ghcr.io/deepdance77/ecash-solo-pool:v0.1.0", compose)
            self.assertNotIn("DeepDance77", compose)
            manifest = open(os.path.join(d, "ecash-solo-pool", "umbrel-app.yml"), encoding="utf-8").read()
            self.assertIn("github.com/DeepDance77/", manifest)


if __name__ == "__main__":
    unittest.main()

