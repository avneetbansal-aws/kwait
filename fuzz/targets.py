"""Fuzz targets shared by the Hypothesis tests and the Atheris harnesses.

Each check function takes already decoded input, runs one piece of kwait that handles untrusted text, and checks
the invariants that must hold for every input. A failed invariant or an uncaught exception is a finding.
"""

from __future__ import annotations

import json
import sys

from kwait import diagnose as dg
from kwait import llm
from kwait.kube import Kube
from kwait.status import FAILED, PROGRESSING, READY, evaluate

CALLS: dict = {}  # executions per check function, read by the Hypothesis driver


def _count() -> None:
    name = sys._getframe(1).f_code.co_name
    CALLS[name] = CALLS.get(name, 0) + 1


def kube_with(responses) -> Kube:
    """A Kube whose kubectl answers every call from `responses` (a list of JSON values, used in turn)."""
    state = {"n": 0}

    def runner(argv):
        if not responses:
            return 1, "", "NotFound"
        value = responses[state["n"] % len(responses)]
        state["n"] += 1
        return 0, json.dumps(value), ""

    return Kube(runner=runner)


def unschedulable_pod(message, extra_spec=None) -> dict:
    spec = {"containers": [{"name": "app", "image": "web:1"}]}
    spec.update(extra_spec or {})
    return {
        "kind": "Pod",
        "metadata": {"name": "p", "namespace": "demo"},
        "spec": spec,
        "status": {
            "phase": "Pending",
            "conditions": [{"type": "PodScheduled", "status": "False", "reason": "Unschedulable", "message": message}],
        },
    }


def check_scheduling_message(message: str, responses=()) -> None:
    _count()
    causes = dg._scheduling_causes(unschedulable_pod(message), kube_with(list(responses)), "demo")
    assert isinstance(causes, list)
    for cause in causes:
        assert isinstance(cause, dg.Cause)
        assert isinstance(cause.title, str) and isinstance(cause.evidence, str)


def check_term_selector(node_selector, expressions) -> None:
    _count()
    out = dg._term_selector(node_selector, expressions)
    assert out is None or isinstance(out, str)


def check_diagnose(obj, responses=(), check_endpoints=True, pods_ready=True) -> None:
    _count()
    causes = dg.diagnose(
        kube_with(list(responses)), obj, "demo", check_endpoints=check_endpoints, pods_ready=pods_ready
    )
    assert isinstance(causes, list)
    for cause in causes:
        assert isinstance(cause, dg.Cause)
        cause.as_dict()
        assert isinstance(cause.rank, int)


def check_evaluate(obj) -> None:
    _count()
    status = evaluate(obj)
    assert status.state in (READY, PROGRESSING, FAILED)
    assert isinstance(status.summary, str)


def check_error_message(text: str) -> None:
    _count()
    out = llm._error_message(text)
    assert isinstance(out, str)
    assert len(out) <= 200


class _Reply:
    """Stand-in for llm._request that returns canned (status, text) pairs in order."""

    def __init__(self, replies):
        self.replies = list(replies)

    def __call__(self, method, url, key, body, timeout):
        return self.replies.pop(0) if self.replies else (200, "")


def check_probe(models_status, models_text, completion_status, completion_text, model="") -> None:
    _count()
    original = llm._request
    llm._request = _Reply([(models_status, models_text), (completion_status, completion_text)])
    try:
        rung = llm.probe(llm.LlmConfig(model=model), "http://127.0.0.1:1/v1")
    finally:
        llm._request = original
    assert rung.stage in ("connect", "models", "completion")
    assert isinstance(rung.ok, bool)
    assert isinstance(rung.sample, str) and len(rung.sample) <= 80
    if not rung.ok:
        assert rung.cause is not None
        rung.cause.as_dict()
