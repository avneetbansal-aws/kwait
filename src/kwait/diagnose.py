"""Explain, in plain words, why a resource is not ready. Read-only and rule based."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional

from .kube import Kube, KubectlError
from .sanitize import clean
from .status import ENDPOINT_KINDS, WORKLOAD_KINDS, condition

# Lower rank prints first. Hard errors rank above symptoms.
RANK = {
    "quota-exceeded": 10,
    "webhook-denied": 11,
    "policy-denied": 11,
    "pod-security": 12,
    "create-failed": 14,
    "cloud-capacity": 13,
    "vllm-service-links": 19,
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
    rank_override: Optional[int] = None

    def __post_init__(self) -> None:
        # Evidence quotes cluster text, so control characters are removed before anything is printed or stored.
        self.title, self.evidence = clean(self.title), clean(self.evidence)
        self.pods = [clean(p) for p in self.pods]

    @property
    def rank(self) -> int:
        if self.rank_override is not None:
            return self.rank_override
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
    total = re.match(r"\s*\d+/(\d+) nodes", message)
    total_nodes = int(total.group(1)) if total else 0
    for part in parts:
        m = re.match(r"(\d+) (.*)", part.strip())
        count, desc = (int(m.group(1)), m.group(2)) if m else (1, part.strip())
        low = desc.lower()
        message_ev = f"{prefix}: {part.strip()}" if prefix and m else message
        if "insufficient" in low:
            resource = desc.split("Insufficient", 1)[1].strip().rstrip(".") or "resources"
            cause = Cause(
                "insufficient-resources",
                f"No node has enough {resource} for this pod",
                _clip(message_ev),
                [name],
                count,
            )
            if "/" in resource:  # extended resource such as nvidia.com/gpu: the scarcest thing the pod asks for
                cause.rank_override = RANK["insufficient-resources"] - 1
        elif "taint" in low:
            cause = Cause(
                "taints",
                "Every node that fits is tainted and the pod does not tolerate the taint",
                _clip(message_ev),
                [name],
                count,
            )
        elif ("affinity" in low and "volume" not in low) or "selector" in low:
            cause = Cause(
                "affinity", "The node selector or affinity matches no available node", _clip(message_ev), [name], count
            )
        elif "persistentvolumeclaim" in low or "volume" in low or "unbound" in low:
            cause = Cause("pvc-unbound", "A PersistentVolumeClaim is not bound", _clip(message_ev), [name], count)
        else:
            cause = Cause("unschedulable", "The scheduler cannot place the pod", _clip(message_ev), [name], count)
        causes.append(cause)
    if not causes:
        causes.append(Cause("unschedulable", "The scheduler cannot place the pod", _clip(message), [name]))
    taints = [c for c in causes if c.code == "taints"]
    no_nodes = "no nodes available" in message.lower() or bool(re.match(r"\s*0/0 nodes", message))
    # With no nodes at all (node pools scaled to zero), the pod waits for Karpenter to create a node. When no
    # NodePool can create one with the labels the pod requires, it waits forever.
    if no_nodes and not any(c.code == "affinity" for c in causes):
        pools = _nodepools_that_fit(kube, pod)
        if pools is not None and not pools[1]:
            causes.append(
                Cause(
                    "affinity",
                    "The node selector or affinity matches no node, and no NodePool can create one",
                    _clip(
                        f"The cluster has no nodes, and no Karpenter NodePool ({', '.join(pools[0]) or 'none'}) "
                        f"creates nodes the pod fits: it requires {_constraint_text(pod)}. Scheduler: {message}"
                    ),
                    [name],
                )
            )
    if not any(c.code == "pvc-unbound" for c in causes):
        causes += _missing_storage_class(kube, pod, ns)
    # The scheduler stops at the first filter that rejects a node, so when every node is tainted the message never
    # mentions the pod's own node selector. Check the selector against the node labels directly.
    if taints and not any(c.code == "affinity" for c in causes):
        unmatched = _unmatched_node_constraint(kube, pod)
        if unmatched:
            causes.append(
                Cause(
                    "affinity",
                    "The node selector or affinity matches no node in the cluster",
                    _clip(f"No node has the labels the pod requires ({unmatched}). Scheduler: {message}"),
                    [name],
                )
            )
            for c in taints:
                c.title = "Nodes are tainted and the pod does not tolerate the taint"
                c.rank_override = RANK["affinity"] + 1
    # A constraint the pod sets itself explains more than taints on nodes it would not use anyway,
    # unless every node is tainted.
    elif taints and any(c.code == "affinity" for c in causes) and not (total_nodes and taints[0].weight >= total_nodes):
        for c in taints:
            c.title = "Some nodes are tainted and the pod does not tolerate the taint"
            c.rank_override = RANK["affinity"] + 1
    for cause in causes:
        if cause.code == "pvc-unbound" and not cause.evidence.startswith("PersistentVolumeClaim"):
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
                    cause.evidence = clean(
                        f"PersistentVolumeClaim {claim} is Pending (storage class: {sc}). {cause.evidence}"
                    )
                    break
    return causes


SET_OPERATORS = {"In": "in", "NotIn": "notin"}


def _term_selector(node_selector: dict, expressions: list) -> Optional[str]:
    """Turn a nodeSelector plus matchExpressions into a kubectl label selector, or None if it cannot be expressed."""
    parts = [f"{k}={v}" for k, v in sorted(node_selector.items())]
    for expr in expressions:
        key, op, values = expr.get("key", ""), expr.get("operator", ""), expr.get("values") or []
        if not key:
            return None
        if op in SET_OPERATORS and values:
            parts.append(f"{key} {SET_OPERATORS[op]} ({','.join(values)})")
        elif op == "Exists":
            parts.append(key)
        elif op == "DoesNotExist":
            parts.append("!" + key)
        else:  # Gt, Lt and anything newer have no label selector form
            return None
    return ",".join(parts)


def _unmatched_node_constraint(kube: Kube, pod: dict) -> str:
    """Describe the pod's node selector or required node affinity when no node matches it, else return ""."""
    spec = pod.get("spec") or {}
    node_selector = spec.get("nodeSelector") or {}
    required = ((spec.get("affinity") or {}).get("nodeAffinity") or {}).get(
        "requiredDuringSchedulingIgnoredDuringExecution"
    ) or {}
    terms = required.get("nodeSelectorTerms") or []
    if any(t.get("matchFields") for t in terms):
        return ""
    selectors = (
        [_term_selector(node_selector, t.get("matchExpressions") or []) for t in terms]
        if terms
        else [_term_selector(node_selector, [])]
    )
    if None in selectors or "" in selectors:
        return ""
    for sel in selectors:  # terms are ORed: one matching node for any term means the selector is not the problem
        try:
            if kube.get("nodes", "-l", sel).get("items"):
                return ""
        except KubectlError:  # cannot read nodes, so there is nothing to add to the scheduler message
            return ""
    return " or ".join(selectors)


WELL_KNOWN_LABEL_PREFIXES = (
    "kubernetes.io/",
    "beta.kubernetes.io/",
    "topology.kubernetes.io/",
    "node.kubernetes.io/",
    "failure-domain.beta.kubernetes.io/",
    "karpenter.sh/",
    "karpenter.k8s.aws/",
    "eks.amazonaws.com/",
    "topology.k8s.aws/",
)


def _required(pod: dict) -> "tuple[dict, list]":
    spec = pod.get("spec") or {}
    required = ((spec.get("affinity") or {}).get("nodeAffinity") or {}).get(
        "requiredDuringSchedulingIgnoredDuringExecution"
    ) or {}
    return spec.get("nodeSelector") or {}, required.get("nodeSelectorTerms") or []


def _constraint_text(pod: dict) -> str:
    node_selector, terms = _required(pod)
    parts = [f"{k}={v}" for k, v in sorted(node_selector.items())]
    for t in terms:
        sel = _term_selector({}, t.get("matchExpressions") or [])
        if sel:
            parts.append(sel)
    return " and ".join(parts) or "no labels"


def _offers(pool_labels: dict, reqs: dict, key: str, values: Optional[list]) -> Optional[bool]:
    """Can nodes of this pool carry `key` with one of `values` (None means any value)? None when unknown."""
    if key.startswith(WELL_KNOWN_LABEL_PREFIXES):
        return None
    if key in pool_labels:
        return values is None or pool_labels[key] in values
    req = reqs.get(key)
    if not req:
        return False
    op, have = req.get("operator"), req.get("values") or []
    if op == "In":
        return values is None or any(v in have for v in values)
    if op == "Exists":
        return True
    if op == "DoesNotExist":
        return False
    return None  # NotIn, Gt, Lt: leave it to the scheduler


def _tolerates(pod: dict, taints: list) -> bool:
    tolerations = (pod.get("spec") or {}).get("tolerations") or []
    for taint in taints:
        if taint.get("effect") == "PreferNoSchedule":
            continue
        if not any(
            (t.get("operator") == "Exists" and not t.get("key")) or t.get("key") == taint.get("key")
            for t in tolerations
        ):
            return False
    return True


def _pool_fits(pool: dict, pod: dict) -> Optional[bool]:
    template = (pool.get("spec") or {}).get("template") or {}
    labels = (template.get("metadata") or {}).get("labels") or {}
    tspec = template.get("spec") or {}
    if not _tolerates(pod, tspec.get("taints") or []):
        return False
    reqs = {r.get("key"): r for r in tspec.get("requirements") or []}
    node_selector, terms = _required(pod)
    checks = [_offers(labels, reqs, k, [v]) for k, v in node_selector.items()]
    if terms:
        term_results = []
        for t in terms:
            if t.get("matchFields"):
                return None
            res = []
            for e in t.get("matchExpressions") or []:
                op = e.get("operator")
                if op == "In":
                    res.append(_offers(labels, reqs, e.get("key", ""), e.get("values") or []))
                elif op == "Exists":
                    res.append(_offers(labels, reqs, e.get("key", ""), None))
                else:
                    res.append(None)
            term_results.append(False if False in res else (None if None in res else True))
        checks.append(True if True in term_results else (None if None in term_results else False))
    if False in checks:
        return False
    return None if None in checks else True


def _nodepools_that_fit(kube: Kube, pod: dict) -> Optional[tuple]:
    """(pool names, pools that may fit the pod) from Karpenter NodePools, or None when that cannot be decided."""
    node_selector, terms = _required(pod)
    if not node_selector and not terms:
        return None
    try:
        pools = kube.get("nodepools.karpenter.sh").get("items") or []
    except KubectlError:
        return None
    if not pools:
        return None
    names = [p["metadata"]["name"] for p in pools]
    fits = []
    for p in pools:
        result = _pool_fits(p, pod)
        if result is None:
            return None
        if result:
            fits.append(p["metadata"]["name"])
    return names, fits


def _missing_storage_class(kube: Kube, pod: dict, ns: str) -> list:
    """A Pending claim whose storage class does not exist never binds, whatever the scheduler says first."""
    out = []
    for vol in (pod.get("spec") or {}).get("volumes") or []:
        claim = (vol.get("persistentVolumeClaim") or {}).get("claimName")
        if not claim:
            continue
        try:
            pvc = kube.get("pvc", claim, namespace=ns)
        except KubectlError:
            continue
        sc = (pvc.get("spec") or {}).get("storageClassName")
        if (pvc.get("status") or {}).get("phase") != "Pending" or not sc:
            continue
        try:
            kube.get("storageclass", sc)
        except KubectlError as exc:
            if exc.not_found:
                out.append(
                    Cause(
                        "pvc-unbound",
                        "A PersistentVolumeClaim is not bound",
                        f"PersistentVolumeClaim {claim} is Pending and its storage class {sc} does not exist",
                        [pod["metadata"]["name"]],
                    )
                )
    return out


CAPACITY_WORDS = re.compile(r"insufficient\s*(instance\s*)?capacity", re.I)


def _capacity_cause(kube: Kube, pods: list, events: list) -> list:
    """Karpenter and EKS Auto Mode report a cloud capacity shortage on the pod or on the NodeClaim it was nominated for."""
    names = {p["metadata"]["name"] for p in pods}
    claims = set()
    for ev in events:
        if (ev.get("involvedObject") or {}).get("name") in names and ev.get("reason") == "Nominated":
            claims.update(re.findall(r"nodeclaim/([\w.-]+)", ev.get("message", "")))
    related = [e for e in events if (e.get("involvedObject") or {}).get("name") in names | claims]
    for claim in sorted(claims):
        related += [
            e
            for e in kube.items("events", "-A", "--field-selector", f"involvedObject.name={claim}")
            if (e.get("involvedObject") or {}).get("name") == claim
        ]
    messages = []
    for ev in related:
        text = ev.get("message", "")
        if ev.get("reason") == "InsufficientCapacityError" or CAPACITY_WORDS.search(text):
            if text not in messages:
                messages.append(text)
    if not messages:
        return []
    types, zones = [], []
    for text in messages:
        for t in re.findall(r"sufficient ([a-z0-9-]+\.[a-z0-9]+) capacity", text):
            if t not in types:
                types.append(t)
        for z in re.findall(r"\b([a-z]{2}(?:-gov)?-[a-z]+-\d[a-z])\b", text):
            if z not in zones:
                zones.append(z)
    detail = []
    if types:
        detail.append("instance types " + ", ".join(types))
    if zones:
        detail.append("zones " + ", ".join(zones))
    evidence = ("No capacity for " + "; ".join(detail) + ". " if detail else "") + _clip(messages[-1], 220)
    return [
        Cause(
            "cloud-capacity", "The cloud has no capacity for the instance types this pod needs", evidence, sorted(names)
        )
    ]


def _vllm_service_links(kube: Kube, pod: dict, ns: str) -> list:
    spec = pod.get("spec") or {}
    if spec.get("enableServiceLinks") is False:
        return []
    if not any("vllm" in (c.get("image") or "").lower() for c in spec.get("containers") or []):
        return []
    try:
        kube.get("svc", "vllm", namespace=ns)
    except KubectlError:
        return []
    return [
        Cause(
            "vllm-service-links",
            "A Service named vllm breaks vLLM start-up",
            "Service vllm exists in this namespace and the pod does not set enableServiceLinks: false, so Kubernetes "
            "sets VLLM_PORT=tcp://IP:PORT in the container, which vLLM reads as its own port setting and stops. "
            "Set enableServiceLinks: false in the pod spec or rename the Service.",
            [pod["metadata"]["name"]],
        )
    ]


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
            causes.append(
                Cause(
                    "image-pull",
                    "The container image cannot be pulled",
                    _clip(f'container "{cname}" image "{cs.get("image", "")}": {waiting.get("message", reason)}'),
                    [name],
                )
            )
        elif reason in ("CreateContainerConfigError", "CreateContainerError", "RunContainerError"):
            causes.append(
                Cause(
                    "config-error",
                    "The container cannot be created from its configuration",
                    _clip(f'container "{cname}": {waiting.get("message", reason)}'),
                    [name],
                )
            )
        elif (
            reason == "CrashLoopBackOff"
            or (state.get("terminated") or {}).get("exitCode", 0) not in (0, None)
            and _n(cs.get("restartCount")) > 0
        ):
            term = last or state.get("terminated") or {}
            if term.get("reason") == "OOMKilled":
                limit = ((specs.get(cname) or {}).get("resources") or {}).get("limits", {}).get("memory", "not set")
                causes.append(
                    Cause(
                        "oom-killed",
                        "The container ran out of memory and was killed",
                        f'container "{cname}" was OOMKilled (exit code {term.get("exitCode", "?")}, memory limit {limit}, restarts {cs.get("restartCount", 0)})',
                        [name],
                    )
                )
            elif term.get("exitCode") == 137 and ((specs.get(cname) or {}).get("resources") or {}).get(
                "limits", {}
            ).get("memory"):
                limit = specs[cname]["resources"]["limits"]["memory"]
                causes.append(
                    Cause(
                        "oom-killed",
                        "The container was killed with SIGKILL and most likely ran out of memory",
                        f'container "{cname}" exited with code 137 (reason: {term.get("reason", "unknown")}) and has a memory limit of {limit}, restarts {cs.get("restartCount", 0)}',
                        [name],
                    )
                )
            else:
                causes.append(
                    Cause(
                        "crash-loop",
                        "The container keeps crashing",
                        f'container "{cname}" last exit: {term.get("reason", "unknown")} (exit code {term.get("exitCode", "?")}), restarts {cs.get("restartCount", 0)}',
                        [name],
                    )
                )
    if causes:
        return causes
    # All containers run but at least one is not ready: look at the readiness probe.
    not_ready = [
        cs
        for cs in status.get("containerStatuses") or []
        if not cs.get("ready") and "running" in (cs.get("state") or {})
    ]
    if status.get("phase") == "Running" and not_ready:
        cname = not_ready[0].get("name", "?")
        fail = [
            e
            for e in events
            if e.get("reason") == "Unhealthy"
            and (e.get("involvedObject") or {}).get("name") == name
            and "Readiness" in e.get("message", "")
        ]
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
            out.append(
                Cause(
                    "readiness-gate",
                    "The pod is Ready but a readiness gate is not met",
                    _clip(f"{gate.get('conditionType')}: {detail}"),
                    [name],
                )
            )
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


def diagnose(
    kube: Kube, obj: dict, namespace: str, check_endpoints: bool = False, pods_ready: Optional[bool] = None
) -> list:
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
    events = [
        e for e in kube.items("events", namespace=namespace) if (e.get("involvedObject") or {}).get("name") in names
    ]

    causes = []
    if kind in WORKLOAD_KINDS or kind == "Job":
        causes += _create_failure_causes(obj, replicasets, events)
    if kind == "Job":
        failed = condition(obj, "Failed")
        if failed.get("status") == "True":
            causes.append(
                Cause(
                    "job-failed",
                    f"The job failed ({failed.get('reason', 'unknown')})",
                    _clip(failed.get("message", "")),
                )
            )
    for pod in pods:
        if (pod.get("status") or {}).get("phase") in ("Succeeded",):
            continue
        causes += _scheduling_causes(pod, kube, namespace)
        found = _container_causes(pod, events)
        if any(c.code == "crash-loop" for c in found):
            found += _vllm_service_links(kube, pod, namespace)
        causes += found
        causes += _gate_causes(pod)
    if any(c.code in ("insufficient-resources", "unschedulable", "affinity", "taints") for c in causes):
        causes += _capacity_cause(kube, pods, events)
    if kind == "Deployment":
        prog = condition(obj, "Progressing")
        if prog.get("reason") == "ProgressDeadlineExceeded":
            causes.append(
                Cause("progress-deadline", "The rollout exceeded its progress deadline", _clip(prog.get("message", "")))
            )
    if kind not in WORKLOAD_KINDS and kind not in ("Pod", "Job"):
        for ctype in ("Ready", "Available"):
            cond = condition(obj, ctype)
            if cond and cond.get("status") != "True":
                detail = cond.get("message") or cond.get("reason") or "no detail reported"
                causes.append(
                    Cause(
                        "condition-false",
                        f"The {ctype} condition is {cond.get('status')} ({cond.get('reason', 'no reason')})",
                        _clip(detail),
                    )
                )
    if check_endpoints and kind in ENDPOINT_KINDS and pods_ready:
        for sname, _ in endpoint_problems(kube, obj, namespace):
            causes.append(
                Cause(
                    "no-endpoints",
                    f"Pods are Ready but Service {sname} has no ready endpoints",
                    f"Service {sname} selects these pods, yet its EndpointSlices list 0 ready endpoints",
                )
            )

    merged = {}
    for cause in causes:
        key = (
            (cause.code, cause.title)
            if cause.code in CREATE_FAILURE_CODES
            else (cause.code, cause.title, cause.evidence)
        )
        if key in merged:
            merged[key].pods += [p for p in cause.pods if p not in merged[key].pods]
            merged[key].weight += cause.weight
        else:
            merged[key] = cause
    return sorted(merged.values(), key=lambda c: (c.rank, -c.weight, -len(c.pods)))
