"""The wait loop. Time and output are injectable so tests run without sleeping."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Callable, Optional

from .diagnose import Cause, diagnose, endpoint_problems
from .kube import Kube, KubectlError
from .status import ENDPOINT_KINDS, FAILED, PROGRESSING, READY, evaluate

EXIT_READY, EXIT_FAILED, EXIT_TIMEOUT, EXIT_ERROR = 0, 1, 2, 3

# Causes that will not fix themselves. Used only with --fail-fast.
TERMINAL_CODES = {"image-pull", "config-error", "quota-exceeded", "webhook-denied", "policy-denied", "pod-security", "oom-killed"}


@dataclass
class Result:
    outcome: str  # ready, failed, timeout, error
    exit_code: int
    kind: str = ""
    name: str = ""
    namespace: str = ""
    summary: str = ""
    elapsed: float = 0.0
    causes: list = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "outcome": self.outcome,
            "exit_code": self.exit_code,
            "kind": self.kind,
            "name": self.name,
            "namespace": self.namespace,
            "summary": self.summary,
            "elapsed_seconds": round(self.elapsed, 1),
            "causes": [c.as_dict() for c in self.causes],
        }


def format_causes(causes: list, limit: int = 3) -> str:
    if not causes:
        return "No known cause found. Run kubectl describe on the resource and its pods for more detail."
    lines = []
    for i, cause in enumerate(causes[:limit]):
        label = "Most likely cause" if i == 0 else f"Also possible ({i + 1})"
        pods = f" [{len(cause.pods)} pod{'s' if len(cause.pods) != 1 else ''}]" if cause.pods else ""
        lines.append(f"{label}: {cause.title}{pods}")
        lines.append(f"  Evidence: {cause.evidence}")
    if len(causes) > limit:
        lines.append(f"  ({len(causes) - limit} more cause(s) not shown, use --json to list all)")
    return "\n".join(lines)


def wait(
    kube: Kube,
    resource: str,
    namespace: str,
    timeout: float = 300.0,
    interval: float = 2.0,
    stall: float = 30.0,
    endpoints: bool = False,
    fail_fast: bool = False,
    progress: Callable[[str], None] = lambda line: None,
    report: Callable[[str], None] = lambda text: None,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> Result:
    start = clock()
    last_key: Optional[str] = None
    last_change = start
    diagnosed_key: Optional[str] = None
    result = Result("error", EXIT_ERROR, namespace=namespace)
    obj: dict = {}

    while True:
        elapsed = clock() - start
        try:
            obj = kube.get(resource, namespace=namespace)
        except KubectlError as exc:
            result.summary = str(exc)
            result.elapsed = elapsed
            return result
        kind = obj.get("kind", "")
        name = (obj.get("metadata") or {}).get("name", resource)
        result.kind, result.name = kind, name
        st = evaluate(obj)
        summary = st.summary
        state = st.state
        pods_ready = state == READY

        if endpoints and kind in ENDPOINT_KINDS and state == READY:
            missing = endpoint_problems(kube, obj, namespace)
            if missing:
                state = PROGRESSING
                summary += ", no ready endpoints for Service " + ", ".join(s for s, _ in missing)

        label = f"{kind.lower()}/{name}"
        key = f"{state}|{summary}"
        if key != last_key:
            progress(f"[{int(elapsed)}s] {label}: {summary}")
            last_key, last_change = key, clock()

        result.summary, result.elapsed = summary, elapsed

        if state == READY:
            result.outcome, result.exit_code = "ready", EXIT_READY
            return result

        if state == FAILED:
            result.outcome, result.exit_code = "failed", EXIT_FAILED
            result.causes = diagnose(kube, obj, namespace, endpoints, pods_ready)
            return result

        stalled = clock() - last_change >= stall and diagnosed_key != key
        if stalled or (fail_fast and diagnosed_key != key and elapsed >= interval):
            causes = diagnose(kube, obj, namespace, endpoints, pods_ready)
            if fail_fast and causes and causes[0].code in TERMINAL_CODES:
                result.outcome, result.exit_code, result.causes = "failed", EXIT_FAILED, causes
                return result
            if stalled:
                diagnosed_key = key
                report(f"No change for {int(clock() - last_change)}s. " + format_causes(causes))

        if clock() - start >= timeout:
            result.outcome, result.exit_code = "timeout", EXIT_TIMEOUT
            result.causes = diagnose(kube, obj, namespace, endpoints, pods_ready)
            return result

        sleep(interval)
