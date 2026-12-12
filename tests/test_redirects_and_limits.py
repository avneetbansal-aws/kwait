import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from kwait import llm


def serve(handler):
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def stop(*servers):
    for s in servers:
        s.shutdown()
        s.server_close()


def make_target(seen):
    class Target(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            seen.append((self.path, self.headers.get("Authorization")))
            raw = b'{"ok": true}'
            self.send_response(200)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        do_POST = do_GET

    return Target


def make_redirector(location_for):
    class Redirect(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            # Read the request body first. A server that closes with unread data makes Windows reset the
            # connection, and the client can then see the reset instead of the redirect.
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            self.send_response(302)
            self.send_header("Location", location_for(self.path))
            self.send_header("Content-Length", "0")
            self.end_headers()

        do_POST = do_GET

    return Redirect


def test_redirect_to_another_host_does_not_forward_the_key():
    seen = []
    target = serve(make_target(seen))
    source = serve(make_redirector(lambda p: f"http://localhost:{target.server_address[1]}/stolen"))
    try:
        for method, body in (("GET", None), ("POST", {"a": 1})):
            status, _ = llm._request(method, f"http://127.0.0.1:{source.server_address[1]}/x", "SECRETKEY", body, 5)
            assert status == 302
    finally:
        stop(source, target)
    assert seen == []


def test_redirect_to_ftp_is_not_followed():
    source = serve(make_redirector(lambda p: "ftp://127.0.0.1:1/x"))
    try:
        status, _ = llm._request("GET", f"http://127.0.0.1:{source.server_address[1]}/x", "k", None, 5)
    finally:
        stop(source)
    assert status == 302


def test_redirect_within_the_same_origin_is_followed():
    seen = []
    holder = {}

    class Both(make_target(seen)):
        def do_GET(self):
            if self.path == "/old":
                self.send_response(302)
                self.send_header("Location", f"http://127.0.0.1:{holder['port']}/new")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            super().do_GET()

    server = serve(Both)
    holder["port"] = server.server_address[1]
    try:
        status, text = llm._request("GET", f"http://127.0.0.1:{holder['port']}/old", "key-12345", None, 5)
    finally:
        stop(server)
    assert status == 200 and "ok" in text
    assert seen == [("/new", "Bearer key-12345")]


def test_response_body_is_capped(monkeypatch):
    monkeypatch.setattr(llm, "MAX_BODY", 1000)

    class Big(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            raw = b"a" * 50000
            self.send_response(200)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            try:
                self.wfile.write(raw)
            except OSError:
                pass

    server = serve(Big)
    try:
        status, text = llm._request("GET", f"http://127.0.0.1:{server.server_address[1]}/", "", None, 5)
    finally:
        stop(server)
    assert status == 200 and len(text) == 1000
