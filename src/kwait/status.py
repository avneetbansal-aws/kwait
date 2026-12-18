"""Decide whether a resource is ready, still progressing, or failed."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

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


def readiness_containers(obj: dict) -> list:
    """Native sidecars participate in Pod readiness; ordinary init containers do not."""
    status = section(obj, "status")
    native_names = {
        c.get("name")
        for c in dicts(section(obj, "spec"), "initContainers")
        if c.get("restartPolicy") == "Always" and isinstance(c.get("name"), str)
    }
    sidecars = [c for c in dicts(status, "initContainerStatuses") if c.get("name") in native_names]
    return dicts(status, "containerStatuses") + sidecars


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


def _as_generation(value):
    """A generation as a number. Argo Rollouts keeps status.observedGeneration as a string, for example "2"."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return value
    if isinstance(value, str):
        try:
            return int(value.strip())
        except ValueError:
            return None
    return None


def _generation_pending(obj: dict) -> bool:
    gen = _as_generation(section(obj, "metadata").get("generation"))
    seen = _as_generation(section(obj, "status").get("observedGeneration"))
    return gen is not None and seen is not None and seen < gen


def _stale(obj: dict, cond: dict) -> bool:
    """A condition whose own observedGeneration is below metadata.generation describes an older spec.

    Source: metav1.Condition.ObservedGeneration (k8s.io/apimachinery/pkg/apis/meta/v1/types.go). cert-manager sets it on
    every Certificate condition and a Certificate has no status.observedGeneration.
    """
    gen = _as_generation(section(obj, "metadata").get("generation"))
    seen = _as_generation(cond.get("observedGeneration"))
    return gen is not None and seen is not None and seen < gen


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
    # Pods with an ordinal below the partition keep the old revision, so a rolling update is done when updatedReplicas
    # reaches replicas minus partition. OnDelete never updates pods by itself.
    # https://kubernetes.io/docs/concepts/workloads/controllers/statefulset/#partitions
    needed = max(want - _n(partition), 0) if strategy == "RollingUpdate" else 0
    if ready < want or updated < needed:
        return Status(PROGRESSING, summary)
    return Status(READY, summary)


def _daemonset(obj: dict) -> Status:
    st = section(obj, "status")
    desired, ready, updated = (
        _n(st.get("desiredNumberScheduled")),
        _n(st.get("numberReady")),
        _n(st.get("updatedNumberScheduled")),
    )
    # numberAvailable counts a ready pod only after spec.minReadySeconds, numberReady does not.
    # https://kubernetes.io/docs/reference/kubernetes-api/workload-resources/daemon-set-v1/#DaemonSetStatus
    avail = _n(st.get("numberAvailable"))
    summary = f"{avail}/{desired} available, {updated} updated"
    if _generation_pending(obj):
        return Status(PROGRESSING, "waiting for the controller to see the new spec")
    # With OnDelete the controller replaces pods only after a user deletes them, so updatedNumberScheduled stays low
    # on a healthy DaemonSet and is not checked.
    # https://kubernetes.io/docs/tasks/manage-daemon/update-daemon-set/#daemonset-update-strategy
    strategy = (section(section(obj, "spec"), "updateStrategy")).get("type", "RollingUpdate")
    if ready < desired or avail < desired or (strategy != "OnDelete" and updated < desired):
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
    # A suspended Job creates no pods until spec.suspend is cleared, usually by a controller such as Kueue.
    # https://kubernetes.io/docs/concepts/workloads/controllers/job/#suspending-a-job
    if section(obj, "spec").get("suspend") is True:
        summary += ", suspended (spec.suspend is true)"
    return Status(PROGRESSING, summary)


def _pod(obj: dict) -> Status:
    st = section(obj, "status")
    phase = st.get("phase", "Unknown")
    if phase == "Succeeded":
        return Status(READY, "pod completed")
    if phase == "Failed":
        return Status(FAILED, "pod failed", st.get("reason", ""))
    cs = readiness_containers(obj)
    ready = sum(1 for c in cs if c.get("ready"))
    summary = f"{phase}, {ready}/{len(cs)} containers ready"
    if phase == "Running" and condition(obj, "Ready").get("status") == "True":
        return Status(READY, summary)
    return Status(PROGRESSING, summary)


def _rollout(obj: dict) -> Status:
    """Argo Rollouts. status.phase is Healthy, Progressing, Paused or Degraded (RolloutPhase in
    pkg/apis/rollouts/v1alpha1/types.go). The type comment on status.observedGeneration says to rely on the phase only
    when it equals metadata.generation. Available stays True while a rollout is paused or degraded, so it is not used.
    """
    phase = section(obj, "status").get("phase")
    if not isinstance(phase, str) or not phase:
        return _generic(obj)
    if _generation_pending(obj):
        return Status(PROGRESSING, "waiting for the controller to see the new spec")
    message = section(obj, "status").get("message")
    detail = f": {message}" if isinstance(message, str) and message else ""
    if phase == "Healthy":
        return Status(READY, "phase=Healthy")
    if phase == "Degraded":
        return Status(FAILED, f"phase=Degraded{detail}", "Degraded")
    return Status(PROGRESSING, f"phase={phase}{detail}")


def _generic(obj: dict) -> Status:
    """Rules for a custom resource, from the documented status fields of common controllers.

    Flux: Ready, Stalled and Reconciling conditions (https://fluxcd.io/flux/components/kustomize/kustomizations/).
    kstatus reads observedGeneration before the conditions
    (https://github.com/kubernetes-sigs/cli-utils/blob/master/pkg/kstatus/README.md), so a Stalled condition left from
    an older generation is not a failure of the new spec.
    Crossplane: Ready and Synced; Synced=False means the last reconcile failed, with the error in the message
    (https://docs.crossplane.io/latest/managed-resources/managed-resources/#conditions).
    cert-manager: every condition carries observedGeneration (see _stale).
    """
    st = section(obj, "status")
    if _generation_pending(obj):
        return Status(PROGRESSING, "waiting for the controller to see the new spec")
    for bad in ("Failed", "Stalled"):
        cond = condition(obj, bad)
        if cond.get("status") == "True" and not _stale(obj, cond):
            return Status(FAILED, f"{bad}={cond.get('reason', 'True')}", cond.get("reason", ""))
    for good in ("Ready", "Available"):
        cond = condition(obj, good)
        if cond:
            if _stale(obj, cond):
                return Status(PROGRESSING, "waiting for the controller to see the new spec")
            if cond.get("status") == "True":
                synced = condition(obj, "Synced")
                if synced.get("status") == "False" and not _stale(obj, synced):
                    return Status(PROGRESSING, f"Synced=False ({synced.get('reason') or 'no reason'})")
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


def effective_kind(obj: dict) -> str:
    """The kind that selects a built-in rule. A resource is identified by group and kind, so a custom resource named
    Job (batch.volcano.sh) does not take the rule of the batch/v1 Job.
    https://kubernetes.io/docs/reference/using-api/api-concepts/#resource-uris
    """
    kind = obj.get("kind")
    if not isinstance(kind, str):
        return ""
    group = api_group(obj)
    if kind in _BY_KIND:
        return kind if not group or group in BUILTIN_GROUPS else ""
    if kind == "Rollout" and group == "argoproj.io":
        return kind
    return ""


def evaluate(obj: dict) -> Status:
    kind = effective_kind(obj)
    if kind == "Rollout":
        return _rollout(obj)
    return _BY_KIND.get(kind, _generic)(obj)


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
    kind = effective_kind(obj)
    if kind in _BY_KIND or kind == "Rollout":
        return True
    group = api_group(obj)
    if not group or group in BUILTIN_GROUPS:
        return False
    return any(condition(obj, name) for name in ("Ready", "Available"))


def builtin_without_rule(obj: dict) -> bool:
    """Whether obj is a built-in kind (core or a Kubernetes API group) that has no rule in _BY_KIND."""
    return not effective_kind(obj) and (not api_group(obj) or api_group(obj) in BUILTIN_GROUPS)


def single_resource_rule(obj: dict) -> Optional[Status]:
    """Readiness for a built-in kind that has no rule in _BY_KIND, used only when one resource is named.

    A PersistentVolumeClaim is ready when it is Bound and a Namespace when it is Active. Manifest mode does not use
    this: a claim with volumeBindingMode WaitForFirstConsumer stays Pending until a pod uses it, which a wait for the
    whole file could never end. None means kwait has no rule for the kind.
    https://kubernetes.io/docs/concepts/storage/persistent-volumes/#phase
    https://kubernetes.io/docs/concepts/overview/working-with-objects/namespaces/
    """
    phase = section(obj, "status").get("phase")
    phase = phase if isinstance(phase, str) else "unknown"
    kind = obj.get("kind")
    if kind == "PersistentVolumeClaim":
        if phase == "Bound":
            return Status(READY, "claim is Bound")
        if phase == "Lost":
            return Status(FAILED, "claim is Lost", "Lost")
        return Status(PROGRESSING, f"claim phase is {phase}")
    if kind == "Namespace":
        return (
            Status(READY, "namespace is Active")
            if phase == "Active"
            else Status(PROGRESSING, f"namespace phase is {phase}")
        )
    return None
