"""Fake-JSON-RPC-Server, der das Verhalten der Bitcoin-Familie nachbildet.

Das ist KEINE echte eCash-Node. Die Antwortformen (HTTP 500 bei RPC-Fehlern, 401 bei falschem
Login) entsprechen Bitcoin Core / Bitcoin ABC, sind aber noch nicht gegen eine laufende eCash-Node gemessen.
"""
import base64
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

USER, PASSWORD = "xecpool", "s3cret-test-password"


class FakeNode:
    def __init__(self):
        self.handlers = {}  # method -> callable(params) -> result | raises FakeRpcError
        self.calls = []
        self.lock = threading.Lock()
        node = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                length = int(self.headers.get("Content-Length", 0))
                req = json.loads(self.rfile.read(length))
                expected = "Basic " + base64.b64encode(f"{USER}:{PASSWORD}".encode()).decode()
                if self.headers.get("Authorization") != expected:
                    self.send_response(401)
                    self.end_headers()
                    return
                with node.lock:
                    node.calls.append((req["method"], req["params"]))
                fn = node.handlers.get(req["method"])
                if fn is None:
                    body, status = {"result": None, "error": {"code": -32601, "message": "Method not found"}, "id": req["id"]}, 404
                else:
                    try:
                        body, status = {"result": fn(req["params"]), "error": None, "id": req["id"]}, 200
                    except FakeRpcError as e:
                        body, status = {"result": None, "error": {"code": e.code, "message": e.message}, "id": req["id"]}, 500
                data = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                try:
                    self.wfile.write(data)
                except (BrokenPipeError, ConnectionResetError):
                    pass  # Client hat (z. B. wegen Timeout) schon aufgelegt

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.server.daemon_threads = True
        self.port = self.server.server_address[1]
        self.url = f"http://127.0.0.1:{self.port}/"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *a):
        self.server.shutdown()
        self.server.server_close()


class FakeRpcError(Exception):
    def __init__(self, code, message):
        self.code, self.message = code, message


def synced_node(fake, *, chain="main", blocks=1000, headers=1000, ibd=False, peers=8, tip_time=1_000_000):
    fake.handlers["getblockchaininfo"] = lambda p: {
        "chain": chain, "blocks": blocks, "headers": headers, "bestblockhash": "ab" * 32,
        "difficulty": 12.5, "time": tip_time, "mediantime": tip_time - 600,
        "verificationprogress": 0.99991, "initialblockdownload": ibd, "chainwork": "00",
        "size_on_disk": 123456789, "warnings": "",
    }
    fake.handlers["getnetworkinfo"] = lambda p: {
        "version": 340600, "subversion": "/Bitcoin ABC:0.34.6(EB32.0)/",
        "protocolversion": 70016, "connections": peers, "connections_in": 2, "connections_out": max(peers - 2, 0),
    }
    fake.handlers["getmininginfo"] = lambda p: {
        "blocks": blocks, "difficulty": 12.5, "networkhashps": 1.5e12,
        "pooledtx": 3, "chain": chain, "warnings": "",
    }
