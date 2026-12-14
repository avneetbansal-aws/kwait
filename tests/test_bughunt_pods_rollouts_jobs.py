"""Bug hunt 2, areas 1 to 3: pod shapes, rollout shapes and Jobs.

Each test starts with the behaviour Kubernetes documents. Tests named *_holds pass on main and record a suspicion that
was checked and not reproduced. All other tests are expected to fail on main until the defect is fixed.
Objects are hand-written to the real API shapes (core/v1, apps/v1, batch/v1).
"""
from builders import LABELS, NS, Cluster, deployment, event, pod
from kwait.diagnose import diagnose
from kwait.status import PROGRESSING, READY, evaluate


def job(spec_extra=None, conditions=None, status_extra=None):
    spec = {
        "completions": 3,
        "parallelism": 3,
        "selector": {"matchLabels": {"batch.kubernetes.io/controller-uid": "u1"}},
        "template": {"spec": {"containers": [{"name": "w", "image": "w:1"}], "restartPolicy": "Never"}},
    }
    spec.update(spec_extra or {})
    status = {"conditions": conditions or [], "active": 0, "succeeded": 0, "failed": 0}
    status.update(status_extra or {})
    return {
        "apiVersion": "batch/v1",
        "kind": "Job",
        "metadata": {"name": "batch", "namespace": NS, "generation": 1},
        "spec": spec,
        "status": status,
    }


def statefulset(replicas=3, ready=3, updated=3, strategy=None, status_extra=None):
    status = {
        "observedGeneration": 2,
        "replicas": replicas,
        "readyReplicas": ready,
        "availableReplicas": ready,
        "updatedReplicas": updated,
        "currentRevision": "db-1",
        "updateRevision": "db-2",
    }
    status.update(status_extra or {})
    return {
        "apiVersion": "apps/v1",
        "kind": "StatefulSet",
        "metadata": {"name": "db", "namespace": NS, "generation": 2},
        "spec": {
            "replicas": replicas,
            "serviceName": "db",
            "selector": {"matchLabels": LABELS},
            "updateStrategy": strategy or {"type": "RollingUpdate"},
        },
        "status": status,
    }


def daemonset(desired=3, ready=3, updated=3, strategy=None):
    return {
        "apiVersion": "apps/v1",
        "kind": "DaemonSet",
        "metadata": {"name": "agent", "namespace": NS, "generation": 2},
        "spec": {"selector": {"matchLabels": LABELS}, "updateStrategy": strategy or {"type": "RollingUpdate"}},
        "status": {
            "observedGeneration": 2,
            "desiredNumberScheduled": desired,
            "currentNumberScheduled": desired,
            "numberReady": ready,
            "numberAvailable": ready,
            "updatedNumberScheduled": updated,
        },
    }


def codes(causes):
    return [c.code for c in causes]


# ---- area 1: pod shapes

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


def test_area1_multi_container_one_not_ready_holds():
    app = {"name": "app", "image": "web:1", "ready": True, "restartCount": 0, "state": {"running": {}}}
    log = {"name": "logger", "image": "log:1", "ready": False, "restartCount": 0, "state": {"running": {}}}
    p = pod("web-abc-1", containers=[app, log], ready=False)
    p["spec"]["containers"].append({"name": "logger", "image": "log:1"})
    assert evaluate(p).state == PROGRESSING
    causes = diagnose(Cluster(p).kube(), p, NS)
    assert codes(causes) == ["probe-failing"] and "logger" in causes[0].evidence


def test_area1_readiness_gate_holds():
    p = pod("web-abc-1", spec_extra={"readinessGates": [{"conditionType": "target-health.example.io/lb"}]})
    p["status"]["conditions"] = [
        {"type": "Ready", "status": "False"},
        {"type": "target-health.example.io/lb", "status": "False", "reason": "Pending"},
    ]
    assert evaluate(p).state == PROGRESSING
    assert "readiness-gate" in codes(diagnose(Cluster(p).kube(), p, NS))


def test_area1_ephemeral_container_does_not_change_readiness_holds():
    # Ephemeral containers have no probes and never affect Ready.
    # https://kubernetes.io/docs/concepts/workloads/pods/ephemeral-containers/
    p = pod("web-abc-1")
    p["status"]["ephemeralContainerStatuses"] = [
        {
            "name": "debugger",
            "image": "busybox",
            "ready": False,
            "restartCount": 0,
            "state": {"terminated": {"exitCode": 1, "reason": "Error"}},
        }
    ]
    assert evaluate(p).state == READY
    assert diagnose(Cluster(p).kube(), p, NS) == []


# ---- area 2: rollout shapes


def test_area2_statefulset_partition_waits_for_the_partitioned_pods():
    # With partition=1 and 3 replicas, pods with ordinal 1 and 2 must move to the new revision, so
    # updatedReplicas must reach replicas - partition. Here none is updated yet, so the rollout is not done.
    # https://kubernetes.io/docs/concepts/workloads/controllers/statefulset/#partitions
    sts = statefulset(ready=3, updated=0, strategy={"type": "RollingUpdate", "rollingUpdate": {"partition": 1}})
    assert evaluate(sts).state == PROGRESSING


def test_area2_statefulset_partition_done_holds():
    sts = statefulset(ready=3, updated=2, strategy={"type": "RollingUpdate", "rollingUpdate": {"partition": 1}})
    assert evaluate(sts).state == READY


def test_area2_statefulset_ondelete_holds():
    # OnDelete never updates pods by itself, so the controller state is final once the pods are ready.
    # https://kubernetes.io/docs/concepts/workloads/controllers/statefulset/#on-delete
    sts = statefulset(ready=3, updated=0, strategy={"type": "OnDelete"})
    assert evaluate(sts).state == READY


def test_area2_daemonset_ondelete_does_not_wait_for_manual_deletion():
    # With OnDelete the controller replaces pods only after a user deletes them, so updatedNumberScheduled stays low
    # on a healthy DaemonSet. kwait treats the same case as ready for a StatefulSet.
    # https://kubernetes.io/docs/tasks/manage-daemon/update-daemon-set/#daemonset-update-strategy
    ds = daemonset(desired=3, ready=3, updated=0, strategy={"type": "OnDelete"})
    assert evaluate(ds).state == READY


def test_area2_daemonset_rolling_update_waits_for_updated_pods_holds():
    ds = daemonset(desired=3, ready=3, updated=1, strategy={"type": "RollingUpdate", "rollingUpdate": {"maxSurge": 1}})
    assert evaluate(ds).state == PROGRESSING


def test_area2_paused_deployment_is_explained():
    # A paused Deployment does not roll out template changes, so updatedReplicas stays low until it is resumed.
    # kwait should name the pause as the cause instead of reporting "No known cause".
    # https://kubernetes.io/docs/concepts/workloads/controllers/deployment/#pausing-and-resuming-a-deployment
    d = deployment(updated=0, total=3, available=3, generation=2, observed=2)
    d["spec"]["paused"] = True
    d["status"]["conditions"] = [{"type": "Progressing", "status": "Unknown", "reason": "DeploymentPaused"}]
    assert evaluate(d).state == PROGRESSING
    causes = diagnose(Cluster(d).kube(), d, NS)
    assert causes, "no cause reported for a paused Deployment"
    assert "paus" in " ".join(f"{c.code} {c.title} {c.evidence}" for c in causes).lower()


def test_area2_deployment_scaled_to_zero_holds():
    assert evaluate(deployment(replicas=0, updated=0, total=0, available=0)).state == READY


def test_area2_deployment_min_ready_seconds_uses_available_replicas_holds():
    # availableReplicas excludes pods younger than minReadySeconds.
    d = deployment(replicas=3, updated=3, total=3, available=1)
    d["spec"]["minReadySeconds"] = 30
    d["status"]["readyReplicas"] = 3
    assert evaluate(d).state == PROGRESSING


# ---- area 3: jobs


def test_area3_suspended_job_is_explained():
    # A Job with spec.suspend true creates no pods and cannot finish until it is resumed. kwait should name that.
    # https://kubernetes.io/docs/concepts/workloads/controllers/job/#suspending-a-job
    j = job(
        {"suspend": True},
        conditions=[{"type": "Suspended", "status": "True", "reason": "JobSuspended", "message": "Job suspended"}],
    )
    assert evaluate(j).state == PROGRESSING
    causes = diagnose(Cluster(j).kube(), j, NS)
    assert causes, "no cause reported for a suspended Job"
    assert "suspend" in " ".join(f"{c.code} {c.title} {c.evidence}" for c in causes).lower()


def test_area3_pod_failure_policy_failure_holds():
    # https://kubernetes.io/docs/tasks/job/pod-failure-policy/
    j = job(
        {"podFailurePolicy": {"rules": [{"action": "FailJob", "onExitCodes": {"operator": "In", "values": [42]}}]}},
        conditions=[
            {
                "type": "Failed",
                "status": "True",
                "reason": "PodFailurePolicy",
                "message": "Container main for pod demo/batch-x failed with exit code 42 matching FailJob rule",
            }
        ],
    )
    st = evaluate(j)
    assert st.state == "failed" and st.reason == "PodFailurePolicy"
    assert "job-failed" in codes(diagnose(Cluster(j).kube(), j, NS))


def test_area3_failure_target_is_still_progressing_holds():
    # FailureTarget (1.31 and later) is set before the pods are gone. The final Failed condition decides.
    j = job(conditions=[{"type": "FailureTarget", "status": "True", "reason": "BackoffLimitExceeded"}])
    assert evaluate(j).state == PROGRESSING


def test_area3_indexed_job_backoff_limit_per_index_holds():
    # With backoffLimitPerIndex the Job runs every index. It ends Failed with reason FailedIndexes.
    # https://kubernetes.io/docs/concepts/workloads/controllers/job/#backoff-limit-per-index
    j = job(
        {"completionMode": "Indexed", "backoffLimitPerIndex": 1},
        conditions=[{"type": "Failed", "status": "True", "reason": "FailedIndexes", "message": "Job has failed indexes"}],
        status_extra={"failedIndexes": "1", "completedIndexes": "0,2", "succeeded": 2, "failed": 2},
    )
    assert evaluate(j).state == "failed"


def test_area3_job_without_completions_summary_holds():
    j = job({"completions": None})
    j["spec"].pop("completions")
    assert evaluate(j).state == PROGRESSING
    assert "?" in evaluate(j).summary
