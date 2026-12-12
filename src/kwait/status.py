"""Decide whether a resource is ready, still progressing, or failed."""

from __future__ import annotations

from dataclasses import dataclass

READY = "ready"
PROGRESSING = "progressing"
FAILED = "failed"

WORKLOAD_KINDS = {"Deployment", "StatefulSet", "DaemonSet", "ReplicaSet"}
ENDPOINT_KINDS = {"Deployment", "StatefulSet", "DaemonSet", "ReplicaSet", "Pod"}


@dataclass
class Status:
    state: str
    summary: str
    reason: str = ""


def condition(obj: dict, ctype: str) -> dict:
    for cond in (obj.get("status") or {}).get("conditions") or []:
        if cond.get("type") == ctype:
            return cond
    return {}


def _n(value) -> int:
    return int(value or 0)


def _generation_pending(obj: dict) -> bool:
    gen = (obj.get("metadata") or {}).get("generation")
    seen = (obj.get("status") or {}).get("observedGeneration")
    return gen is not None and seen is not None and seen < gen


def _deployment(obj: dict) -> Status:
    spec, st = obj.get("spec") or {}, obj.get("status") or {}
    want = _n(spec.get("replicas", 1))
    updated, total, avail = _n(st.get("updatedReplicas")), _n(st.get("replicas")), _n(st.get("availableReplicas"))
    ready = _n(st.get("readyReplicas"))
    summary = f"{avail}/{want} available, {updated} updated"
    if _generation_pending(obj):
        return Status(PROGRESSING, "waiting for the controller to see the new spec")
    prog = condition(obj, "Progressing")
    if prog.get("reason") == "ProgressDeadlineExceeded":
        return Status(FAILED, summary, "ProgressDeadlineExceeded")
    if want == 0:
        return Status(READY, "scaled to 0 replicas")
    if updated < want or total > updated or avail < want or ready < want:
        return Status(PROGRESSING, summary)
    return Status(READY, summary)


def _statefulset(obj: dict) -> Status:
    spec, st = obj.get("spec") or {}, obj.get("status") or {}
    want = _n(spec.get("replicas", 1))
    ready, updated = _n(st.get("readyReplicas")), _n(st.get("updatedReplicas"))
    summary = f"{ready}/{want} ready, {updated} updated"
    if _generation_pending(obj):
        return Status(PROGRESSING, "waiting for the controller to see the new spec")
    strategy = (spec.get("updateStrategy") or {}).get("type", "RollingUpdate")
    partition = ((spec.get("updateStrategy") or {}).get("rollingUpdate") or {}).get("partition", 0)
    check_updated = strategy == "RollingUpdate" and not partition
    if ready < want or (check_updated and updated < want):
        return Status(PROGRESSING, summary)
    return Status(READY, summary)


def _daemonset(obj: dict) -> Status:
    st = obj.get("status") or {}
    desired, ready, updated = (
        _n(st.get("desiredNumberScheduled")),
        _n(st.get("numberReady")),
        _n(st.get("updatedNumberScheduled")),
    )
    summary = f"{ready}/{desired} ready, {updated} updated"
    if _generation_pending(obj):
        return Status(PROGRESSING, "waiting for the controller to see the new spec")
    if ready < desired or updated < desired:
        return Status(PROGRESSING, summary)
    return Status(READY, summary)


def _replicaset(obj: dict) -> Status:
    spec, st = obj.get("spec") or {}, obj.get("status") or {}
    want, ready = _n(spec.get("replicas", 1)), _n(st.get("readyReplicas"))
    summary = f"{ready}/{want} ready"
    return Status(READY if ready >= want else PROGRESSING, summary)


def _job(obj: dict) -> Status:
    st = obj.get("status") or {}
    done, failed = condition(obj, "Complete"), condition(obj, "Failed")
    if failed.get("status") == "True":
        return Status(FAILED, "job failed", failed.get("reason", ""))
    if done.get("status") == "True":
        return Status(READY, "job complete")
    want = (obj.get("spec") or {}).get("completions")
    summary = f"{_n(st.get('succeeded'))}/{want if want is not None else '?'} succeeded, {_n(st.get('active'))} active"
    return Status(PROGRESSING, summary)


def _pod(obj: dict) -> Status:
    st = obj.get("status") or {}
    phase = st.get("phase", "Unknown")
    if phase == "Succeeded":
        return Status(READY, "pod completed")
    if phase == "Failed":
        return Status(FAILED, "pod failed", st.get("reason", ""))
    cs = st.get("containerStatuses") or []
    ready = sum(1 for c in cs if c.get("ready"))
    summary = f"{phase}, {ready}/{len(cs)} containers ready"
    if phase == "Running" and condition(obj, "Ready").get("status") == "True":
        return Status(READY, summary)
    return Status(PROGRESSING, summary)


def _generic(obj: dict) -> Status:
    st = obj.get("status") or {}
    for bad in ("Failed", "Stalled"):
        cond = condition(obj, bad)
        if cond.get("status") == "True":
            return Status(FAILED, f"{bad}={cond.get('reason', 'True')}", cond.get("reason", ""))
    if _generation_pending(obj):
        return Status(PROGRESSING, "waiting for the controller to see the new spec")
    for good in ("Ready", "Available"):
        cond = condition(obj, good)
        if cond:
            if cond.get("status") == "True":
                return Status(READY, f"{good}=True")
            reason = cond.get("reason") or cond.get("status", "")
            return Status(PROGRESSING, f"{good}={cond.get('status')} ({reason})")
    if not st.get("conditions"):
        return Status(PROGRESSING, "no status conditions reported yet")
    return Status(PROGRESSING, "no Ready or Available condition reported")


_BY_KIND = {
    "Deployment": _deployment,
    "StatefulSet": _statefulset,
    "DaemonSet": _daemonset,
    "ReplicaSet": _replicaset,
    "Job": _job,
    "Pod": _pod,
}


def evaluate(obj: dict) -> Status:
    return _BY_KIND.get(obj.get("kind", ""), _generic)(obj)
