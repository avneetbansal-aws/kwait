"""A slow but healthy rollout against a stuck one: --progress-timeout and the terminating-pod explanation (issue 10)."""

import re
from datetime import datetime, timedelta, timezone

from builders import NS, Cluster, FakeClock, deployment, pod
from test_v012 import Sequence, run, running_pod

from kwait.cli import build_parser
from kwait.diagnose import diagnose
from kwait.waiter import EXIT_READY, EXIT_TIMEOUT, format_causes, wait


def stamp(moment):
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def terminating_pod(name, ends, grace=120):
    p = running_pod(name, 0, ready=False)
    p["metadata"]["deletionTimestamp"] = stamp(ends)
    p["metadata"]["deletionGracePeriodSeconds"] = grace
    return p


def slow_rollout_frames(steps=3, polls_per_step=50):
    """Three replicas replaced one at a time, each step takes 100 s (50 polls of 2 s) with no visible change."""
    pods = [running_pod("web-1", 0)]
    frames = []
    for done in range(steps):
        frame = (deployment(replicas=3, updated=min(done, 3), total=3, available=2), pods)
        frames += [frame] * polls_per_step
    frames.append((deployment(), pods))
    return frames


def test_long_rollout_that_keeps_changing_passes_with_a_progress_timeout():
    result = run(Sequence(slow_rollout_frames()), timeout=900, progress_timeout=120, settle=0)
    assert result.exit_code == EXIT_READY
    assert result.elapsed > 250  # longer than the progress timeout, so only the changes kept it alive


def test_stuck_rollout_ends_at_the_progress_timeout_not_the_total_timeout():
    stuck = (deployment(replicas=3, updated=1, total=3, available=2), [running_pod("web-1", 0)])
    result = run(Sequence([stuck]), timeout=900, progress_timeout=60, settle=0)
    assert result.exit_code == EXIT_TIMEOUT
    assert 60 <= result.elapsed < 70
    assert "no change for 6" in result.summary and "--progress-timeout 60" in result.summary


def test_without_progress_timeout_a_stuck_rollout_runs_to_the_total_timeout():
    stuck = (deployment(replicas=3, updated=1, total=3, available=2), [running_pod("web-1", 0)])
    result = run(Sequence([stuck]), timeout=300, settle=0)
    assert result.exit_code == EXIT_TIMEOUT and result.elapsed >= 300


def test_progress_timeout_option_is_parsed_and_off_by_default():
    parser = build_parser()
    assert parser.parse_args(["deploy/web"]).progress_timeout == 0
    assert parser.parse_args(["deploy/web", "--progress-timeout", "90"]).progress_timeout == 90


def test_terminating_pod_is_named_with_grace_period_and_time():
    now = datetime(2026, 12, 15, 10, 0, 0, tzinfo=timezone.utc)
    old = terminating_pod("web-old-1", now + timedelta(seconds=75), grace=120)  # 45 s into a 120 s grace period
    cluster = Cluster(deployment(), pods=[old])
    causes = diagnose(cluster.kube(), deployment(replicas=3, updated=1, total=3, available=2), NS, now=now)
    assert [c.code for c in causes] == ["pod-terminating"]
    assert causes[0].title == "Waiting for pod web-old-1 to terminate (grace period 120 s, terminating for 45 s)"
    assert causes[0].pods == ["web-old-1"]
    assert "No known cause" not in format_causes(causes)


def test_pod_past_its_grace_period_says_so():
    now = datetime(2026, 12, 15, 10, 0, 0, tzinfo=timezone.utc)
    old = terminating_pod("web-old-1", now - timedelta(seconds=20), grace=30)
    cluster = Cluster(deployment(), pods=[old])
    causes = diagnose(cluster.kube(), deployment(available=2), NS, now=now)
    assert "terminating for 50 s" in causes[0].title
    assert "after its grace period" in causes[0].evidence


def test_stall_message_names_the_terminating_pod():
    ends = datetime.now(timezone.utc) + timedelta(seconds=75)
    pods = [running_pod("web-1", 0), pod("web-2"), terminating_pod("web-old-1", ends)]
    cluster = Cluster(deployment(replicas=3, updated=1, total=3, available=2), pods=pods)
    clock, said = FakeClock(), []
    result = wait(
        cluster.kube(),
        "deployment/web",
        NS,
        timeout=40,
        interval=2,
        stall=10,
        settle=0,
        clock=clock,
        sleep=clock.sleep,
        report=said.append,
    )
    assert result.exit_code == EXIT_TIMEOUT
    text = " ".join(said)
    assert re.search(r"Waiting for pod web-old-1 to terminate \(grace period 120 s, terminating for \d+ s\)", text)
    assert "No known cause" not in text
    assert result.causes[0].code == "pod-terminating"
