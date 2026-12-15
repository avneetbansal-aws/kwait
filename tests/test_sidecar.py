"""A native sidecar (init container with restartPolicy Always) that is not ready or not started is named, and the
pod summary counts it. https://kubernetes.io/docs/concepts/workloads/pods/sidecar-containers/
"""

from builders import NS, Cluster, event, pod

from kwait.diagnose import diagnose
from kwait.status import PROGRESSING, evaluate

SIDECAR_SPEC = {
    "initContainers": [
        {
            "name": "proxy",
            "image": "proxy:1",
            "restartPolicy": "Always",
            "readinessProbe": {"httpGet": {"path": "/ready", "port": 15021}},
        }
    ],
    "containers": [{"name": "app", "image": "web:1"}],
}


def sidecar_pod(sidecar_ready, phase="Running", conditions=None):
    """A pod with a native sidecar (init container with restartPolicy Always, Kubernetes 1.29 and later).

    The kubelet counts a sidecar readiness failure in the pod Ready condition, so a running app container can sit next
    to a sidecar that is not ready and the pod is not Ready.
    https://kubernetes.io/docs/concepts/workloads/pods/sidecar-containers/
    """
    app = {"name": "app", "image": "web:1", "ready": True, "restartCount": 0, "state": {"running": {}}}
    side = {
        "name": "proxy",
        "image": "proxy:1",
        "ready": sidecar_ready,
        "started": True,
        "restartCount": 0,
        "state": {"running": {}},
    }
    conds = conditions or [
        {"type": "Initialized", "status": "True"},
        {"type": "Ready", "status": "True" if sidecar_ready else "False"},
        {"type": "ContainersReady", "status": "True" if sidecar_ready else "False"},
    ]
    p = pod("web-abc-1", phase=phase, containers=[app], conditions=conds, spec_extra=SIDECAR_SPEC)
    p["status"]["initContainerStatuses"] = [side]
    return p


def test_area1_sidecar_not_ready_is_explained():
    # Expected: the pod is not Ready because the sidecar "proxy" is not ready. kwait should name it in a cause.
    p = sidecar_pod(sidecar_ready=False)
    assert evaluate(p).state == PROGRESSING
    causes = diagnose(Cluster(p).kube(), p, NS)
    assert causes, "no cause reported for a pod held back by a not-ready native sidecar"
    assert "proxy" in " ".join(c.evidence for c in causes)


def test_area1_sidecar_failing_startup_probe_is_explained():
    # While a sidecar has not started, the pod stays Pending and the app container does not start.
    # https://kubernetes.io/docs/concepts/workloads/pods/sidecar-containers/#sidecar-containers-and-pod-lifecycle
    side = {
        "name": "proxy",
        "image": "proxy:1",
        "ready": False,
        "started": False,
        "restartCount": 0,
        "state": {"running": {}},
    }
    p = pod(
        "web-abc-1",
        phase="Pending",
        containers=[],
        conditions=[{"type": "Initialized", "status": "False", "reason": "ContainersNotInitialized"}],
        spec_extra=SIDECAR_SPEC,
    )
    p["status"]["initContainerStatuses"] = [side]
    events = [event("web-abc-1", "Unhealthy", "Startup probe failed: HTTP probe failed with statuscode: 503")]
    causes = diagnose(Cluster(p, events=events).kube(), p, NS)
    assert causes, "no cause reported for a pod stuck before its native sidecar starts"
    assert "proxy" in " ".join(c.evidence for c in causes)


def test_area1_pod_summary_counts_the_sidecar():
    # "1/1 containers ready" for a pod that is not Ready hides the sidecar that is not ready.
    p = sidecar_pod(sidecar_ready=False)
    assert "1/2" in evaluate(p).summary
