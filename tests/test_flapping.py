"""Flapping readiness: the resource is available for a few seconds, then not, and never stays ready."""

from builders import deployment
from test_v012 import Sequence, run, running_pod

from kwait.waiter import EXIT_TIMEOUT


def flapping_frames():
    up = (deployment(replicas=1, updated=1, total=1, available=1), [running_pod("web-1", 0)])
    down = (deployment(replicas=1, updated=1, total=1, available=0), [running_pod("web-1", 0, ready=False)])
    return [up, up, down] * 30


def test_flapping_readiness_reports_probe_failing_at_timeout():
    result = run(Sequence(flapping_frames()), timeout=90)
    assert result.exit_code == EXIT_TIMEOUT
    assert result.causes
    assert result.causes[0].code == "probe-failing"
    assert "went from ready to not ready" in result.causes[0].evidence


def test_single_ready_period_adds_no_flap_cause():
    up = (deployment(replicas=1, updated=1, total=1, available=1), [running_pod("web-1", 0)])
    down = (deployment(replicas=1, updated=1, total=1, available=0), [running_pod("web-1", 0, ready=False)])
    result = run(Sequence([down] * 3 + [up, up, down] + [down] * 60), timeout=60)
    assert result.exit_code == EXIT_TIMEOUT
    assert not any("went from ready to not ready" in c.evidence for c in result.causes)
