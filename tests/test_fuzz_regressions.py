"""Inputs found by fuzzing that crashed or stalled kwait. Each test reproduces one finding."""

from __future__ import annotations

import json
import time

import pytest
from builders import Cluster, pending_unschedulable

from kwait import diagnose as dg
from kwait.kube import Kube, KubectlError
from kwait.status import condition, evaluate


def test_long_scheduler_message_is_linear():
    # Every part of the message used to be clipped from the whole message again: 200 KB took about 10 seconds.
    message = "1 node(s) had untolerated taint(s), " * 6000
    pod = pending_unschedulable("p", message)
    start = time.perf_counter()
    causes = dg._scheduling_causes(pod, Cluster(None).kube(), "demo")
    assert time.perf_counter() - start < 2.0
    assert len(causes[0].evidence) <= 300


def test_scheduler_message_that_is_not_text_is_ignored():
    pod = pending_unschedulable("p", ["not", "text"])
    causes = dg._scheduling_causes(pod, Cluster(None).kube(), "demo")
    assert [c.code for c in causes] == ["unschedulable"]


def test_pod_without_metadata_has_no_name():
    pod = pending_unschedulable("p", "0/1 nodes are available: 1 Insufficient cpu.")
    del pod["metadata"]
    assert dg._scheduling_causes(pod, Cluster(None).kube(), "demo")[0].pods == [""]


@pytest.mark.parametrize(
    "expressions",
    [[None], ["key"], [{"key": ["a"], "operator": "Exists"}], [{"key": "a", "operator": "In", "values": "xy"}]],
)
def test_term_selector_rejects_malformed_expressions(expressions):
    assert dg._term_selector({}, expressions) is None


def test_term_selector_accepts_non_string_values():
    expr = {"key": "gpu", "operator": "In", "values": [1, 2]}
    assert dg._term_selector({}, [expr]) == "gpu in (1,2)"


@pytest.mark.parametrize("text", ["[]", "null", "42", '"x"'])
def test_kubectl_json_that_is_not_an_object_is_an_error(text):
    kube = Kube(runner=lambda argv: (0, text, ""))
    with pytest.raises(KubectlError):
        kube.get("pods")
    assert kube.items("pods") == []


def test_items_skips_entries_that_are_not_objects():
    kube = Kube(runner=lambda argv: (0, json.dumps({"items": [1, None, {"metadata": {"name": "a"}}, []]}), ""))
    assert kube.items("pods") == [{"metadata": {"name": "a"}}]
    kube = Kube(runner=lambda argv: (0, json.dumps({"items": "nope"}), ""))
    assert kube.items("pods") == []


@pytest.mark.parametrize(
    "obj",
    [
        {"kind": "Database", "status": "ok"},
        {"kind": "Database", "status": {"conditions": "Ready"}},
        {"kind": "Database", "status": {"conditions": [1, None, "Ready"]}},
        {"kind": "Database", "metadata": True, "status": False},
        {"kind": ["Pod"], "metadata": [], "status": 3},
        {"kind": "Database", "metadata": {"generation": "2"}, "status": {"observedGeneration": 1}},
    ],
)
def test_evaluate_custom_resource_with_odd_status(obj):
    assert evaluate(obj).state == "progressing"


def test_condition_skips_entries_that_are_not_objects():
    obj = {"status": {"conditions": ["x", {"type": "Ready", "status": "True"}]}}
    assert condition(obj, "Ready") == {"type": "Ready", "status": "True"}


def test_replica_counts_that_are_not_numbers_count_as_zero():
    obj = {
        "kind": "Deployment",
        "spec": {"replicas": "many"},
        "status": {"readyReplicas": [1], "updatedReplicas": float("inf")},
    }
    assert evaluate(obj).state == "ready"


def test_diagnose_survives_odd_custom_resource_and_odd_kubectl_answers():
    obj = {"kind": ["Database"], "metadata": [], "status": {"conditions": [{"type": "Ready", "status": "False"}]}}
    causes = dg.diagnose(Kube(runner=lambda argv: (0, "[]", "")), obj, "demo", check_endpoints=True, pods_ready=True)
    assert [c.code for c in causes] == ["condition-false"]


def _deployment_with(*answers):
    """A Deployment whose pods, ReplicaSets, events and Services come from `answers`, one per kubectl call."""
    replies = iter(answers)
    kube = Kube(runner=lambda argv: (0, json.dumps(next(replies, {"items": []})), ""))
    target = {"kind": "Deployment", "metadata": {"name": "w"}, "spec": {"selector": {"matchLabels": {"a": "b"}}}}
    return dg.diagnose(kube, target, "demo", check_endpoints=True, pods_ready=True)


@pytest.mark.parametrize("involved", ["web", ["web"], 7, None, {"name": ["web"]}])
def test_event_with_odd_involved_object_is_ignored(involved):
    event = {"reason": "FailedCreate", "message": "exceeded quota", "involvedObject": involved}
    assert _deployment_with({"items": []}, {"items": []}, {"items": [event]}) == []


@pytest.mark.parametrize(
    "status",
    [
        {"containerStatuses": 5},
        {"containerStatuses": [None, "x"]},
        {"initContainerStatuses": True, "containerStatuses": {"a": 1}},
    ],
)
def test_pod_with_odd_container_statuses_is_ignored(status):
    pod = {"metadata": {"name": "p"}, "spec": {"containers": [None, {"name": ["a"]}]}, "status": status}
    assert _deployment_with({"items": [pod]}) == []


def test_oom_with_odd_memory_limit_still_reports():
    pod = {
        "metadata": {"name": "p"},
        "spec": {"containers": [{"name": "app", "resources": {"limits": []}}]},
        "status": {
            "containerStatuses": [
                {
                    "name": "app",
                    "restartCount": 2,
                    "state": {"waiting": {"reason": "CrashLoopBackOff"}},
                    "lastState": {"terminated": {"reason": "OOMKilled", "exitCode": 137}},
                }
            ]
        },
    }
    assert [c.code for c in _deployment_with({"items": [pod]})] == ["oom-killed"]


@pytest.mark.parametrize(
    "message",
    [
        "0/2 nodes are available: 2 insufficient cpu.",
        "0/2 nodes are available: 2 INSUFFICIENT memory",
        "InsuffiCient m/mory\n",
        "insufficient",
    ],
)
def test_insufficient_in_any_letter_case(message):
    # Found by Atheris: the match was case-insensitive but the split was not, so this raised IndexError.
    causes = dg._scheduling_causes(pending_unschedulable("p", message), Cluster(None).kube(), "demo")
    assert causes[0].code == "insufficient-resources"
