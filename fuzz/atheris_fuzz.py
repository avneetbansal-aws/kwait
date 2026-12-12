"""Atheris (coverage-guided) harness for the kwait code that parses untrusted text. Linux only.

Usage: python fuzz/atheris_fuzz.py TARGET [libFuzzer options]
TARGET is one of: scheduler, selector, diagnose, evaluate, llm.
For example: python fuzz/atheris_fuzz.py scheduler -max_total_time=600 -dict=fuzz/dictionaries/scheduler.dict
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import atheris

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parent.parent / "src")]
with atheris.instrument_imports():
    import targets

BUILTIN_KINDS = ["Pod", "Deployment", "StatefulSet", "DaemonSet", "ReplicaSet", "Job"]


VOCABULARY = [
    "kind",
    "metadata",
    "name",
    "labels",
    "spec",
    "status",
    "conditions",
    "type",
    "reason",
    "message",
    "replicas",
    "readyReplicas",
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
    "exec",
    "command",
    "items",
    "involvedObject",
    "phase",
    "image",
    "enableServiceLinks",
    "In",
    "NotIn",
    "Exists",
    "DoesNotExist",
    "Gt",
    "True",
    "False",
    "Unschedulable",
    "OOMKilled",
    "CrashLoopBackOff",
    "FailedCreate",
    "Unhealthy",
    "Nominated",
    "Database",
    "Pod",
    "Deployment",
]


def _key(fdp):
    return fdp.PickValueInList(VOCABULARY) if fdp.ConsumeBool() else _text(fdp, 8)


def _json(fdp, depth=0):
    """A JSON value of any shape: scalars, lists and objects whose keys are mostly the field names kwait reads."""
    kind = fdp.ConsumeIntInRange(0, 8 if depth < 5 else 5)
    if kind == 0:
        return None
    if kind == 1:
        return fdp.ConsumeBool()
    if kind == 2:
        return fdp.ConsumeIntInRange(-3, 10) if fdp.ConsumeBool() else fdp.ConsumeInt(8)
    if kind == 3:
        return fdp.ConsumeFloat()
    if kind == 4:
        return _text(fdp, 40)
    if kind == 5:
        return fdp.PickValueInList(VOCABULARY)
    if kind in (6, 7):
        return [_json(fdp, depth + 1) for _ in range(fdp.ConsumeIntInRange(0, 3))]
    return {_key(fdp): _json(fdp, depth + 1) for _ in range(fdp.ConsumeIntInRange(0, 4))}


def scheduler(fdp):
    targets.check_scheduling_message(fdp.ConsumeUnicodeNoSurrogates(fdp.ConsumeIntInRange(0, 4000)))


def selector(fdp):
    node_selector = {_text(fdp, 8): _json(fdp, 4) for _ in range(fdp.ConsumeIntInRange(0, 3))}
    expressions = []
    for _ in range(fdp.ConsumeIntInRange(0, 4)):
        if fdp.ConsumeBool():
            expressions.append(_json(fdp, 3))
        else:
            operator = fdp.PickValueInList(["In", "NotIn", "Exists", "DoesNotExist", "Gt", "Lt", ""])
            values = [_json(fdp, 4) for _ in range(fdp.ConsumeIntInRange(0, 3))]
            expressions.append({"key": _text(fdp, 8), "operator": operator, "values": values})
    targets.check_term_selector(node_selector, expressions)


def _text(fdp, limit=200):
    return fdp.ConsumeUnicodeNoSurrogates(fdp.ConsumeIntInRange(0, limit))


def _typed_object(fdp):
    """A built-in kind with the real schema shape, filled with fuzzer-chosen values."""
    kind = fdp.PickValueInList(BUILTIN_KINDS)
    cond = {"type": _text(fdp, 20), "status": _text(fdp, 10), "reason": _text(fdp, 40), "message": _text(fdp, 300)}
    state = (
        {"waiting": {"reason": _text(fdp, 30), "message": _text(fdp, 100)}}
        if fdp.ConsumeBool()
        else {"terminated": {"reason": _text(fdp, 30), "exitCode": fdp.ConsumeInt(4)}}
    )
    number = lambda: fdp.ConsumeIntInRange(-5, 10)  # noqa: E731
    status = {
        "phase": _text(fdp, 12),
        "conditions": [cond],
        "containerStatuses": [
            {
                "name": "app",
                "image": _text(fdp, 30),
                "ready": fdp.ConsumeBool(),
                "restartCount": number(),
                "state": state,
                "lastState": {"terminated": {}},
            }
        ],
        "replicas": number(),
        "readyReplicas": number(),
        "updatedReplicas": number(),
        "availableReplicas": number(),
        "observedGeneration": number(),
    }
    spec = {
        "replicas": number(),
        "selector": {"matchLabels": {_text(fdp, 8): _text(fdp, 8)}},
        "nodeSelector": {_text(fdp, 8): _text(fdp, 8)},
        "containers": [{"name": "app", "image": _text(fdp, 20), "resources": {"limits": {"memory": _text(fdp, 8)}}}],
        "template": {"metadata": {"labels": {_text(fdp, 8): _text(fdp, 8)}}},
    }
    return {"kind": kind, "metadata": {"name": _text(fdp, 8), "generation": number()}, "spec": spec, "status": status}


def diagnose(fdp):
    mode = fdp.ConsumeIntInRange(0, 2)
    if mode == 0:  # custom resource: any JSON shape
        resource = _json(fdp)
        if isinstance(resource, dict):
            resource["kind"] = "Database"
            targets.check_diagnose(resource, [_json(fdp), _json(fdp)])
    elif mode == 1:  # built-in kind, schema shaped, fuzzed values, kubectl answers with arbitrary JSON
        targets.check_diagnose(_typed_object(fdp), [_json(fdp), _json(fdp)])
    else:  # built-in kind and well-formed pod lists
        pods = {"items": [_typed_object(fdp) for _ in range(fdp.ConsumeIntInRange(0, 3))]}
        targets.check_diagnose(_typed_object(fdp), [pods, {"items": []}])


def evaluate(fdp):
    if fdp.ConsumeBool():
        resource = _json(fdp)
        if isinstance(resource, dict):
            resource["kind"] = "Database"
            targets.check_evaluate(resource)
    else:
        targets.check_evaluate(_typed_object(fdp))


def llm(fdp):
    mode = fdp.ConsumeIntInRange(0, 2)
    if mode == 0:
        targets.check_error_message(_text(fdp, 4000))
    else:
        statuses = [200, 401, 404, 500, 503]
        targets.check_probe(
            fdp.PickValueInList(statuses),
            _text(fdp, 1000),
            fdp.PickValueInList(statuses),
            _text(fdp, 1000),
            "m" if fdp.ConsumeBool() else "",
        )


HANDLERS = {"scheduler": scheduler, "selector": selector, "diagnose": diagnose, "evaluate": evaluate, "llm": llm}


def main() -> None:
    handler = HANDLERS[sys.argv.pop(1)]

    def one_input(data: bytes) -> None:
        handler(atheris.FuzzedDataProvider(data))

    atheris.Setup(sys.argv, one_input)
    atheris.Fuzz()


if __name__ == "__main__":
    main()
