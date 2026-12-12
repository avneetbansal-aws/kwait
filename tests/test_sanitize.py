"""Control characters in cluster text must not reach the terminal or the JSON result."""

import json

import pytest
from builders import NS, Cluster, custom_resource, deployment, event, pod, replicaset, waiting_pod

from kwait import cli

COLOUR = "\x1b[31mRED\x1b[0m"
TITLE = "\x1b]0;owned\x07"  # OSC sequence that sets the terminal title
NASTY = f"{COLOUR} text {TITLE}end\x08\x7f\x9b"


def assert_no_controls(text):
    bad = [c for c in text if ord(c) < 32 and c not in "\t\n" or 0x7F <= ord(c) <= 0x9F]
    assert not bad, repr(text)


def run_cli(capsys, cluster, extra=()):
    code = cli.main(
        ["deployment/web", "-n", NS, "--settle", "0", "--timeout", "1", "--interval", "0.1", "--fail-fast", *extra],
        kube=cluster.kube(),
    )
    out = capsys.readouterr()
    return code, out.out, out.err


def test_clean_keeps_tab_and_newline_and_drops_sequences():
    from kwait.sanitize import clean

    assert clean("a\tb\nc") == "a\tb\nc"
    assert clean(NASTY) == "RED text end"
    assert clean(COLOUR) == "RED"
    assert clean(TITLE + "x") == "x"
    assert_no_controls(clean(NASTY))


def policy_cluster():
    msg = f"Error creating: pods \"web-abc\" is forbidden: ValidatingAdmissionPolicy 'deny' denied request: {NASTY}"
    ev = [event("web-abc", "FailedCreate", msg, kind="ReplicaSet")]
    return Cluster(deployment(available=0, updated=0), rs=[replicaset()], events=ev)


def waiting_cluster():
    p = waiting_pod("web-abc-1", "CreateContainerConfigError", f"secret missing {NASTY}")
    return Cluster(deployment(available=0, updated=0), pods=[p], rs=[replicaset()])


def event_cluster():
    p = pod(
        "web-abc-1",
        ready=False,
        spec_extra={"containers": [{"name": "app", "readinessProbe": {"httpGet": {"path": "/healthz", "port": 8080}}}]},
    )
    ev = [event("web-abc-1", "Unhealthy", f"Readiness probe failed: {NASTY}")]
    return Cluster(deployment(available=0, updated=0), pods=[p], rs=[replicaset()], events=ev)


@pytest.mark.parametrize("make", [policy_cluster, waiting_cluster, event_cluster])
def test_printed_output_has_no_control_characters(capsys, make):
    _, out, err = run_cli(capsys, make())
    assert "Evidence:" in out
    assert_no_controls(out + err)
    assert "RED text end" in out or "RED text" in out


@pytest.mark.parametrize("make", [policy_cluster, waiting_cluster, event_cluster])
def test_json_result_has_no_control_characters(capsys, make):
    _, out, err = run_cli(capsys, make(), ["--json"])
    data = json.loads(out)
    assert data["causes"]
    assert_no_controls(json.dumps(data, ensure_ascii=False))
    assert_no_controls(err)
    assert "\\u001b" not in out and "\\u0007" not in out


def test_condition_message_on_a_custom_resource_is_cleaned(capsys):
    cr = custom_resource("False", "StorageProvisioning", f"waiting for volume {NASTY}")
    code = cli.main(
        ["database/db", "-n", NS, "--settle", "0", "--timeout", "1", "--interval", "0.1", "--fail-fast", "--json"],
        kube=Cluster(cr).kube(),
    )
    out = capsys.readouterr()
    data = json.loads(out.out)
    assert "RED text end" in data["causes"][0]["evidence"]
    assert_no_controls(out.out + out.err)
