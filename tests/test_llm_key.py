"""The API key is sent only where it is safe to send it, and it is never printed or stored."""

import json

import pytest
from builders import NS, Cluster, deployment
from fake_llm import FakeLlm

from kwait import cli

KEY = "sk-test-0123456789abcdef"


def run(capsys, monkeypatch, url, *extra):
    monkeypatch.setenv("MY_KEY", KEY)
    code = cli.main(
        ["deployment/web", "-n", NS, "--settle", "0", "--llm-url", url, "--api-key-env", "MY_KEY", *extra],
        kube=Cluster(deployment()).kube(),
    )
    out = capsys.readouterr()
    return code, out.out, out.err


@pytest.mark.parametrize(
    "url",
    ["http://llm.example.com:8000", "http://10.0.0.5/v1", "HTTP://203.0.113.7", "http://[2001:db8::1]:80"],
)
def test_plain_http_with_key_to_a_remote_host_is_refused(capsys, monkeypatch, url):
    code, out, err = run(capsys, monkeypatch, url, "--timeout", "1", "--interval", "0.2")
    assert code == 3
    assert "plain http" in err and KEY not in out + err


@pytest.mark.parametrize(
    "url",
    ["http://127.0.0.1:8000", "http://127.9.9.9", "http://localhost:8000", "http://LOCALHOST", "http://[::1]:8000"],
)
def test_loopback_http_is_allowed_with_key(url):
    from kwait.llm import sends_key_in_clear

    assert sends_key_in_clear(url, KEY) is False


def test_https_and_no_key_are_allowed():
    from kwait.llm import sends_key_in_clear

    assert sends_key_in_clear("https://llm.example.com", KEY) is False
    assert sends_key_in_clear("http://llm.example.com", "") is False


def test_is_loopback():
    from kwait.llm import is_loopback

    assert is_loopback("127.1.2.3") and is_loopback("::1") and is_loopback("localhost")
    assert not is_loopback("128.0.0.1") and not is_loopback("example.com") and not is_loopback("")


def test_loopback_server_with_key_still_works(capsys, monkeypatch):
    with FakeLlm(require_key=KEY) as s:
        code, out, err = run(capsys, monkeypatch, s.url)
    assert code == 0 and KEY not in out + err


def test_key_not_in_json_progress_or_errors_when_server_echoes_headers(capsys, monkeypatch):
    # The server rejects the key and repeats the Authorization header in the error body.
    with FakeLlm(require_key="another-key", echo_request=True) as s:
        code, out, err = run(capsys, monkeypatch, s.url, "--json", "--fail-fast", "--timeout", "5", "--interval", "0.2")
    assert code == 1
    data = json.loads(out)
    assert data["causes"][0]["code"] == "llm-auth"
    assert KEY not in out and KEY not in err
    assert "[redacted]" in out


def test_key_not_in_output_when_completion_error_echoes_headers(capsys, monkeypatch):
    with FakeLlm(fail_completions=100, completion_status=500, completion_message="boom", echo_request=True) as s:
        code, out, err = run(capsys, monkeypatch, s.url, "--timeout", "1", "--interval", "0.2", "--stall", "0")
    assert code == 2
    assert "boom" in out and KEY not in out + err


def test_key_not_in_progress_text_on_connection_error(capsys, monkeypatch):
    code, out, err = run(capsys, monkeypatch, "http://127.0.0.1:9", "--timeout", "1", "--interval", "0.2")
    assert code == 2 and KEY not in out + err


def test_key_with_quote_and_backslash_is_redacted_in_a_json_error_body(capsys, monkeypatch):
    odd = 'sk-"quoted\\slash'
    monkeypatch.setenv("MY_KEY", odd)
    with FakeLlm(require_key="another-key", echo_request=True) as s:
        code = cli.main(
            ["deployment/web", "-n", NS, "--settle", "0", "--llm-url", s.url, "--api-key-env", "MY_KEY"]
            + ["--json", "--fail-fast", "--timeout", "5", "--interval", "0.2"],
            kube=Cluster(deployment()).kube(),
        )
    out = capsys.readouterr()
    assert code == 1
    assert "quoted" not in out.out + out.err
    assert "[redacted]" in out.out
