"""Preflight for extended resources such as nvidia.com/gpu. Read-only: kubectl get only.

Question answered: can the pod be placed, because a node has the resource free or because a Karpenter NodePool can
create a node that has it? The rule for NodePools and its limits are written in the README.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from typing import Callable, Optional

from .diagnose import Cause, _clip, _involved, _name, _pool_fits, _selector, _tolerates
from .kube import Kube, KubectlError
from .sanitize import clean
from .status import WORKLOAD_KINDS, dicts, section
from .waiter import EXIT_ERROR, EXIT_FAILED, EXIT_READY, Result

PLAIN_RESOURCES = {"cpu", "memory", "ephemeral-storage", "storage", "pods"}
PREFLIGHT_KINDS = WORKLOAD_KINDS | {"Pod", "Job"}

# Which instance categories and families carry the accelerator behind a resource name, on AWS Karpenter providers
# only (Karpenter on AWS and EKS Auto Mode). Another provider, or a cloud that reuses these labels with other
# meanings, needs its own table. Each row: (name used in evidence, categories, family pattern).
# Sources: the EC2 accelerated computing instance list, https://docs.aws.amazon.com/ec2/latest/instancetypes/ac.html
# and the Karpenter well-known labels, https://karpenter.sh/docs/concepts/scheduling/ (instance-category is the letters
# before the generation number).
#   g, gr, p   NVIDIA GPUs (G4dn, G5, G6, G6e, Gr6, P4d, P5, P6 ...)
#   inf, trn   AWS Inferentia and Trainium (Inf1, Inf2, Trn1, Trn2 ...), exposed as aws.amazon.com/neuron(core)
#   dl         Habana Gaudi (DL1), exposed as habana.ai/gaudi
# Categories that are not listed (c, m, r, t, i, d, x, z, a, u, hpc, mac, f, vt ...) have no instance type with these
# accelerators.
ACCELERATORS = {
    "nvidia.com/gpu": ("GPU", {"g", "gr", "p"}, re.compile(r"^(?:g|gr|p)\d")),
    "aws.amazon.com/neuron": ("Neuron", {"inf", "trn"}, re.compile(r"^(?:inf|trn)\d")),
    "aws.amazon.com/neuroncore": ("Neuron", {"inf", "trn"}, re.compile(r"^(?:inf|trn)\d")),
    "habana.ai/gaudi": ("Gaudi", {"dl"}, re.compile(r"^dl\d")),
}
# EKS Auto Mode names its labels eks.amazonaws.com/..., Karpenter on AWS uses karpenter.k8s.aws/...
LABEL_PREFIXES = ("eks.amazonaws.com/", "karpenter.k8s.aws/")
CATEGORY_KEYS = tuple(p + "instance-category" for p in LABEL_PREFIXES)
FAMILY_KEYS = tuple(p + "instance-family" for p in LABEL_PREFIXES)
TYPE_KEYS = ("node.kubernetes.io/instance-type", "karpenter.k8s.aws/instance-type")
GPU_COUNT_KEYS = tuple(p + "instance-gpu-count" for p in LABEL_PREFIXES)
GPU_ATTRIBUTE_KEYS = tuple(
    p + "instance-gpu-" + attr for p in LABEL_PREFIXES for attr in ("count", "name", "manufacturer", "memory")
)
NO_INSTANCE_TYPE = re.compile(r"no instance type", re.I)
NO_KARPENTER = ("doesn't have a resource type", "could not find the requested resource", "no matches for kind")


@dataclass
class Verdict:
    resource: str
    state: str  # placeable, busy, unobtainable, undecided
    detail: str  # one line for people
    cause: Optional[Cause] = None


@dataclass
class _Pool:
    name: str
    answer: str  # yes, no, unknown
    text: str
    categories: str = ""
    verb: str = "cannot be used:"  # follows "NodePool NAME" when the pool is refused


def _quantity(value) -> int:
    try:
        return int(str(value))
    except (TypeError, ValueError):
        return 0


def _container_requests(container: dict) -> dict:
    out = {}
    resources = section(container, "resources")
    for source in ("limits", "requests"):  # extended resources are set in limits, and requests must equal them
        for key, value in section(resources, source).items():
            if key in PLAIN_RESOURCES or key.startswith(("hugepages-", "requests.")):
                continue
            qty = _quantity(value)
            if qty > out.get(key, 0):
                out[key] = qty
    return out


def extended_requests(pod: dict) -> dict:
    """Extended resources the pod needs: the larger of the app containers added together and the biggest init container."""
    spec = section(pod, "spec")
    total: dict = {}
    for c in dicts(spec, "containers"):
        for key, qty in _container_requests(c).items():
            total[key] = total.get(key, 0) + qty
    for c in dicts(spec, "initContainers"):
        for key, qty in _container_requests(c).items():
            total[key] = max(total.get(key, 0), qty)
    return total


def _node_ok(node: dict, pod: dict) -> bool:
    if section(node, "spec").get("unschedulable"):
        return False
    labels = section(node, "metadata").get("labels") or {}
    if any(labels.get(k) != v for k, v in section(section(pod, "spec"), "nodeSelector").items()):
        return False
    return _tolerates(pod, dicts(section(node, "spec"), "taints"))


def _used(pods: list, node_name: str, resource: str) -> int:
    used = 0
    for p in pods:
        spec = section(p, "spec")
        if spec.get("nodeName") != node_name or section(p, "status").get("phase") in ("Succeeded", "Failed"):
            continue
        used += extended_requests(p).get(resource, 0)
    return used


def _req_values(req: dict) -> list:
    return [str(v) for v in req.get("values") or []]


def _first(reqs: dict, keys: tuple) -> dict:
    """The requirement under the first of these label keys that the NodePool sets."""
    return next((reqs[k] for k in keys if k in reqs), {})


def _category_text(reqs: dict) -> str:
    req = _first(reqs, CATEGORY_KEYS)
    if not req:
        return "no instance category requirement"
    op = req.get("operator")
    if op == "In":
        return "instance categories " + ", ".join(sorted(_req_values(req)))
    if op == "NotIn":
        return "all instance categories except " + ", ".join(sorted(_req_values(req)))
    return f"instance category requirement {op}"


def _pool_answer(pool: dict, pod: dict, resource: str, qty: int) -> _Pool:
    """Whether this NodePool can create a node that has the resource. See the README for the rule."""
    name = _name(pool)
    template = section(section(pool, "spec"), "template")
    tspec = section(template, "spec")
    reqs = {r.get("key"): r for r in dicts(tspec, "requirements") if isinstance(r.get("key"), str)}
    cats = _category_text(reqs)
    if not _tolerates(pod, dicts(tspec, "taints")):
        return _Pool(name, "no", "its taints are not tolerated by the pod", cats)
    if _pool_fits(pool, pod) is False:
        return _Pool(name, "no", "the pod's node selector or affinity matches no node it can create", cats)
    limit = section(section(pool, "spec"), "limits").get(resource)
    if limit is not None:
        used = _quantity(section(section(pool, "status"), "resources").get(resource))
        if used + qty > _quantity(limit):
            return _Pool(name, "no", f"its limit of {limit} {resource} is used up ({used} in use)", cats)
    if resource not in ACCELERATORS:
        return _Pool(name, "unknown", f"kwait has no rule for {resource}", cats)
    label, gpu_cats, family = ACCELERATORS[resource]
    # Requirements that name the accelerator or an instance group decide first.
    count = _first(reqs, GPU_COUNT_KEYS)
    if resource == "nvidia.com/gpu" and count:
        op, vals = count.get("operator"), _req_values(count)
        if op == "DoesNotExist" or (op == "In" and not any(_quantity(v) >= qty for v in vals)):
            return _Pool(name, "no", "its instance-gpu-count requirement excludes GPU instance types", cats)
    if resource == "nvidia.com/gpu":
        for key in GPU_ATTRIBUTE_KEYS:
            if reqs.get(key, {}).get("operator") == "DoesNotExist":
                return _Pool(name, "no", f"its {key} requirement excludes GPU instance types", cats)
    cat = _first(reqs, CATEGORY_KEYS)
    if cat and cat.get("operator") == "In" and not gpu_cats & set(_req_values(cat)):
        allowed = ", ".join(sorted(_req_values(cat)))
        return _Pool(name, "no", f"instance categories {allowed}, which have no {label} instance types", "", "allows")
    if cat and cat.get("operator") == "NotIn" and gpu_cats <= set(_req_values(cat)):
        return _Pool(
            name, "no", f"it excludes {', '.join(sorted(gpu_cats))}, the categories that have {resource}", cats
        )
    fam = _first(reqs, FAMILY_KEYS)
    if fam and fam.get("operator") == "In" and not any(family.match(v) for v in _req_values(fam)):
        allowed = ", ".join(sorted(_req_values(fam)))
        return _Pool(name, "no", f"instance families {allowed}, which have no {label} instance types", "", "allows")
    for key in TYPE_KEYS:
        typ = reqs.get(key)
        if typ and typ.get("operator") == "In" and not any(family.match(v.split(".")[0]) for v in _req_values(typ)):
            return _Pool(name, "no", f"none of the instance types in {key} has {resource}", cats)
    explicit = resource == "nvidia.com/gpu" and any(
        reqs.get(k, {}).get("operator") in ("In", "Exists", "Gt") for k in GPU_ATTRIBUTE_KEYS
    )
    if explicit:
        return _Pool(name, "yes", "its requirements name GPU instance types", cats)
    return _Pool(
        name,
        "yes",
        "its requirements do not rule out GPU instance types, so Karpenter may pick one that has the resource",
        cats,
    )


def _no_karpenter(exc: KubectlError) -> bool:
    text = str(exc).lower()
    return any(s in text for s in NO_KARPENTER) or (exc.not_found and "nodepool" in text)


def _karpenter_event(events: list, resource: str) -> str:
    for ev in sorted(events, key=lambda e: e.get("lastTimestamp") or e.get("eventTime") or "", reverse=True):
        text = ev.get("message") or ""
        if NO_INSTANCE_TYPE.search(text) and (resource in text or "enough resources" in text):
            return _clip(text, 260)
    return ""


def check_resource(
    kube: Kube, pod: dict, resource: str, qty: int, events: list, nodes: list, running: Optional[list]
) -> Verdict:
    """`running` lists the pods of every namespace, or None when they cannot be read (then nothing counts as used)."""
    pname = _name(pod)
    has, free_on, eligible = 0, [], 0
    for n in nodes:
        alloc = _quantity(section(section(n, "status"), "allocatable").get(resource))
        if alloc < qty:
            continue
        has += 1
        if not _node_ok(n, pod):
            continue
        eligible += 1
        free = alloc - (_used(running, _name(n), resource) if running is not None else 0)
        if free >= qty:
            free_on.append(_name(n))
    if free_on:
        return Verdict(resource, "placeable", f"node {free_on[0]} has {qty} {resource} free")
    try:
        pool_items = kube.get("nodepools.karpenter.sh").get("items") or []
        karpenter = True
    except KubectlError as exc:
        if not _no_karpenter(exc):
            return Verdict(resource, "undecided", f"NodePools could not be read ({clean(str(exc))[:120]})")
        pool_items, karpenter = [], False
    pools = [_pool_answer(p, pod, resource, qty) for p in pool_items if isinstance(p, dict)]
    event = _karpenter_event(events, resource) if karpenter else ""
    usable = [p for p in pools if p.answer == "yes"]
    maybe = [p for p in pools if p.answer == "unknown"]
    if (usable or maybe) and not event:
        if usable:
            return Verdict(
                resource, "placeable", f"no node has {resource} free, NodePool {usable[0].name} can create one"
            )
        return Verdict(
            resource,
            "undecided",
            f"no node has {resource} free and kwait cannot tell whether NodePool {maybe[0].name} can create one",
        )
    if eligible:  # a usable node has it but every unit is in use, so it can free up
        state, title = "busy", f"Every node with {resource} is in use and no NodePool can create one"
    else:
        state, title = "unobtainable", f"No node has enough {resource} and no NodePool can create one"
    seen = [f"{len(nodes)} node(s) checked"]
    if has:
        seen.append(f"{has} have {qty} or more {resource} allocatable, {eligible} usable by this pod")
    else:
        seen.append(f"none has {qty} {resource} allocatable")
    if not karpenter:
        seen.append("Karpenter NodePools are not installed (other autoscalers are not checked)")
    elif not pools:
        seen.append("no NodePool exists")
    for p in pools:
        if p.answer != "no":
            seen.append(f"NodePool {p.name}: {p.text}")
        else:
            seen.append(f"NodePool {p.name}{f' ({p.categories})' if p.categories else ''} {p.verb} {p.text}")
    if event:
        seen.append(f"Karpenter event: {event}")
    scheduler = next(
        (
            e.get("message", "")
            for e in events
            if e.get("reason") == "FailedScheduling" and not NO_INSTANCE_TYPE.search(e.get("message", ""))
        ),
        "",
    )
    if scheduler:
        seen.append(f"Scheduler: {_clip(scheduler, 200)}")
    cause = Cause(
        "resource-unobtainable" if state == "unobtainable" else "insufficient-resources",
        title,
        ". ".join(seen),
        [pname],
    )
    if state == "busy":
        cause.rank_override = 29
    return Verdict(resource, state, title, cause)


def check_pod(kube: Kube, pod: dict, namespace: str, extra_events: Optional[list] = None) -> "list | None":
    """One verdict per extended resource the pod requests, or None when the nodes cannot be read."""
    wanted = extended_requests(pod)
    if not wanted:
        return []
    try:
        nodes = [n for n in kube.get("nodes").get("items") or [] if isinstance(n, dict)]
    except KubectlError:
        return None
    running: Optional[list] = None
    # The pods of every namespace are only needed to see what is in use on a node that has the resource.
    if any(
        _quantity(section(section(n, "status"), "allocatable").get(res)) >= qty
        for n in nodes
        for res, qty in wanted.items()
    ):
        try:
            running = [p for p in kube.get("pods", "-A").get("items") or [] if isinstance(p, dict)]
        except KubectlError:
            running = None
    names = {_name(pod)}
    events = extra_events
    if events is None:
        events = [e for e in kube.items("events", namespace=namespace) if _involved(e) in names]
    return [check_resource(kube, pod, res, qty, events, nodes, running) for res, qty in sorted(wanted.items())]


def _target_pod(kube: Kube, obj: dict, namespace: str) -> "tuple[Optional[dict], str, list]":
    """(pod to check, note, scheduler and Karpenter events). The pod is None when everything is already placed."""
    kind = obj.get("kind") if isinstance(obj.get("kind"), str) else ""
    if kind == "Pod":
        pods = [obj]
    else:
        sel = _selector(obj)
        pods = kube.items("pods", "-l", sel, namespace=namespace) if sel else []
    waiting = [
        p for p in pods if not section(p, "spec").get("nodeName") and section(p, "status").get("phase") == "Pending"
    ]
    if waiting:
        names = {_name(p) for p in waiting}
        events = [e for e in kube.items("events", namespace=namespace) if _involved(e) in names]
        return waiting[0], f"{len(waiting)} pod(s) waiting for a node", events
    if pods:
        return None, "every pod is already placed on a node", []
    template = section(section(obj, "spec"), "template")
    if not template:
        return None, "", []
    pod = {
        "kind": "Pod",
        "metadata": {"name": _name(obj), **section(template, "metadata")},
        "spec": section(template, "spec"),
    }
    return pod, "no pod exists yet, using the pod template", []


def preflight(kube: Kube, resource: str, namespace: str, clock: Callable[[], float] = time.monotonic) -> Result:
    start = clock()
    result = Result("error", EXIT_ERROR, namespace=namespace)
    try:
        obj = kube.get(resource, namespace=namespace)
    except KubectlError as exc:
        result.summary, result.elapsed = clean(str(exc)), clock() - start
        return result
    kind = obj.get("kind") if isinstance(obj.get("kind"), str) else ""
    result.kind, result.name = kind, _name(obj) or resource
    if kind not in PREFLIGHT_KINDS:
        result.summary = (
            f"--preflight supports Pod, Deployment, StatefulSet, DaemonSet, ReplicaSet and Job, not {kind or resource}"
        )
        return result
    pod, note, events = _target_pod(kube, obj, namespace)
    if pod is None:
        result.outcome, result.exit_code = "placeable", EXIT_READY
        result.summary = f"preflight: {note or 'nothing to check'}"
    else:
        verdicts = check_pod(kube, pod, namespace, events)
        if verdicts is None:
            result.summary = "preflight: nodes could not be read, so nothing can be decided"
        elif not verdicts:
            result.outcome, result.exit_code = "placeable", EXIT_READY
            result.summary = "preflight: the pod requests no extended resources, nothing to check"
        else:
            bad = [v for v in verdicts if v.state in ("busy", "unobtainable")]
            if bad:
                result.outcome, result.exit_code = "failed", EXIT_FAILED
                result.summary = "preflight: " + "; ".join(v.detail for v in bad)
                result.causes = [v.cause for v in bad if v.cause]
            elif any(v.state == "undecided" for v in verdicts):
                result.summary = "preflight cannot decide: " + "; ".join(
                    v.detail for v in verdicts if v.state == "undecided"
                )
            else:
                result.outcome, result.exit_code = "placeable", EXIT_READY
                result.summary = "preflight: " + "; ".join(v.detail for v in verdicts) + f" ({note})"
    result.elapsed = clock() - start
    return result
