"""Invisible characters, non-UTF-8 consoles and locales, and unusual LLM server replies (issues #12, #16, #19, #28)."""

import io
import json
import socket
import sys
import threading

import pytest
from builders import NS, Cluster, deployment, event, replicaset

from kwait import cli
from kwait.kube import Kube, KubectlError, _subprocess_runner
from kwait.llm import LlmConfig, api_base, probe
from kwait.sanitize import clean

INVISIBLE = "\u200b\u200c\u200d\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2060\u2066\u2067\u2068\u2069\ufeff\u061c"


def test_clean_removes_bidi_and_zero_width_characters():
    assert clean(f"a{INVISIBLE}b") == "ab"
    assert clean("evil \u202etxt.exe") == "evil txt.exe"
    assert clean("caf\u00e9 \u2192 \u041d") == "caf\u00e9 \u2192 \u041d"


def invisible_cluster():
    msg = f"denied \u202e{INVISIBLE}request"
    return Cluster(
        deployment(available=0, updated=0),
        rs=[replicaset()],
        events=[event("web-abc", "FailedCreate", msg, kind="ReplicaSet")],
    )


def run_cli(capsys, extra=()):
    argv = ["deployment/web", "-n", NS, "--settle", "0", "--timeout", "1", "--interval", "0.1", "--fail-fast", *extra]
    cli.main(argv, kube=invisible_cluster().kube())
    out = capsys.readouterr()
    return out.out, out.err


def test_printed_output_and_json_have_no_invisible_characters(capsys):
    out, err = run_cli(capsys)
    assert "denied request" in out
    assert not [c for c in out + err if c in INVISIBLE]
    out, err = run_cli(capsys, ["--json"])
    assert not [c for c in out + err if c in INVISIBLE]
    assert "\\u202e" not in out and "\\u200b" not in out
    json.loads(out).get("causes")


def test_step_summary_has_no_invisible_characters(capsys, tmp_path, monkeypatch):
    path = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(path))
    run_cli(capsys)
    text = path.read_text(encoding="utf-8")
    assert "denied request" in text
    assert not [c for c in text if c in INVISIBLE]


def test_no_printed_line_starts_with_a_workflow_command(capsys):
    out, err = run_cli(capsys)
    assert not [line for line in (out + err).splitlines() if line.startswith("::")]


def test_runner_decodes_utf8_whatever_the_locale():
    code = 'import sys; sys.stdout.buffer.write(b\'{"a": "\\xd0\\x9d \\xe2\\x86\\x92 \\xff"}\')'
    rc, out, _ = _subprocess_runner([sys.executable, "-c", code])
    assert rc == 0
    assert "\u041d \u2192 \ufffd" in out


def test_kube_get_turns_missing_output_into_kubectl_error():
    kube = Kube(runner=lambda argv: (0, None, ""))
    with pytest.raises(KubectlError):
        kube.get("deployment", "web")


def test_printing_does_not_raise_on_a_cp1252_stdout(monkeypatch):
    raw = io.BytesIO()
    stream = io.TextIOWrapper(raw, encoding="cp1252", errors="strict")
    monkeypatch.setattr(sys, "stdout", stream)
    monkeypatch.setattr(sys, "stderr", stream)
    cli._safe_streams()
    print("result \u2192 \u041d", file=sys.stdout, flush=True)
    assert raw.getvalue().startswith(b"result ")


def serve_once(reply: bytes):
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(5)

    def loop():
        while True:
            try:
                conn, _ = srv.accept()
            except OSError:
                return
            conn.recv(4096)
            conn.sendall(reply)
            conn.close()

    threading.Thread(target=loop, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.getsockname()[1]}"


def probe_url(url):
    return probe(LlmConfig(url=url, timeout=2, connect_timeout=2), api_base(url))


def test_probe_reports_a_server_that_does_not_speak_http():
    srv, url = serve_once(b"\x16\x03\x01 this is not http\r\n")
    try:
        r = probe_url(url)
    finally:
        srv.close()
    assert not r.ok and r.stage == "connect"
    assert "HTTP" in r.detail and r.cause.code == "llm-unreachable"


@pytest.mark.parametrize("body", [b'{"data": null}', b'{"data": {"id": "x"}}', b'{"data": [{"id": 5}, {"id": null}]}'])
def test_probe_treats_a_bad_model_list_as_empty(body):
    reply = b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: %d\r\n\r\n" % len(body) + body
    srv, url = serve_once(reply)
    try:
        r = probe_url(url)
    finally:
        srv.close()
    assert not r.ok and r.stage == "models" and r.cause.code == "llm-model-missing"


def test_llm_url_without_a_scheme_exits_3_at_once(capsys):
    code = cli.main(["deployment/web", "-n", NS, "--llm-url", "localhost:8000"], kube=Cluster(deployment()).kube())
    assert code == 3
    assert "http://" in capsys.readouterr().err
