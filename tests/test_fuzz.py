"""Hypothesis property tests for the code that parses text from the cluster and from LLM servers.

The same target functions run under Atheris in fuzz/ for coverage-guided runs on Linux.
Set HYPOTHESIS_PROFILE=long for a long local run.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "fuzz"))
import targets  # noqa: E402

settings.register_profile("ci", max_examples=200, deadline=None, suppress_health_check=list(HealthCheck))
settings.register_profile(
    "long",
    max_examples=int(os.environ.get("FUZZ_EXAMPLES", "200000")),
    deadline=None,
    suppress_health_check=list(HealthCheck),
)
settings.load_profile(os.environ.get("HYPOTHESIS_PROFILE", "ci"))

PIECES = [
    "0/2 nodes are available",
    "0/0 nodes",
    "no nodes available",
    "node(s) had untolerated taint(s)",
    "Insufficient cpu",
    "insufficient memory",
    "INSUFFICIENT",
    "Insufficient nvidia.com/gpu",
    "node(s) didn't match Pod's node affinity/selector",
    "persistentvolumeclaim",
    "unbound",
    "volume",
    ": ",
    ". ",
    ", ",
    " ",
    "1 ",
    "2 ",
    "/",
    "\n",
    "\u00e9",
    "9" * 30,
]
messages = st.one_of(
    st.text(max_size=300),
    st.lists(st.sampled_from(PIECES), max_size=40).map("".join),
)

scalars = st.one_of(
    st.none(), st.booleans(), st.integers(), st.floats(allow_nan=True, allow_infinity=True), st.text(max_size=20)
)
KEYS = [
    "kind",
    "metadata",
    "name",
    "namespace",
    "labels",
    "spec",
    "status",
    "conditions",
    "type",
    "reason",
    "message",
    "replicas",
    "readyReplicas",
    "updatedReplicas",
    "availableReplicas",
    "generation",
    "observedGeneration",
    "containers",
    "containerStatuses",
    "initContainerStatuses",
    "state",
    "waiting",
    "terminated",
    "lastState",
    "ready",
    "restartCount",
    "exitCode",
    "resources",
    "limits",
    "memory",
    "volumes",
    "persistentVolumeClaim",
    "claimName",
    "nodeSelector",
    "affinity",
    "nodeAffinity",
    "requiredDuringSchedulingIgnoredDuringExecution",
    "nodeSelectorTerms",
    "matchExpressions",
    "matchFields",
    "key",
    "operator",
    "values",
    "tolerations",
    "taints",
    "effect",
    "selector",
    "matchLabels",
    "template",
    "readinessGates",
    "conditionType",
    "readinessProbe",
    "httpGet",
    "tcpSocket",
    "grpc",
    "exec",
    "command",
    "items",
    "involvedObject",
    "phase",
    "image",
    "port",
    "updateStrategy",
    "rollingUpdate",
    "partition",
    "completions",
    "succeeded",
    "active",
    "endpoints",
    "desiredNumberScheduled",
    "numberReady",
    "updatedNumberScheduled",
    "enableServiceLinks",
]
OPERATORS = ["In", "NotIn", "Exists", "DoesNotExist", "Gt", "Lt"]
REASONS = [
    "Unschedulable",
    "ProgressDeadlineExceeded",
    "ImagePullBackOff",
    "CrashLoopBackOff",
    "OOMKilled",
    "FailedCreate",
    "Unhealthy",
    "Nominated",
    "InsufficientCapacityError",
]
keys = st.one_of(st.sampled_from(KEYS), st.text(max_size=8))
values = st.one_of(scalars, st.sampled_from(OPERATORS + REASONS + ["True", "False"]), messages)


def json_values(leaf=values):
    return st.recursive(
        leaf,
        lambda inner: st.one_of(st.lists(inner, max_size=4), st.dictionaries(keys, inner, max_size=6)),
        max_leaves=40,
    )


# Custom resources can hold any JSON type, so these objects are shaped at random. Built-in kinds come from a typed
# API server, so they follow the real schema and only the values are hostile (see typed_objects below).
objects = st.dictionaries(keys, json_values(), max_size=8).map(lambda d: d | {"kind": "Database"})

ints = st.one_of(st.integers(-3, 10), st.integers(), st.none())
strs = st.one_of(st.sampled_from(REASONS + ["True", "False", "Unknown", "Pending", "Running"]), messages)
labels = st.dictionaries(st.text(max_size=8), st.text(max_size=8), max_size=3)


def obj(optional, required=None):
    return st.fixed_dictionaries(required or {}, optional=optional)


conds = st.lists(obj({"type": strs, "status": strs, "reason": strs, "message": strs}), max_size=4)
exprs = st.lists(
    obj(
        {
            "key": st.text(max_size=8),
            "operator": st.sampled_from(OPERATORS),
            "values": st.lists(st.text(max_size=6), max_size=3),
        }
    ),
    max_size=3,
)
state = st.one_of(
    st.just({}),
    obj(
        {
            "waiting": obj({"reason": strs, "message": strs}),
            "terminated": obj({"reason": strs, "exitCode": ints}),
            "running": st.just({}),
        }
    ),
)
container_status = obj(
    {"image": strs, "ready": st.booleans(), "restartCount": ints, "state": state, "lastState": state},
    {"name": st.text(max_size=5)},
)
container = obj(
    {
        "image": strs,
        "resources": obj({"limits": obj({"memory": strs})}),
        "readinessProbe": obj(
            {
                "httpGet": obj({"path": strs, "port": st.one_of(ints, strs)}),
                "exec": obj({"command": st.lists(st.text(max_size=4), max_size=3)}),
            }
        ),
    },
    {"name": st.text(max_size=5)},
)
pod_spec = obj(
    {
        "containers": st.lists(container, max_size=3),
        "nodeSelector": labels,
        "enableServiceLinks": st.booleans(),
        "tolerations": st.lists(obj({"key": st.text(max_size=4), "operator": strs}), max_size=3),
        "volumes": st.lists(obj({"persistentVolumeClaim": obj({"claimName": st.text(max_size=4)})}), max_size=2),
        "readinessGates": st.lists(obj({"conditionType": strs}), max_size=2),
        "affinity": obj(
            {
                "nodeAffinity": obj(
                    {
                        "requiredDuringSchedulingIgnoredDuringExecution": obj(
                            {
                                "nodeSelectorTerms": st.lists(
                                    obj({"matchExpressions": exprs, "matchFields": exprs}), max_size=3
                                )
                            }
                        )
                    }
                )
            }
        ),
    }
)
pod_status = obj(
    {
        "phase": strs,
        "reason": strs,
        "conditions": conds,
        "containerStatuses": st.lists(container_status, max_size=3),
        "initContainerStatuses": st.lists(container_status, max_size=2),
    }
)
meta = obj({"name": st.text(max_size=6), "labels": labels, "generation": ints})
workload_spec = obj(
    {
        "replicas": ints,
        "completions": ints,
        "selector": obj({"matchLabels": labels}),
        "template": obj({"metadata": obj({"labels": labels})}),
        "updateStrategy": obj({"type": strs, "rollingUpdate": obj({"partition": ints})}),
    }
)
workload_status = obj(
    {
        "observedGeneration": ints,
        "replicas": ints,
        "updatedReplicas": ints,
        "availableReplicas": ints,
        "readyReplicas": ints,
        "desiredNumberScheduled": ints,
        "numberReady": ints,
        "updatedNumberScheduled": ints,
        "succeeded": ints,
        "active": ints,
        "conditions": conds,
    }
)
typed_objects = st.one_of(
    obj({"metadata": meta, "spec": pod_spec, "status": pod_status}, {"kind": st.just("Pod")}),
    obj(
        {"metadata": meta, "spec": workload_spec, "status": workload_status},
        {"kind": st.sampled_from(["Deployment", "StatefulSet", "DaemonSet", "ReplicaSet", "Job"])},
    ),
)
typed_lists = st.lists(
    obj(
        {"metadata": meta, "spec": st.one_of(pod_spec, workload_spec), "status": st.one_of(pod_status, workload_status)}
    ),
    max_size=3,
)
typed_responses = st.lists(obj({"items": typed_lists}), max_size=3)


@given(messages, st.lists(json_values(), max_size=3))
def test_scheduling_message(message, responses):
    targets.check_scheduling_message(message, responses)


@given(json_values(), json_values())
def test_term_selector(node_selector, expressions):
    if not isinstance(node_selector, dict) or not isinstance(expressions, list):
        return
    targets.check_term_selector(node_selector, expressions)


@given(objects, st.lists(json_values(), max_size=3), st.booleans(), st.booleans())
def test_diagnose_custom_resource(resource, responses, check_endpoints, pods_ready):
    targets.check_diagnose(resource, responses, check_endpoints, pods_ready)


@given(typed_objects, typed_responses, st.booleans(), st.booleans())
def test_diagnose_typed(resource, responses, check_endpoints, pods_ready):
    targets.check_diagnose(resource, responses, check_endpoints, pods_ready)


@given(json_values(), st.lists(json_values(), max_size=3))
def test_diagnose_arbitrary_kubectl_json(workload, responses):
    """The workload is valid, but every list call (pods, ReplicaSets, events, Services) returns arbitrary JSON."""
    target = {"kind": "Deployment", "metadata": {"name": "w"}, "spec": {"selector": {"matchLabels": {"a": "b"}}}}
    targets.check_diagnose(target, [workload] + responses)


shallow = st.one_of(values, st.dictionaries(keys, values, max_size=3))
list_items = st.lists(st.dictionaries(keys, shallow, max_size=6), max_size=3)


@given(st.lists(st.fixed_dictionaries({"items": list_items}), min_size=1, max_size=4))
def test_diagnose_kubectl_lists(responses):
    """Every list call returns objects whose fields hold the wrong scalar or object type.

    Lists nested inside the items are left to the typed strategies, because an API server never sends the wrong
    type for them (see the report).
    """
    target = {"kind": "Deployment", "metadata": {"name": "w"}, "spec": {"selector": {"matchLabels": {"a": "b"}}}}
    targets.check_diagnose(target, responses)


@given(objects)
def test_evaluate_custom_resource(resource):
    targets.check_evaluate(resource)


@given(typed_objects)
def test_evaluate_typed(resource):
    targets.check_evaluate(resource)


@given(st.text(max_size=2000))
def test_error_message(text):
    targets.check_error_message(text)


@given(json_values())
def test_error_message_json(value):
    targets.check_error_message(json.dumps(value))


statuses = st.sampled_from([200, 200, 200, 401, 404, 500, 503])


@given(statuses, json_values(), statuses, json_values(), st.sampled_from(["", "m"]))
def test_probe(models_status, models, completion_status, completion, model):
    targets.check_probe(models_status, json.dumps(models), completion_status, json.dumps(completion), model)


@given(statuses, st.text(max_size=300), statuses, st.text(max_size=300))
def test_probe_text(models_status, models, completion_status, completion):
    targets.check_probe(models_status, models, completion_status, completion)


def _timed(fn, *args):
    start = time.perf_counter()
    fn(*args)
    return time.perf_counter() - start


def test_long_messages_stay_fast():
    unit = [
        "1 node(s) had untolerated taint(s), ",
        "9" * 50,
        ", " * 50,
        "1 " * 50,
        ". " * 50,
        ": " * 50,
        " " * 100,
        "0/2 nodes are available: ",
    ]
    for piece in unit:
        message = piece * (200_000 // len(piece))
        assert _timed(targets.check_scheduling_message, message) < 2.0, repr(piece[:20])
        assert _timed(targets.check_error_message, message) < 2.0, repr(piece[:20])
