import json
import socket

import pytest
from builders import NS, Cluster, FakeClock, deployment
from fake_llm import FakeLlm

from kwait import cli
from kwait.llm import LlmConfig, api_base, probe
from kwait.waiter import EXIT_FAILED, EXIT_TIMEOUT, wait


def cfg(url, **kw):
    kw.setdefault("timeout", 5)
    kw.setdefault("connect_timeout", 2)
    return LlmConfig(url=url, **kw)


def rung(server, **kw):
    return probe(cfg(server.url, **kw), api_base(server.url))


def test_api_base_adds_v1_once():
    assert api_base("http://h:8000") == "http://h:8000/v1"
    assert api_base("http://h:8000/") == "http://h:8000/v1"
    assert api_base("http://h:8000/v1") == "http://h:8000/v1"


def test_healthy_server_passes_all_rungs():
    with FakeLlm() as s:
        r = rung(s)
    assert r.ok and r.stage == "completion" and r.model == "tiny-model" and r.sample == "ready"


def test_completions_api():
    with FakeLlm() as s:
        assert rung(s, api="completions").ok


def test_models_listed_but_completion_not_ready():
    with FakeLlm(fail_completions=99) as s:
        r = rung(s)
    assert not r.ok and r.stage == "completion"
    assert r.cause.code == "llm-loading" and "503" in r.cause.evidence and "Model is loading" in r.cause.evidence


def test_models_endpoint_loading():
    with FakeLlm(fail_models=99) as s:
        r = rung(s)
    assert r.stage == "models" and r.cause.code == "llm-loading"


def test_empty_model_list():
    with FakeLlm(models=()) as s:
        r = rung(s)
    assert r.cause.code == "llm-model-missing" and "empty model list" in r.cause.evidence


def test_requested_model_not_listed_names_what_is_available():
    with FakeLlm(models=("a", "b")) as s:
        r = rung(s, model="c")
    assert r.cause.code == "llm-model-missing" and "a, b" in r.cause.evidence


def test_missing_api_key_is_reported_and_correct_key_works():
    with FakeLlm(require_key="s3cret") as s:
        bad = rung(s)
        good = rung(s, api_key="s3cret")
    assert bad.cause.code == "llm-auth" and "--api-key-env" in bad.cause.evidence
    assert good.ok


def test_empty_completion():
    with FakeLlm(answer="") as s:
        r = rung(s)
    assert r.cause.code == "llm-empty"


def test_slow_first_completion():
    with FakeLlm(delay=1.5) as s:
        r = rung(s, timeout=0.3)
    assert r.cause.code == "llm-slow" and "--llm-timeout" in r.cause.evidence


def test_server_error_is_reported_with_status_and_message():
    with FakeLlm(
        fail_completions=99, completion_status=500, completion_message="CUDA error: illegal memory access"
    ) as s:
        r = rung(s)
    assert r.cause.code == "llm-error" and "CUDA error" in r.cause.evidence


def test_connection_refused():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    r = probe(cfg(f"http://127.0.0.1:{port}"), api_base(f"http://127.0.0.1:{port}"))
    assert (
        r.stage == "connect" and r.cause.code == "llm-unreachable"
    )  # Windows reports a closed port as a timeout, Linux as a refusal


def test_non_http_scheme_is_refused_without_opening_it(tmp_path):
    secret = tmp_path / "models"
    secret.write_text("{}")
    url = secret.as_uri()
    r = probe(cfg(url), api_base(url))
    assert r.stage == "connect" and not r.ok and "unsupported URL scheme" in r.cause.evidence


# ---- inside the wait loop


def run(server, resource_ready=True, timeout=120, **kw):
    clock = FakeClock()
    lines = []
    cluster = Cluster(deployment())
    result = wait(
        cluster.kube(),
        "deployment/web",
        NS,
        timeout=timeout,
        interval=2,
        stall=kw.pop("stall", 10),
        progress=lines.append,
        report=lambda t: lines.append(t),
        clock=clock,
        sleep=clock.sleep,
        settle=kw.pop("settle", 0),
        llm=cfg(server.url, **kw.pop("llm", {})),
        **kw,
    )
    return result, lines


def test_pod_ready_but_completion_fails_until_warm():
    with FakeLlm(fail_completions=3) as s:
        result, lines = run(s)
    assert result.outcome == "ready"
    assert result.llm.attempts == 4 and result.llm.reached == "completion"
    assert result.llm.completion_at > result.llm.ready_at
    assert any("LLM completion failing" in line for line in lines)


def test_pod_ready_and_completion_never_works_times_out_with_cause():
    with FakeLlm(fail_completions=10**6) as s:
        result, lines = run(s, timeout=20)
    assert result.exit_code == EXIT_TIMEOUT
    assert result.causes[0].code == "llm-loading"
    assert result.llm.reached == "models"
    assert any(line.startswith("No change") for line in lines)


def test_fail_fast_stops_on_bad_api_key():
    with FakeLlm(require_key="k") as s:
        result, _ = run(s, fail_fast=True, timeout=60)
    assert result.exit_code == EXIT_FAILED and result.causes[0].code == "llm-auth"


def test_llm_is_not_probed_before_the_resource_is_ready():
    with FakeLlm() as s:
        clock = FakeClock()
        steps = [deployment(available=0)] * 3 + [deployment()]
        cluster = Cluster(steps)
        result = wait(
            cluster.kube(),
            "deployment/web",
            NS,
            timeout=60,
            interval=2,
            stall=30,
            clock=clock,
            sleep=clock.sleep,
            llm=cfg(s.url),
            settle=0,
        )
        assert result.outcome == "ready" and s.model_calls == 1
        assert result.llm.ready_at >= 6


def test_without_llm_options_nothing_changes():
    clock = FakeClock()
    result = wait(Cluster(deployment()).kube(), "deployment/web", NS, clock=clock, sleep=clock.sleep)
    assert result.llm is None and "llm" not in result.as_dict()


# ---- command line


def test_cli_json_includes_llm_block(capsys, monkeypatch):
    with FakeLlm() as s:
        code = cli.main(
            ["deployment/web", "-n", NS, "--json", "--settle", "0", "--llm-url", s.url],
            kube=Cluster(deployment()).kube(),
        )
    data = json.loads(capsys.readouterr().out)
    assert code == 0
    assert data["llm"]["highest_rung_passed"] == "completion" and data["llm"]["model"] == "tiny-model"
    assert data["llm"]["gap_seconds"] is not None


def test_cli_reads_api_key_from_environment_and_never_prints_it(capsys, monkeypatch):
    monkeypatch.setenv("MY_KEY", "s3cret-value")
    with FakeLlm(require_key="s3cret-value") as s:
        code = cli.main(
            ["deployment/web", "-n", NS, "--settle", "0", "--llm-url", s.url, "--api-key-env", "MY_KEY"],
            kube=Cluster(deployment()).kube(),
        )
    out = capsys.readouterr()
    assert code == 0 and "s3cret-value" not in out.out + out.err


def test_cli_missing_key_variable_is_an_error(capsys, monkeypatch):
    monkeypatch.delenv("NOPE", raising=False)
    assert (
        cli.main(
            ["deployment/web", "--llm-url", "http://x", "--api-key-env", "NOPE"], kube=Cluster(deployment()).kube()
        )
        == 3
    )


def test_cli_rejects_both_url_and_service():
    assert (
        cli.main(
            ["deployment/web", "--llm-url", "http://x", "--llm-service", "svc/a:80"], kube=Cluster(deployment()).kube()
        )
        == 3
    )
