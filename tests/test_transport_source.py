"""Regressionstest fuer den HTTP-422-Fehler der Version 0.1.1 (auf dem Pi gemessen).
FastAPI ist in der Entwicklungsumgebung nicht installiert; der Fehler entstand durch verzoegerte Annotationen in
backend/app/main.py. Dieser Test sichert die Ursache auf Quelltext-Ebene; den echten Lauf macht scripts/smoke_api.py (CI-Job api-transport)."""
import os
import re
import unittest

MAIN = os.path.join(os.path.dirname(__file__), "..", "backend", "app", "main.py")


class TransportSourceTest(unittest.TestCase):
    def test_no_postponed_annotations_in_main(self):
        src = open(MAIN, encoding="utf-8").read()
        code = "\n".join(l for l in src.splitlines() if not l.lstrip().startswith("#"))
        self.assertIsNone(re.search(r"^\s*from __future__ import annotations", code, re.M),
                          "FastAPI-Endpunkte brauchen echte (nicht verzoegerte) Annotationen: sonst HTTP 422")

    def test_request_types_are_imported_before_endpoints(self):
        src = open(MAIN, encoding="utf-8").read()
        self.assertLess(src.index("from fastapi import FastAPI, Request, WebSocket"), src.index("async def api("))



class HeaderValueTest(unittest.TestCase):
    """h11 (uvicorn) verwirft Header-Werte mit Leerzeichen am Rand; das machte in 0.1.2 jede Seite zu Fehler 500."""

    def _assert_valid(self, value):
        self.assertEqual(value, value.strip())
        self.assertRegex(value, r"^[\x20-\x7e]+$")

    def test_csp_without_extra_ancestors(self):
        import sys
        sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))
        from app.main import build_csp
        for extra in ("", "  ", None, "https://umbrel.local", " https://a.example https://b.example "):
            csp = build_csp(extra)
            self._assert_valid(csp)
            self.assertIn("frame-ancestors 'self'", csp)

    def test_security_headers_are_valid(self):
        import sys
        sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))
        from app.routes import SECURITY_HEADERS
        for k, v in SECURITY_HEADERS.items():
            self._assert_valid(v)

if __name__ == "__main__":
    unittest.main()
