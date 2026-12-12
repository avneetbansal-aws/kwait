"""A small OpenAI-compatible HTTP server on a real socket, with switchable behaviour.

It exists to test the LLM readiness ladder without a GPU. It is a simulator, not a real model server.
/health always answers 200, like the health route of several real servers.
"""

from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class FakeLlm:
    def __init__(
        self,
        models=("tiny-model",),
        models_status=200,
        fail_models=0,
        fail_completions=0,
        completion_status=503,
        completion_message="Model is loading",
        answer="ready",
        delay=0.0,
        require_key="",
        echo_request=False,
    ):
        self.models, self.models_status = list(models), models_status
        self.fail_models, self.fail_completions = fail_models, fail_completions
        self.completion_status, self.completion_message = completion_status, completion_message
        self.answer, self.delay, self.require_key = answer, delay, require_key
        self.echo_request = echo_request  # error bodies repeat the request headers, as some servers and proxies do
        self.model_calls = self.completion_calls = 0
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, status, body):
                if outer.echo_request and status >= 400:
                    body = {
                        "error": {
                            "message": f"Authorization: {self.headers.get('Authorization')} | {body['error']['message']}"
                        }
                    }
                raw = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def _authorized(self):
                if outer.require_key and self.headers.get("Authorization") != "Bearer " + outer.require_key:
                    self._send(401, {"error": {"message": "Invalid API key"}})
                    return False
                return True

            def do_GET(self):
                if self.path == "/health":
                    return self._send(200, {})
                if self.path == "/v1/models":
                    if not self._authorized():
                        return
                    outer.model_calls += 1
                    if outer.model_calls <= outer.fail_models:
                        return self._send(503, {"error": {"message": "Server is starting"}})
                    return self._send(
                        outer.models_status, {"object": "list", "data": [{"id": m} for m in outer.models]}
                    )
                self._send(404, {"error": {"message": "not found"}})

            def do_POST(self):
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length) or b"{}")
                if not self._authorized():
                    return
                outer.completion_calls += 1
                if outer.delay:
                    time.sleep(outer.delay)
                if body.get("model") not in outer.models:
                    return self._send(404, {"error": {"message": f"The model `{body.get('model')}` does not exist."}})
                if outer.completion_calls <= outer.fail_completions:
                    return self._send(outer.completion_status, {"error": {"message": outer.completion_message}})
                if self.path.endswith("/chat/completions"):
                    return self._send(200, {"choices": [{"message": {"role": "assistant", "content": outer.answer}}]})
                if self.path.endswith("/completions"):
                    return self._send(200, {"choices": [{"text": outer.answer}]})
                self._send(404, {"error": {"message": "not found"}})

        class Quiet(ThreadingHTTPServer):
            def handle_error(self, request, client_address):
                pass

        self.server = Quiet(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()
