"""Real readiness for OpenAI-compatible servers: wait for an actual completion, not just a Ready pod.

The ladder has three rungs. Each rung needs the one below it.
  1. connect     the server answers HTTP at all (any status)
  2. models      GET /v1/models returns 200 and lists a model
  3. completion  POST /v1/chat/completions returns a non-empty answer
"""

from __future__ import annotations

import http.client
import ipaddress
import json
import re
import socket
import subprocess  # nosec B404 # only used to start kubectl port-forward
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Optional
from urllib.parse import quote, quote_plus, urlparse

from .diagnose import Cause
from .kube import child_env
from .sanitize import clean

PROMPT = "Reply with the single word: ready"
LOADING_WORDS = re.compile(r"load|warm|not ready|starting|initializ|unavailable|busy", re.I)


@dataclass
class LlmConfig:
    url: str = ""  # base URL, with or without /v1
    service: str = ""  # svc/NAME:PORT, reached with kubectl port-forward
    model: str = ""  # empty means: use the first model the server lists
    api_key: str = ""  # read from the environment by the CLI, never printed
    api: str = "chat"  # chat or completions
    timeout: float = 60.0  # seconds allowed for one completion
    connect_timeout: float = 5.0  # seconds allowed for connect and /v1/models


@dataclass
class Rung:
    stage: str  # connect, models or completion
    ok: bool
    status: Optional[int] = None
    detail: str = ""
    seconds: float = 0.0
    model: str = ""
    sample: str = ""
    cause: Optional[Cause] = None


@dataclass
class LlmReport:
    base_url: str = ""
    model: str = ""
    reached: str = "none"  # highest rung that passed
    ready_at: Optional[float] = None  # when the Kubernetes resource became ready (seconds since start)
    completion_at: Optional[float] = None  # when the first completion succeeded
    attempts: int = 0
    sample: str = ""

    def as_dict(self) -> dict:
        gap = (
            None
            if self.ready_at is None or self.completion_at is None
            else round(self.completion_at - self.ready_at, 1)
        )
        return {
            "base_url": clean(self.base_url),
            "model": clean(self.model),
            "highest_rung_passed": self.reached,
            "kubernetes_ready_at_seconds": None if self.ready_at is None else round(self.ready_at, 1),
            "first_completion_at_seconds": None if self.completion_at is None else round(self.completion_at, 1),
            "gap_seconds": gap,
            "attempts": self.attempts,
            "completion_sample": clean(self.sample),
        }


def api_base(url: str) -> str:
    url = url.rstrip("/")
    return url if url.endswith("/v1") else url + "/v1"


MAX_BODY = 1024 * 1024  # bytes read from any response; the text is only parsed as JSON or clipped to 200 characters


def _origin(url: str) -> tuple:
    parts = urlparse(url)
    port = parts.port or {"http": 80, "https": 443}.get(parts.scheme)
    return (parts.scheme, (parts.hostname or "").lower(), port)


class _SameOriginRedirects(urllib.request.HTTPRedirectHandler):
    """Follow a redirect only within the same scheme, host and port, so the API key never leaves the endpoint."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if _origin(newurl) != _origin(req.full_url):
            return None  # the 3xx answer is returned to the caller as an HTTPError
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def is_loopback(host: str) -> bool:
    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def sends_key_in_clear(url: str, key: str) -> bool:
    """True when an API key would travel over plain http to a host that is not on this machine."""
    parsed = urlparse(url)
    return bool(key) and parsed.scheme.lower() == "http" and not is_loopback(parsed.hostname or "")


def _opener(url: str):
    host = urlparse(url).hostname or ""
    if is_loopback(host):
        return urllib.request.build_opener(urllib.request.ProxyHandler({}), _SameOriginRedirects)
    return urllib.request.build_opener(_SameOriginRedirects)


def _request(method: str, url: str, key: str, body: Optional[dict], timeout: float):
    """Return (status, text). Raises OSError-family errors for connection problems."""
    headers = {"Accept": "application/json"}
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    if key:
        headers["Authorization"] = "Bearer " + key
    if urlparse(url).scheme not in ("http", "https"):
        raise urllib.error.URLError(f"unsupported URL scheme in {url!r}; use http or https")
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with _opener(url).open(req, timeout=timeout) as resp:
            return resp.status, _redact(resp.read(MAX_BODY).decode("utf-8", "replace"), key)
    except urllib.error.HTTPError as exc:
        return exc.code, _redact(exc.read(MAX_BODY).decode("utf-8", "replace"), key)
    except http.client.HTTPException:
        raise urllib.error.URLError(
            "the server did not answer with HTTP; check that the URL scheme (http or https) and the port are right"
        )


MIN_SUBSTRING_KEY = 8


def _forms(key: str) -> list:
    """The key as sent, JSON-escaped and URL-encoded (percent and plus forms), longest first."""
    forms = {key, json.dumps(key)[1:-1], quote(key, safe=""), quote_plus(key)}
    return sorted(forms, key=len, reverse=True)


def _redact(text: str, key: str) -> str:
    """A server may echo the request or the Authorization header in an error body. The key never leaves here.

    Matching is exact. A key shorter than MIN_SUBSTRING_KEY characters is replaced only where it stands alone as a
    whole token, so that it is not cut out of ordinary words.
    """
    if not key:
        return text
    for form in _forms(key):
        if len(key) >= MIN_SUBSTRING_KEY:
            text = text.replace(form, "[redacted]")
        else:
            text = re.sub(rf"(?<!\w){re.escape(form)}(?!\w)", "[redacted]", text)
    return text


def _error_message(text: str, key: str = "") -> str:
    return clean(_redact(_error_text(text), key))


def _error_text(text: str) -> str:
    try:
        data = json.loads(text)
    except ValueError:
        return " ".join(text.split())[:200]
    err = data.get("error") if isinstance(data, dict) else None
    if isinstance(err, dict):
        return " ".join(str(err.get("message", err)).split())[:200]
    if isinstance(err, str):
        return err[:200]
    if isinstance(data, dict) and data.get("detail"):
        return str(data["detail"])[:200]
    return " ".join(text.split())[:200]


def _net_failure(exc: Exception, timeout: float, key: str = "") -> str:
    reason = getattr(exc, "reason", exc)
    if isinstance(reason, (socket.timeout, TimeoutError)):
        return f"no answer within {timeout:g}s"
    if isinstance(reason, ConnectionRefusedError):
        return "connection refused"
    if isinstance(reason, ConnectionResetError):
        return "connection reset by the server"
    return clean(_redact(str(reason), key))[:200]


def probe(cfg: LlmConfig, base: str) -> Rung:
    """Climb the ladder once and return the first rung that fails, or the completion rung if all pass."""
    started = time.monotonic()
    # Rung 1 and 2: GET /v1/models. Any HTTP answer proves the connection works.
    try:
        status, text = _request("GET", base + "/models", cfg.api_key, None, cfg.connect_timeout)
    except (urllib.error.URLError, OSError) as exc:
        why = _net_failure(exc, cfg.connect_timeout, cfg.api_key)
        return Rung(
            "connect",
            False,
            None,
            why,
            time.monotonic() - started,
            cause=Cause("llm-unreachable", "The LLM endpoint does not answer", f"GET {base}/models: {why}"),
        )
    if status in (401, 403):
        return Rung(
            "models",
            False,
            status,
            _error_message(text, cfg.api_key),
            time.monotonic() - started,
            cause=Cause(
                "llm-auth",
                "The LLM endpoint rejected the API key",
                f"GET {base}/models returned HTTP {status}: {_error_message(text, cfg.api_key)}. Set --api-key-env to the name of the variable that holds the key.",
            ),
        )
    if status != 200:
        msg = _error_message(text, cfg.api_key)
        code = "llm-loading" if status == 503 or LOADING_WORDS.search(msg) else "llm-error"
        title = (
            "The server is up but says it is not ready (model still loading)"
            if code == "llm-loading"
            else "The LLM endpoint returned an error for /v1/models"
        )
        return Rung(
            "models",
            False,
            status,
            msg,
            time.monotonic() - started,
            cause=Cause(code, title, f"GET {base}/models returned HTTP {status}: {msg}"),
        )
    try:
        data = json.loads(text).get("data")
        data = data if isinstance(data, list) else []
        listed = [m["id"] for m in data if isinstance(m, dict) and isinstance(m.get("id"), str) and m["id"]]
    except (ValueError, AttributeError):
        listed = []
    if not listed:
        return Rung(
            "models",
            False,
            status,
            "no models listed",
            time.monotonic() - started,
            cause=Cause(
                "llm-model-missing",
                "The server lists no models",
                f"GET {base}/models returned HTTP 200 with an empty model list. The model may still be loading or not pulled yet.",
            ),
        )
    model = cfg.model or listed[0]
    if cfg.model and cfg.model not in listed:
        shown = ", ".join(listed[:5]) + (" ..." if len(listed) > 5 else "")
        return Rung(
            "models",
            False,
            status,
            "model not listed",
            time.monotonic() - started,
            model=model,
            cause=Cause(
                "llm-model-missing",
                f'The server does not list the model "{cfg.model}"',
                f"GET {base}/models lists: {shown}",
            ),
        )

    # Rung 3: a real completion.
    if cfg.api == "completions":
        path, body = "/completions", {"model": model, "prompt": PROMPT, "max_tokens": 8, "temperature": 0}
    else:
        path, body = (
            "/chat/completions",
            {
                "model": model,
                "messages": [{"role": "user", "content": PROMPT}],
                "max_tokens": 8,
                "temperature": 0,
                "stream": False,
            },
        )
    t0 = time.monotonic()
    try:
        status, text = _request("POST", base + path, cfg.api_key, body, cfg.timeout)
    except (urllib.error.URLError, OSError) as exc:
        why = _net_failure(exc, cfg.timeout, cfg.api_key)
        slow = why.startswith("no answer")
        return Rung(
            "completion",
            False,
            None,
            why,
            time.monotonic() - t0,
            model=model,
            cause=Cause(
                "llm-slow" if slow else "llm-unreachable",
                "The model is listed but the first completion is very slow or hangs"
                if slow
                else "The connection broke during the completion",
                f"POST {base}{path}: {why}. A first request can take long while kernels compile or caches warm up. Raise --llm-timeout to see whether it finishes.",
            ),
        )
    seconds = time.monotonic() - t0
    if status != 200:
        msg = _error_message(text, cfg.api_key)
        if status in (401, 403):
            cause = Cause(
                "llm-auth", "The LLM endpoint rejected the API key", f"POST {base}{path} returned HTTP {status}: {msg}"
            )
        elif status == 404 or "not found" in msg.lower() and "model" in msg.lower():
            cause = Cause(
                "llm-model-missing",
                f'The server has no model "{model}" to answer with',
                f"POST {base}{path} returned HTTP {status}: {msg}",
            )
        elif status == 503 or LOADING_WORDS.search(msg):
            cause = Cause(
                "llm-loading",
                "The model is listed but the server cannot complete yet",
                f"POST {base}{path} returned HTTP {status}: {msg}",
            )
        else:
            cause = Cause(
                "llm-error", "The completion request failed", f"POST {base}{path} returned HTTP {status}: {msg}"
            )
        return Rung("completion", False, status, msg, seconds, model=model, cause=cause)
    try:
        data = json.loads(text)
        choice = data["choices"][0]
        message = choice.get("message") or {}
        answer = (
            message.get("content")
            or choice.get("text")
            or message.get("reasoning_content")
            or message.get("reasoning")
            or ""
        )
    except (ValueError, KeyError, IndexError, TypeError, AttributeError):
        answer = ""
    if not str(answer).strip():
        return Rung(
            "completion",
            False,
            status,
            "empty answer",
            seconds,
            model=model,
            cause=Cause(
                "llm-empty",
                "The server answered HTTP 200 but the completion is empty",
                f"POST {base}{path} returned no text in choices[0] ({_error_message(text, cfg.api_key)[:120]})",
            ),
        )
    return Rung(
        "completion",
        True,
        status,
        "ok",
        seconds,
        model=model,
        sample=clean(_redact(" ".join(str(answer).split())[:80], cfg.api_key)),
    )


class PortForward:
    """Keeps `kubectl port-forward` running for a Service. It only opens a local tunnel."""

    def __init__(self, service: str, namespace: str, context: Optional[str] = None):
        name, _, port = service.partition(":")
        self.target = name if "/" in name else "svc/" + name
        self.port = port or "80"
        self.namespace, self.context = namespace, context
        self.proc: Optional[subprocess.Popen] = None
        self.local = 0
        self.started = 0.0

    def url(self) -> str:
        return f"http://127.0.0.1:{self.local}"

    def start(self) -> None:
        self.stop()
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.local = s.getsockname()[1]
        argv = (
            ["kubectl"]
            + (["--context", self.context] if self.context else [])
            + ["-n", self.namespace, "port-forward", self.target, f"{self.local}:{self.port}", "--address", "127.0.0.1"]
        )
        self.proc = subprocess.Popen(argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=child_env())  # nosec B603 # argument list, no shell
        self.started = time.monotonic()
        time.sleep(1.0)

    def ensure(self, restart_after: float = 15.0, force: bool = False) -> None:
        dead = self.proc is None or self.proc.poll() is not None
        if dead or (force and time.monotonic() - self.started > restart_after):
            self.start()

    def stop(self) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        self.proc = None
