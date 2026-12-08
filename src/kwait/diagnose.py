"""Explain, in plain words, why a resource is not ready. Read-only and rule based."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional

from .kube import Kube, KubectlError
from .status import ENDPOINT_KINDS, WORKLOAD_KINDS, condition

# Lower rank prints first. Hard errors rank above symptoms.
RANK = {
    "quota-exceeded": 10,
    "webhook-denied": 11,
    "policy-denied": 11,
    "pod-security": 12,
    "create-failed": 14,
    "job-failed": 15,
    "image-pull": 20,
    "config-error": 21,
    "oom-killed": 22,
    "crash-loop": 25,
    "insufficient-resources": 30,
    "taints": 31,
    "affinity": 32,
    "pvc-unbound": 33,
    "unschedulable": 39,
    "probe-failing": 40,
    "readiness-gate": 45,
    "no-endpoints": 50,
    "condition-false": 60,
    "progress-deadline": 80,
    "llm-auth": 10,
    "llm-model-missing": 20,
    "llm-error": 25,
    "llm-empty": 26,
    "llm-loading": 30,
    "llm-slow": 35,
    "llm-unreachable": 40,
}


@dataclass
class Cause:
    code: str
    title: str
    evidence: str
    pods: list = field(default_factory=list)
    weight: int = 1

    @property
    def rank(self) -> int:
        return RANK.get(self.code, 70)

    def as_dict(self) -> dict:
        return {"code": self.code, "title": self.title, "evidence": self.evidence, "pods": self.pods}


def _selector(obj: dict) -> str:
    match = ((obj.get("spec") or {}).get("selector") or {}).get("matchLabels") or {}
    return ",".join(f"{k}={v}" for k, v in sorted(match.items()))


def _clip(text: str, limit: int = 300) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= limit else text[: limit - 3] + "..."


def _scheduling_causes(pod: dict, kube: Kube, ns: str) -> list:
    name = pod["metadata"]["name"]
    cond = condition(pod, "PodScheduled")
    if cond.get("status") != "False" or cond.get("reason") != "Unschedulable":
        return []
    message = cond.get("message", "")
    causes = []
    body = message.split(": ", 1)[1] if "nodes are available" in message and ": " in message else message
    body = re.split(r"\. ", body, maxsplit=1)[0]
    parts = re.split(r", (?=\d+ )", body)
    prefix = message.split(": ", 1)[0] if "nodes are available" in message else ""
    for part in parts:
        m = re.match(r"(\d+) (.*)", part.strip())
        count, desc = (int(m.group(1)), m.group(2)) if m else (1, part.strip())
        low = desc.lower()
        message_ev = f"{prefix}: {part.strip()}" if prefix and m else message
        if "insufficient" in low:
            resource = desc.split("Insufficient", 1)[1].strip().rstrip(".") or "resources"
            cause = Cause("insufficient-resources", f"No node has enough {resource} for this pod", _clip(message_ev), [name], count)
        elif "taint" in low:
            cause = Cause("taints", "Every node that fits is tainted and the pod does not tolerate the taint", _clip(message_ev), [name], count)
        elif ("affinity" in low and "volume" not in low) or "selector" in low:
            cause = Cause("affinity", "The node selector or affinity matches no available node", _clip(message_ev), [name], count)
        elif "persistentvolumeclaim" in low or "volume" in low or "unbound" in low:
            cause = Cause("pvc-unbound", "A PersistentVolumeClaim is not bound", _clip(message_ev), [name], count)
        else:
            cause = Cause("unschedulable", "The scheduler cannot place the pod", _clip(message_ev), [name], count)
        causes.append(cause)
    if not causes:
        causes.append(Cause("unschedulable", "The scheduler cannot place the pod", _clip(message), [name]))
    for cause in causes:
        if cause.code == "pvc-unbound":
            for vol in (pod.get("spec") or {}).get("volumes") or []:
                claim = (vol.get("persistentVolumeClaim") or {}).get("claimName")
                if not claim:
                    continue
                try:
                    pvc = kube.get("pvc", claim, namespace=ns)
                except KubectlError:
                    continue
                if (pvc.get("status") or {}).get("phase") == "Pending":
                    sc = (pvc.get("spec") or {}).get("storageClassName") or "none set"
                    cause.evidence = f"PersistentVolumeClaim {claim} is Pending (storage class: {sc}). {cause.evidence}"
                    break
    return causes


def _probe_text(container: dict) -> str:
    probe = container.get("readinessProbe") or {}
    if "httpGet" in probe:
        http = probe["httpGet"]
        return f"HTTP GET {http.get('path', '/')} on port {http.get('port')}"
    if "tcpSocket" in probe:
        return f"TCP connect to port {probe['tcpSocket'].get('port')}"
    if "grpc" in probe:
        return f"gRPC check on port {probe['grpc'].get('port')}"
    if "exec" in probe:
        return "exec command " + " ".join(probe["exec"].get("command") or [])
    return ""


def _container_causes(pod: dict, events: list) -> list:
    name = pod["metadata"]["name"]
    status = pod.get("status") or {}
    specs = {c["name"]: c for c in (pod.get("spec") or {}).get("containers") or []}
    causes = []
    all_statuses = (status.get("initContainerStatuses") or []) + (status.get("containerStatuses") or [])
    for cs in all_statuses:
        cname = cs.get("name", "?")
        state = cs.get("state") or {}
        waiting = state.get("waiting") or {}
        reason = waiting.get("reason", "")
        last = (cs.get("lastState") or {}).get("terminated") or {}
        if reason in ("ErrImagePull", "ImagePullBackOff", "InvalidImageName"):
            causes.append(Cause("image-pull", "The container image cannot be pulled", _clip(f'container "{cname}" image "{cs.get("image", "")}": {waiting.get("message", reason)}'), [name]))
        elif reason in ("CreateContainerConfigError", "CreateContainerError", "RunContainerError"):
            causes.append(Cause("config-error", "The container cannot be created from its configuration", _clip(f'container "{cname}": {waiting.get("message", reason)}'), [name]))
        elif reason == "CrashLoopBackOff" or (state.get("terminated") or {}).get("exitCode", 0) not in (0, None) and _n(cs.get("restartCount")) > 0:
            term = last or state.get("terminated") or {}
            if term.get("reason") == "OOMKilled":
                limit = ((specs.get(cname) or {}).get("resources") or {}).get("limits", {}).get("memory", "not set")
                causes.append(Cause("oom-killed", "The container ran out of memory and was killed", f'container "{cname}" was OOMKilled (exit code {term.get("exitCode", "?")}, memory limit {limit}, restarts {cs.get("restartCount", 0)})', [name]))
            elif term.get("exitCode") == 137 and ((specs.get(cname) or {}).get("resources") or {}).get("limits", {}).get("memory"):
                limit = specs[cname]["resources"]["limits"]["memory"]
                causes.append(Cause("oom-killed", "The container was killed with SIGKILL and most likely ran out of memory", f'container "{cname}" exited with code 137 (reason: {term.get("reason", "unknown")}) and has a memory limit of {limit}, restarts {cs.get("restartCount", 0)}', [name]))
            else:
                causes.append(Cause("crash-loop", "The container keeps crashing", f'container "{cname}" last exit: {term.get("reason", "unknown")} (exit code {term.get("exitCode", "?")}), restarts {cs.get("restartCount", 0)}', [name]))
    if causes:
        return causes
    # All containers run but at least one is not ready: look at the readiness probe.
    not_ready = [cs for cs in status.get("containerStatuses") or [] if not cs.get("ready") and "running" in (cs.get("state") or {})]
    if status.get("phase") == "Running" and not_ready:
        cname = not_ready[0].get("name", "?")
        fail = [e for e in events if e.get("reason") == "Unhealthy" and (e.get("involvedObject") or {}).get("name") == name and "Readiness" in e.get("message", "")]
        probe = _probe_text(specs.get(cname) or {})
        if fail:
            last_event = sorted(fail, key=lambda e: e.get("lastTimestamp") or e.get("eventTime") or "")[-1]
            evidence = f'container "{cname}" ({probe or "probe"}): {_clip(last_event.get("message", ""))}'
        else:
            evidence = f'container "{cname}" is running but not Ready' + (f" ({probe})" if probe else "")
        causes.append(Cause("probe-failing", "The readiness probe is failing", evidence, [name]))
    return causes


def _n(value) -> int:
    return int(value or 0)


def _gate_causes(pod: dict) -> list:
    gates = (pod.get("spec") or {}).get("readinessGates") or []
    status = pod.get("status") or {}
    if not gates or not all(cs.get("ready") for cs in status.get("containerStatuses") or [{}]):
        return []
    name = pod["metadata"]["name"]
    out = []
    for gate in gates:
        cond = condition(pod, gate.get("conditionType", ""))
        if cond.get("status") != "True":
            detail = cond.get("message") or cond.get("reason") or "condition not reported yet"
            out.append(Cause("readiness-gate", "The pod is Ready but a readiness gate is not met", _clip(f'{gate.get("conditionType")}: {detail}'), [name]))
    return out


CREATE_FAILURE_CODES = {"quota-exceeded", "webhook-denied", "policy-denied", "pod-security", "create-failed"}


def _create_failure_causes(owner: dict, replicasets: list, events: list) -> list:
    messages = []
    for rs in replicasets:
        if _n((rs.get("spec") or {}).get("replicas")) == 0:
            continue
        cond = condition(rs, "ReplicaFailure")
        if cond.get("status") == "True":
            messages.append(cond.get("message", ""))
    for ev in events:
        if ev.get("reason") == "FailedCreate":
            messages.append(ev.get("message", ""))
    causes = []
    for msg in messages:
        msg = msg.removeprefix("Error creating: ")
        low = msg.lower()
        if "exceeded quota" in low:
            causes.append(Cause("quota-exceeded", "A ResourceQuota blocks creating pods", _clip(msg)))
        elif "validatingadmissionpolicy" in low:
            causes.append(Cause("policy-denied", "An admission policy denied creating pods", _clip(msg)))
        elif "admission webhook" in low:
            causes.append(Cause("webhook-denied", "An admission webhook denied creating pods", _clip(msg)))
        elif "violates podsecurity" in low:
            causes.append(Cause("pod-security", "Pod Security Admission rejected the pod", _clip(msg)))
        else:
            causes.append(Cause("create-failed", "The controller cannot create pods", _clip(msg)))
    return causes


def ready_endpoint_count(slices: list) -> int:
    total = 0
    for sl in slices:
        for ep in sl.get("endpoints") or []:
            if (ep.get("conditions") or {}).get("ready") is not False:
                total += 1
    return total


def endpoint_problems(kube: Kube, obj: dict, ns: str) -> list:
    """Return (service name, ready endpoint count) for every Service that selects this resource and has none."""
    kind = obj.get("kind")
    if kind == "Pod":
        labels = (obj.get("metadata") or {}).get("labels") or {}
    else:
        labels = (((obj.get("spec") or {}).get("template") or {}).get("metadata") or {}).get("labels") or {}
    if not labels:
        return []
    problems = []
    for svc in kube.items("svc", namespace=ns):
        selector = (svc.get("spec") or {}).get("selector") or {}
        if not selector or any(labels.get(k) != v for k, v in selector.items()):
            continue
        sname = svc["metadata"]["name"]
        slices = kube.items("endpointslices", "-l", f"kubernetes.io/service-name={sname}", namespace=ns)
        count = ready_endpoint_count(slices)
        if count == 0:
            problems.append((sname, count))
    return problems


def diagnose(kube: Kube, obj: dict, namespace: str, check_endpoints: bool = False, pods_ready: Optional[bool] = None) -> list:
    """Return causes, most likely first."""
    kind = obj.get("kind", "")
    meta = obj.get("metadata") or {}
    name = meta.get("name", "")
    pods, replicasets = [], []
    if kind == "Pod":
        pods = [obj]
    elif kind in WORKLOAD_KINDS or kind == "Job":
        sel = _selector(obj)
        if sel:
            pods = kube.items("pods", "-l", sel, namespace=namespace)
            if kind == "Deployment":
                replicasets = kube.items("rs", "-l", sel, namespace=namespace)
    names = {name} | {p["metadata"]["name"] for p in pods} | {r["metadata"]["name"] for r in replicasets}
    events = [e for e in kube.items("events", namespace=namespace) if (e.get("involvedObject") or {}).get("name") in names]

    causes = []
    if kind in WORKLOAD_KINDS or kind == "Job":
        causes += _create_failure_causes(obj, replicasets, events)
    if kind == "Job":
        failed = condition(obj, "Failed")
        if failed.get("status") == "True":
            causes.append(Cause("job-failed", f"The job failed ({failed.get('reason', 'unknown')})", _clip(failed.get("message", ""))))
    for pod in pods:
        if (pod.get("status") or {}).get("phase") in ("Succeeded",):
            continue
        causes += _scheduling_causes(pod, kube, namespace)
        causes += _container_causes(pod, events)
        causes += _gate_causes(pod)
    if kind == "Deployment":
        prog = condition(obj, "Progressing")
        if prog.get("reason") == "ProgressDeadlineExceeded":
            causes.append(Cause("progress-deadline", "The rollout exceeded its progress deadline", _clip(prog.get("message", ""))))
    if kind not in WORKLOAD_KINDS and kind not in ("Pod", "Job"):
        for ctype in ("Ready", "Available"):
            cond = condition(obj, ctype)
            if cond and cond.get("status") != "True":
                detail = cond.get("message") or cond.get("reason") or "no detail reported"
                causes.append(Cause("condition-false", f"The {ctype} condition is {cond.get('status')} ({cond.get('reason', 'no reason')})", _clip(detail)))
    if check_endpoints and kind in ENDPOINT_KINDS and pods_ready:
        for sname, _ in endpoint_problems(kube, obj, namespace):
            causes.append(Cause("no-endpoints", f"Pods are Ready but Service {sname} has no ready endpoints", f"Service {sname} selects these pods, yet its EndpointSlices list 0 ready endpoints"))

    merged = {}
    for cause in causes:
        key = (cause.code, cause.title) if cause.code in CREATE_FAILURE_CODES else (cause.code, cause.title, cause.evidence)
        if key in merged:
            merged[key].pods += [p for p in cause.pods if p not in merged[key].pods]
            merged[key].weight += cause.weight
        else:
            merged[key] = cause
    return sorted(merged.values(), key=lambda c: (c.rank, -c.weight, -len(c.pods)))
