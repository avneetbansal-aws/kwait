"""Hand-written Kubernetes API objects for tests.

These follow the real API shapes (apps/v1, v1, discovery.k8s.io/v1) but are written by hand.
They are not recordings from a live cluster.
"""

from __future__ import annotations

from kwait.kube import Kube

NS = "demo"
LABELS = {"app": "web"}


def deployment(name="web", replicas=3, updated=3, total=3, available=3, conditions=None, generation=1, observed=1):
    return {
        "apiVersion": "apps/v1",
        "kind": "Deployment",
        "metadata": {"name": name, "namespace": NS, "generation": generation},
        "spec": {
            "replicas": replicas,
            "selector": {"matchLabels": LABELS},
            "template": {"metadata": {"labels": LABELS}, "spec": {}},
        },
        "status": {
            "observedGeneration": observed,
            "replicas": total,
            "updatedReplicas": updated,
            "availableReplicas": available,
            "readyReplicas": available,
            "conditions": conditions or [],
        },
    }


def replicaset(name="web-abc", replicas=3, conditions=None):
    return {
        "apiVersion": "apps/v1",
        "kind": "ReplicaSet",
        "metadata": {"name": name, "namespace": NS},
        "spec": {"replicas": replicas},
        "status": {"conditions": conditions or []},
    }


def pod(name="web-abc-1", phase="Running", ready=True, containers=None, conditions=None, spec_extra=None, labels=None):
    cs = (
        containers
        if containers is not None
        else [{"name": "app", "image": "web:1", "ready": ready, "restartCount": 0, "state": {"running": {}}}]
    )
    conds = conditions if conditions is not None else [{"type": "Ready", "status": "True" if ready else "False"}]
    spec = {"containers": [{"name": "app", "image": "web:1"}]}
    spec.update(spec_extra or {})
    return {
        "apiVersion": "v1",
        "kind": "Pod",
        "metadata": {"name": name, "namespace": NS, "labels": labels or LABELS},
        "spec": spec,
        "status": {"phase": phase, "containerStatuses": cs, "conditions": conds},
    }


def pending_unschedulable(name, message):
    return pod(
        name,
        phase="Pending",
        containers=[],
        conditions=[{"type": "PodScheduled", "status": "False", "reason": "Unschedulable", "message": message}],
    )


def waiting_pod(name, reason, message="", image="web:1", last=None, restarts=0):
    cs = {
        "name": "app",
        "image": image,
        "ready": False,
        "restartCount": restarts,
        "state": {"waiting": {"reason": reason, "message": message}},
    }
    if last:
        cs["lastState"] = {"terminated": last}
    return pod(name, phase="Pending", containers=[cs], conditions=[{"type": "Ready", "status": "False"}])


def event(obj_name, reason, message, kind="Pod", ts="2026-12-07T10:00:00Z"):
    return {
        "reason": reason,
        "message": message,
        "lastTimestamp": ts,
        "involvedObject": {"kind": kind, "name": obj_name},
    }


def service(name="web", selector=None):
    return {
        "kind": "Service",
        "metadata": {"name": name, "namespace": NS},
        "spec": {"selector": selector if selector is not None else LABELS},
    }


def endpoint_slice(ready_count):
    return {"endpoints": [{"conditions": {"ready": True}} for _ in range(ready_count)]}


def custom_resource(ready_status, reason="", message=""):
    cond = {"type": "Ready", "status": ready_status}
    if reason:
        cond["reason"] = reason
    if message:
        cond["message"] = message
    return {
        "apiVersion": "example.io/v1",
        "kind": "Database",
        "metadata": {"name": "db", "namespace": NS, "generation": 2},
        "status": {"observedGeneration": 2, "conditions": [cond]},
    }


def node(name, labels=None, taints=None):
    return {"kind": "Node", "metadata": {"name": name, "labels": labels or {}}, "spec": {"taints": taints or []}}


def label_match(obj, selector):
    """Enough of the kubectl label selector syntax for tests: k=v, k in (a,b), k notin (a,b), k, !k."""
    import re

    labels = obj["metadata"].get("labels") or {}
    for part in re.findall(r"[^,(]+(?:\([^)]*\))?", selector):
        part = part.strip()
        if not part:
            continue
        m = re.match(r"(\S+) (in|notin) \((.*)\)$", part)
        if m:
            key, op, values = m.group(1), m.group(2), m.group(3).split(",")
            if (labels.get(key) in values) != (op == "in") or (op == "in" and key not in labels):
                return False
        elif "=" in part:
            key, value = part.split("=", 1)
            if labels.get(key) != value:
                return False
        elif part.startswith("!"):
            if part[1:] in labels:
                return False
        elif part not in labels:
            return False
    return True


class Cluster:
    """Fake kubectl. `target` may be a list of objects, one per call, to simulate change over time."""

    def __init__(
        self,
        target,
        pods=(),
        rs=(),
        events=(),
        services=(),
        slices=None,
        pvcs=None,
        nodes=None,
        nodepools=None,
        storageclasses=None,
    ):
        self.target = target
        self.nodepools = nodepools  # None means Karpenter is not installed
        self.storageclasses = storageclasses  # None means every storage class exists
        self.calls = 0
        self.data = {"pods": list(pods), "rs": list(rs), "events": list(events), "svc": list(services)}
        self.slices = slices or {}
        self.pvcs = pvcs or {}
        self.nodes = nodes  # None means the identity cannot list nodes
        self.argvs = []

    context = "kind-test"

    def runner(self, argv):
        if argv[1:3] == ["config", "current-context"]:
            return 0, self.context + "\n", ""
        self.calls += 1
        self.argvs.append(argv)
        assert argv[0] == "kubectl" and "get" in argv
        assert not {"apply", "delete", "patch", "edit", "scale", "create"} & set(argv)
        args = argv[argv.index("get") + 1 : argv.index("-o")]
        first = args[0]
        import json

        if first == "storageclass":
            if self.storageclasses is None or args[1] in self.storageclasses:
                return 0, json.dumps({"kind": "StorageClass", "metadata": {"name": args[1]}}), ""
            return 1, "", f'Error from server (NotFound): storageclasses.storage.k8s.io "{args[1]}" not found'
        if first == "nodepools.karpenter.sh":
            if self.nodepools is None:
                return 1, "", 'error: the server doesn\'t have a resource type "nodepools"'
            return 0, json.dumps({"items": self.nodepools}), ""
        if first == "nodes":
            if self.nodes is None:
                return 1, "", "Error from server (Forbidden): nodes is forbidden"
            sel = args[args.index("-l") + 1] if "-l" in args else ""
            return 0, json.dumps({"items": [n for n in self.nodes if label_match(n, sel)]}), ""
        if first == "pvc":
            pvc = self.pvcs.get(args[1])
            return (0, json.dumps(pvc), "") if pvc else (1, "", "NotFound")
        if first == "endpointslices":
            svc = args[2].split("=", 1)[1]
            return 0, json.dumps({"items": [self.slices.get(svc, endpoint_slice(0))] if svc in self.slices else []}), ""
        if first in self.data:
            if len(args) > 1 and not args[1].startswith("-"):
                match = [o for o in self.data[first] if o["metadata"]["name"] == args[1]]
                return (0, json.dumps(match[0]), "") if match else (1, "", "Error from server (NotFound)")
            return 0, json.dumps({"items": self.data[first]}), ""
        if first == "missing/thing" or self.target is None:
            return 1, "", "Error from server (NotFound): not found"
        target = self.target
        if isinstance(target, list):
            idx = min(self.target_calls(), len(target) - 1)
            target = target[idx]
        self._target_reads = getattr(self, "_target_reads", 0) + 1
        return 0, json.dumps(target), ""

    def target_calls(self):
        return getattr(self, "_target_reads", 0)

    def kube(self):
        return Kube(runner=self.runner)


class FakeClock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


def sidecar_pod(*, ready=False, started=True, phase="Running", restartable=True):
    p = pod(
        ready=ready,
        phase=phase,
        spec_extra={
            "initContainers": [
                {
                    "name": "sidecar",
                    "image": "web:1",
                    **({"restartPolicy": "Always"} if restartable else {}),
                    "readinessProbe": {"exec": {"command": ["false"]}},
                    "startupProbe": {"exec": {"command": ["false"]}},
                }
            ]
        },
    )
    p["status"]["containerStatuses"][0]["ready"] = True
    p["status"]["initContainerStatuses"] = [
        {"name": "sidecar", "ready": ready, "started": started, "state": {"running": {}}, "restartCount": 0}
    ]
    return p
