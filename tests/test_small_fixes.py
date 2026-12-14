"""v0.2.0 small fixes: short image-pull evidence, the job summary, and the v0.1.4 carry-overs."""

import json
from urllib.parse import quote, quote_plus

import pytest
from builders import NS, Cluster, deployment, waiting_pod
from fake_llm import FakeLlm
from test_llm_key import KEY as SERVICE_KEY

from kwait import cli
from kwait.diagnose import diagnose
from kwait.llm import PortForward, _redact

# Messages as a kubelet with containerd or Docker reports them.
PULL_CASES = [
    (
        "ErrImagePull",
        'rpc error: code = NotFound desc = failed to pull and unpack image "docker.io/library/web:nope": failed to '
        'resolve reference "docker.io/library/web:nope": docker.io/library/web:nope: not found',
        "not found",
    ),
    (
        "ErrImagePull",
        'rpc error: code = Unknown desc = failed to pull and unpack image "ghcr.io/acme/web:1": failed to resolve '
        'reference "ghcr.io/acme/web:1": failed to authorize: failed to fetch anonymous token: unexpected status '
        "from GET request to https://ghcr.io/token: 401 Unauthorized",
        "unauthorized",
    ),
    (
        "ErrImagePull",
        "Error response from daemon: pull access denied for acme/web, repository does not exist or may require "
        '"docker login": denied: requested access to the resource is denied',
        "unauthorized",
    ),
    (
        "ErrImagePull",
        "Error response from daemon: manifest for acme/web:nope not found: manifest unknown: manifest unknown",
        "manifest unknown",
    ),
    (
        "ErrImagePull",
        'rpc error: code = Unknown desc = failed to pull and unpack image "docker.io/acme/web:1": failed to copy: '
        "httpReadSeeker: failed open: unexpected status code https://registry-1.docker.io/v2/acme/web/manifests/"
        "sha256:abc: 429 Too Many Requests - Server message: toomanyrequests: You have reached your pull rate limit.",
        "pull rate limit",
    ),
    ("ImagePullBackOff", 'Back-off pulling image "docker.io/library/web:nope"', "pull failed, kubelet is backing off"),
    ("InvalidImageName", 'Failed to apply default image tag "web::1": invalid reference format', "invalid image name"),
]


@pytest.mark.parametrize("reason,message,short", PULL_CASES)
def test_image_pull_evidence_is_short_and_detail_keeps_the_kubelet_text(reason, message, short):
    pods = [waiting_pod("web-1", reason, message, image="web:nope")]
    causes = diagnose(Cluster(deployment(), pods=pods).kube(), deployment(available=0), NS)
    cause = causes[0]
    assert cause.code == "image-pull"
    assert cause.evidence == f'container "{waiting_name(pods)}" image "web:nope": {short}'
    assert cause.as_dict()["detail"] == message[:1000]


def waiting_name(pods):
    return pods[0]["status"]["containerStatuses"][0]["name"]


def test_other_causes_have_no_detail_key():
    pods = [waiting_pod("web-1", "ErrImagePull", "not found", image="web:1")]
    assert "detail" in diagnose(Cluster(deployment(), pods=pods).kube(), deployment(available=0), NS)[0].as_dict()
    from kwait.diagnose import Cause

    assert "detail" not in Cause("x", "t", "e").as_dict()


# ---- GITHUB_STEP_SUMMARY


def summary_run(tmp_path, monkeypatch, cluster, *extra, key=None):
    path = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(path))
    args = ["deployment/web", "-n", NS, "--settle", "0", "--timeout", "1", "--interval", "0.2", "--stall", "0", *extra]
    code = cli.main(args, kube=cluster.kube())
    return code, (path.read_text(encoding="utf-8") if path.exists() else "")


def test_summary_for_a_failed_wait_has_outcome_cause_and_evidence(tmp_path, monkeypatch):
    pods = [waiting_pod("web-1", "ErrImagePull", "manifest unknown", image="web:nope")]
    code, text = summary_run(tmp_path, monkeypatch, Cluster(deployment(available=0), pods=pods), "--fail-fast")
    assert code == 1
    assert "failed" in text and "The container image cannot be pulled" in text
    assert 'container "app" image "web:nope": manifest unknown' in text


def test_summary_for_a_ready_resource_and_appends(tmp_path, monkeypatch):
    path = tmp_path / "summary.md"
    path.write_text("earlier step\n", encoding="utf-8")
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(path))
    assert cli.main(["deployment/web", "-n", NS, "--settle", "0"], kube=Cluster(deployment()).kube()) == 0
    text = path.read_text(encoding="utf-8")
    assert text.startswith("earlier step\n") and "is ready" in text


def test_summary_not_written_when_variable_is_unset(tmp_path, monkeypatch):
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    assert cli.main(["deployment/web", "-n", NS, "--settle", "0"], kube=Cluster(deployment()).kube()) == 0
    assert list(tmp_path.iterdir()) == []


def test_summary_cleans_control_characters_and_markdown(tmp_path, monkeypatch):
    msg = "bad\x1b]0;owned\x07 <img src=x> `tick` \x1b[31mred\x1b[0m"
    pods = [waiting_pod("web-1", "CreateContainerConfigError", msg, image="web:1")]
    code, text = summary_run(tmp_path, monkeypatch, Cluster(deployment(available=0), pods=pods), "--fail-fast")
    assert "\x1b" not in text and "\x07" not in text and "owned" not in text
    assert "`tick`" not in text.split("Evidence:")[1].split("\n")[0][1:-1]
    assert "<img src=x>" in text and "`" in text  # inside inline code, so it is shown, not rendered


def test_summary_never_contains_the_api_key(tmp_path, monkeypatch):
    key = "sk-summary-0123456789"
    monkeypatch.setenv("MY_KEY", key)
    with FakeLlm(require_key="other", echo_request=True) as s:
        code, text = summary_run(
            tmp_path, monkeypatch, Cluster(deployment()), "--llm-url", s.url, "--api-key-env", "MY_KEY", "--fail-fast"
        )
    assert code == 1 and "llm" in text.lower() and key not in text


def test_summary_write_failure_does_not_change_the_exit_code(tmp_path, monkeypatch):
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(tmp_path / "no-such-dir" / "s.md"))
    assert cli.main(["deployment/web", "-n", NS, "--settle", "0"], kube=Cluster(deployment()).kube()) == 0


# ---- carry-overs from v0.1.4


def test_llm_service_with_api_key_env_is_not_refused(capsys, monkeypatch):
    # --llm-service reaches the server through a loopback port-forward, so the key is allowed.
    monkeypatch.setenv("MY_KEY", SERVICE_KEY)
    with FakeLlm(require_key=SERVICE_KEY) as s:
        monkeypatch.setattr(PortForward, "start", lambda self: None)
        monkeypatch.setattr(PortForward, "ensure", lambda self, *a, **k: None)
        monkeypatch.setattr(PortForward, "stop", lambda self: None)
        monkeypatch.setattr(PortForward, "url", lambda self: s.url)
        code = cli.main(
            ["deployment/web", "-n", NS, "--settle", "0", "--llm-service", "svc/llm:8000", "--api-key-env", "MY_KEY"],
            kube=Cluster(deployment()).kube(),
        )
    out = capsys.readouterr()
    assert code == 0
    assert "plain http" not in out.err and SERVICE_KEY not in out.out + out.err


KEY = "sk-a b/c+d=e&f?0123"


def test_redact_removes_percent_and_plus_encoded_forms():
    for form in (KEY, quote(KEY, safe=""), quote_plus(KEY)):
        assert "[redacted]" in _redact(f"GET /v1/models?api_key={form} failed", KEY)
        assert form not in _redact(f"GET /v1/models?api_key={form} failed", KEY)


def test_redact_json_escaped_form_still_works():
    odd = 'sk-"quoted\\slash-12345'
    assert "quoted" not in _redact(json.dumps({"auth": odd}), odd)


def test_short_key_is_redacted_only_as_a_whole_token():
    assert _redact("token abc12 was bad", "abc12") == "token [redacted] was bad"
    assert _redact("abc123 and xabc12", "abc12") == "abc123 and xabc12"
    assert _redact("a long sk-0123456789 inside", "0123456789") == "a long sk-[redacted] inside"
