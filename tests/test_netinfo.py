import unittest

from app.netinfo import classify_ip, detect_addresses, interface_addresses, parse_host_header

IFACES = [{"ifname": "lo", "ip": "127.0.0.1", "scope": "loopback"}, {"ifname": "eth0", "ip": "192.168.178.50", "scope": "private"},
          {"ifname": "docker0", "ip": "172.17.0.1", "scope": "private"}]


class ClassifyTest(unittest.TestCase):
    def test_scopes(self):
        for ip, scope in (("127.0.0.1", "loopback"), ("192.168.1.5", "private"), ("10.0.0.1", "private"),
                          ("172.17.0.2", "private"), ("169.254.1.1", "link-local"), ("8.8.8.8", "public"),
                          ("100.64.0.1", "other"), ("203.0.113.5", "private"), ("nonsense", "invalid"), ("", "invalid")):
            self.assertEqual(classify_ip(ip), scope, ip)


class HostHeaderTest(unittest.TestCase):
    def test_parsing(self):
        self.assertEqual(parse_host_header("192.168.1.5:8781"), "192.168.1.5")
        self.assertEqual(parse_host_header("pool.local"), "pool.local")
        self.assertEqual(parse_host_header("pool.local:80"), "pool.local")
        for bad in (None, "", "[::1]:80", "bad host", "a;b", "x" * 300, 5, "a:b:c"):
            self.assertIsNone(parse_host_header(bad), bad)


class DetectTest(unittest.TestCase):
    def detect(self, **kw):
        kw.setdefault("env", {})
        return detect_addresses(interfaces=lambda: IFACES, **kw)

    def test_priority_setting_env_request_interface(self):
        r = self.detect(request_host="192.168.178.60:8781", pool_hostname="pool.example.org", env={"POOL_HOST": "env.lan"})
        self.assertEqual([c["source"] for c in r["candidates"]][:3], ["setting", "env:POOL_HOST", "request-host"])
        self.assertEqual(r["recommended_host"], "pool.example.org")

    def test_request_host_beats_interfaces_and_loopback_is_ignored(self):
        r = self.detect(request_host="192.168.178.60:8781")
        self.assertEqual((r["recommended_host"], r["candidates"][0]["source"]), ("192.168.178.60", "request-host"))
        self.assertEqual({i["ifname"] for i in r["interfaces"]}, {"eth0", "docker0"})
        self.assertEqual(self.detect(request_host="localhost:8781")["recommended_host"], "192.168.178.50")
        self.assertEqual(self.detect(request_host="127.0.0.1:8781")["recommended_host"], "192.168.178.50")

    def test_interfaces_are_marked_as_possibly_container_addresses(self):
        r = self.detect()
        self.assertEqual(r["recommended_host"], "192.168.178.50")
        self.assertTrue(all("Container" in c["note"] for c in r["candidates"]))

    def test_invalid_env_and_header_values_are_ignored(self):
        r = self.detect(request_host="bad host!", env={"POOL_HOST": "bad host", "HOST_IP": "10.9.8.7"})
        self.assertEqual(r["candidates"][0]["source"], "env:HOST_IP")

    def test_nothing_found(self):
        r = detect_addresses(interfaces=lambda: [], env={})
        self.assertEqual((r["recommended_host"], r["candidates"]), (None, []))

    def test_real_interface_lookup_returns_well_formed_entries(self):
        for e in interface_addresses():
            self.assertEqual(set(e), {"ifname", "ip", "scope"})
            self.assertNotEqual(e["scope"], "invalid")


if __name__ == "__main__":
    unittest.main()
