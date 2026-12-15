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


def section(obj: dict, key: str) -> dict:
    """obj[key] when it is an object, else {}. Custom resources can put any JSON type in metadata, spec or status."""
    value = obj.get(key) if isinstance(obj, dict) else None
    return value if isinstance(value, dict) else {}


def dicts(obj: dict, key: str) -> list:
    """The objects in obj[key] when it is a list, else []."""
    value = obj.get(key) if isinstance(obj, dict) else None
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def condition(obj: dict, ctype: str) -> dict:
    conditions = section(obj, "status").get("conditions")
    for cond in conditions if isinstance(conditions, list) else []:
        if isinstance(cond, dict) and cond.get("type") == ctype:
            return cond
    return {}


def _n(value) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError, OverflowError):
        return 0


def _generation_pending(obj: dict) -> bool:
    gen = section(obj, "metadata").get("generation")
    seen = section(obj, "status").get("observedGeneration")
    numbers = (int, float)
    return isinstance(gen, numbers) and isinstance(seen, numbers) and seen < gen


def _deployment(obj: dict) -> Status:
    spec, st = section(obj, "spec"), section(obj, "status")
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
    spec, st = section(obj, "spec"), section(obj, "status")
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
    st = section(obj, "status")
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
    spec, st = section(obj, "spec"), section(obj, "status")
    want, ready = _n(spec.get("replicas", 1)), _n(st.get("readyReplicas"))
    summary = f"{ready}/{want} ready"
    return Status(READY if ready >= want else PROGRESSING, summary)


def _job(obj: dict) -> Status:
    st = section(obj, "status")
    done, failed = condition(obj, "Complete"), condition(obj, "Failed")
    if failed.get("status") == "True":
        return Status(FAILED, "job failed", failed.get("reason", ""))
    if done.get("status") == "True":
        return Status(READY, "job complete")
    want = section(obj, "spec").get("completions")
    summary = f"{_n(st.get('succeeded'))}/{want if want is not None else '?'} succeeded, {_n(st.get('active'))} active"
    return Status(PROGRESSING, summary)


def _pod(obj: dict) -> Status:
    st = section(obj, "status")
    phase = st.get("phase", "Unknown")
    if phase == "Succeeded":
        return Status(READY, "pod completed")
    if phase == "Failed":
        return Status(FAILED, "pod failed", st.get("reason", ""))
    cs = list(st.get("containerStatuses") or [])
    # A native sidecar (init container with restartPolicy Always) counts toward Pod readiness.
    sidecars = {
        c.get("name")
        for c in (section(obj, "spec").get("initContainers") or [])
        if isinstance(c, dict) and c.get("restartPolicy") == "Always"
    }
    cs += [c for c in (st.get("initContainerStatuses") or []) if isinstance(c, dict) and c.get("name") in sidecars]
    ready = sum(1 for c in cs if c.get("ready"))
    summary = f"{phase}, {ready}/{len(cs)} containers ready"
    if phase == "Running" and condition(obj, "Ready").get("status") == "True":
        return Status(READY, summary)
    return Status(PROGRESSING, summary)


def _generic(obj: dict) -> Status:
    st = section(obj, "status")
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
    kind = obj.get("kind")
    return _BY_KIND.get(kind if isinstance(kind, str) else "", _generic)(obj)


# API groups that ship with Kubernetes. An object from one of these groups, or from the core group, that is not in
# _BY_KIND (a Service, a ConfigMap, a CronJob) has no readiness rule in kwait. Every other group is a custom resource.
BUILTIN_GROUPS = {
    "apps",
    "batch",
    "autoscaling",
    "policy",
    "networking.k8s.io",
    "rbac.authorization.k8s.io",
    "storage.k8s.io",
    "admissionregistration.k8s.io",
    "apiextensions.k8s.io",
    "apiregistration.k8s.io",
    "scheduling.k8s.io",
    "discovery.k8s.io",
    "coordination.k8s.io",
    "events.k8s.io",
    "node.k8s.io",
    "certificates.k8s.io",
    "flowcontrol.apiserver.k8s.io",
    "resource.k8s.io",
}


def api_group(obj: dict) -> str:
    version = obj.get("apiVersion")
    return version.rpartition("/")[0] if isinstance(version, str) else ""


def judgeable(obj: dict) -> bool:
    """Whether kwait can decide readiness for this object.

    A kind with its own rule is judgeable. A custom resource is judgeable only when its status already has a Ready or
    Available condition. One without (a ServiceMonitor, a PrometheusRule) would wait until the timeout for nothing.
    """
    kind = obj.get("kind")
    if kind in _BY_KIND:
        return True
    group = api_group(obj)
    if not group or group in BUILTIN_GROUPS:
        return False
    return any(condition(obj, name) for name in ("Ready", "Available"))
