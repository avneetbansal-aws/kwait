"""Workload readiness rules: StatefulSet partition, DaemonSet, Job suspend, paused Deployment, settle vs --timeout,
and single-resource kinds without a rule. Objects are hand-written to the apps/v1, batch/v1 and core/v1 shapes."""

import pytest
from builders import LABELS, NS, Cluster, FakeClock, deployment
from test_kwait import run

from kwait.diagnose import diagnose
from kwait.status import FAILED, PROGRESSING, READY, evaluate
from kwait.waiter import EXIT_ERROR, EXIT_READY, EXIT_TIMEOUT


def statefulset(replicas=3, ready=3, updated=3, strategy=None):
    return {
        "apiVersion": "apps/v1",
        "kind": "StatefulSet",
        "metadata": {"name": "db", "namespace": NS, "generation": 2},
        "spec": {
            "replicas": replicas,
            "selector": {"matchLabels": LABELS},
            "updateStrategy": strategy or {"type": "RollingUpdate"},
        },
        "status": {"observedGeneration": 2, "replicas": replicas, "readyReplicas": ready, "updatedReplicas": updated},
    }


def daemonset(desired=3, ready=3, updated=3, available=None, strategy=None, min_ready=0):
    return {
        "apiVersion": "apps/v1",
        "kind": "DaemonSet",
        "metadata": {"name": "agent", "namespace": NS, "generation": 2},
        "spec": {
            "selector": {"matchLabels": LABELS},
            "updateStrategy": strategy or {"type": "RollingUpdate"},
            "minReadySeconds": min_ready,
        },
        "status": {
            "observedGeneration": 2,
            "desiredNumberScheduled": desired,
            "numberReady": ready,
            "numberAvailable": ready if available is None else available,
            "updatedNumberScheduled": updated,
        },
    }


def job(suspend=False):
    return {
        "apiVersion": "batch/v1",
        "kind": "Job",
        "metadata": {"name": "batch", "namespace": NS, "generation": 1},
        "spec": {
            "completions": 3,
            "suspend": suspend,
            "selector": {"matchLabels": {"batch.kubernetes.io/controller-uid": "u1"}},
        },
        "status": {
            "active": 0,
            "succeeded": 0,
            "conditions": [
                {"type": "Suspended", "status": "True", "reason": "JobSuspended", "message": "Job suspended"}
            ]
            if suspend
            else [],
        },
    }


def partition(n):
    return {"type": "RollingUpdate", "rollingUpdate": {"partition": n}}


# ---- #20 StatefulSet partition
def test_statefulset_partition_waits_for_the_partitioned_pods():
    assert evaluate(statefulset(ready=3, updated=0, strategy=partition(1))).state == PROGRESSING


def test_statefulset_partition_done_is_ready():
    assert evaluate(statefulset(ready=3, updated=2, strategy=partition(1))).state == READY


def test_statefulset_partition_at_or_above_replicas_needs_no_update():
    assert evaluate(statefulset(ready=3, updated=0, strategy=partition(3))).state == READY
    assert evaluate(statefulset(ready=3, updated=0, strategy=partition(5))).state == READY


def test_statefulset_ondelete_is_ready_without_updates():
    assert evaluate(statefulset(ready=3, updated=0, strategy={"type": "OnDelete"})).state == READY


# ---- #18 DaemonSet minReadySeconds, suspended Job
def test_daemonset_uses_available_pods_not_ready_pods():
    ds = daemonset(desired=2, ready=2, updated=2, available=0, min_ready=60)
    st = evaluate(ds)
    assert st.state == PROGRESSING and "0/2 available" in st.summary


def test_daemonset_available_is_ready():
    assert evaluate(daemonset(desired=2, ready=2, updated=2, available=2, min_ready=60)).state == READY


def test_suspended_job_summary_and_cause():
    j = job(suspend=True)
    st = evaluate(j)
    assert st.state == PROGRESSING and "suspended" in st.summary
    causes = diagnose(Cluster(j).kube(), j, NS)
    assert [c.code for c in causes] == ["job-suspended"]
    assert "spec.suspend" in causes[0].title


def test_running_job_has_no_suspended_text():
    assert "suspended" not in evaluate(job()).summary


# ---- D4 DaemonSet OnDelete
def test_daemonset_ondelete_does_not_wait_for_manual_deletion():
    assert evaluate(daemonset(ready=3, updated=0, strategy={"type": "OnDelete"})).state == READY


def test_daemonset_rolling_update_waits_for_updated_pods():
    assert evaluate(daemonset(ready=3, updated=1)).state == PROGRESSING


def test_daemonset_ondelete_still_needs_available_pods():
    assert evaluate(daemonset(ready=3, updated=0, available=1, strategy={"type": "OnDelete"})).state == PROGRESSING


# ---- D5 paused Deployment
def test_paused_deployment_is_explained():
    d = deployment(updated=0, total=3, available=3, generation=2, observed=2)
    d["spec"]["paused"] = True
    d["status"]["conditions"] = [{"type": "Progressing", "status": "Unknown", "reason": "DeploymentPaused"}]
    assert evaluate(d).state == PROGRESSING
    causes = diagnose(Cluster(d).kube(), d, NS)
    assert [c.code for c in causes] == ["deployment-paused"]


def test_unpaused_deployment_has_no_paused_cause():
    d = deployment(updated=1, total=3, available=3)
    assert "deployment-paused" not in [c.code for c in diagnose(Cluster(d).kube(), d, NS)]


# ---- #14 timeout shorter than the settle period
def test_ready_deployment_with_timeout_shorter_than_settle_is_ready():
    result, lines, _ = run(Cluster(deployment()), timeout=5, settle=10)
    assert result.exit_code == EXIT_READY and result.outcome == "ready"
    assert any("--timeout is shorter than the settle period" in line for line in lines)


def test_min_ready_seconds_longer_than_timeout_is_ready():
    d = deployment()
    d["spec"]["minReadySeconds"] = 30
    result, _, _ = run(Cluster(d), timeout=20, settle=10)
    assert result.exit_code == EXIT_READY


def test_settle_shorter_than_timeout_is_unchanged():
    result, lines, _ = run(Cluster(deployment()), timeout=60, settle=10)
    assert result.exit_code == EXIT_READY and result.elapsed >= 10
    assert not any("shorter than" in line for line in lines)


def test_not_ready_resource_still_times_out():
    result, _, _ = run(Cluster(deployment(updated=1, available=0)), timeout=5, settle=10)
    assert result.exit_code == EXIT_TIMEOUT


# ---- #17 single resource of a kind with no rule
def obj(kind, api="v1", **status):
    return {"apiVersion": api, "kind": kind, "metadata": {"name": "x", "namespace": NS}, "status": status}


def test_bound_pvc_is_ready_at_once():
    result, _, _ = run(Cluster(obj("PersistentVolumeClaim", phase="Bound")), resource="pvc/x")
    assert result.exit_code == EXIT_READY and result.elapsed == 0


def test_pending_pvc_times_out():
    result, _, _ = run(Cluster(obj("PersistentVolumeClaim", phase="Pending")), resource="pvc/x", timeout=6)
    assert result.exit_code == EXIT_TIMEOUT


def test_lost_pvc_fails():
    assert evaluate_single("PersistentVolumeClaim", "Lost") == FAILED


def evaluate_single(kind, phase):
    from kwait.status import single_resource_rule

    return single_resource_rule(obj(kind, phase=phase)).state


def test_active_namespace_is_ready():
    result, _, _ = run(Cluster(obj("Namespace", phase="Active")), resource="ns/x")
    assert result.exit_code == EXIT_READY


@pytest.mark.parametrize(
    "kind,api", [("ConfigMap", "v1"), ("Service", "v1"), ("CronJob", "batch/v1"), ("Ingress", "networking.k8s.io/v1")]
)
def test_kind_without_a_rule_exits_three_without_waiting(kind, api):
    clock_calls = Cluster(obj(kind, api))
    result, _, _ = run(clock_calls, resource=f"{kind.lower()}/x", timeout=300)
    assert result.exit_code == EXIT_ERROR
    assert result.elapsed == 0 and clock_calls.calls == 1
    assert kind in result.summary and "no readiness rule" in result.summary


def test_custom_resource_keeps_the_generic_rule():
    cr = {"apiVersion": "example.com/v1", "kind": "Widget", "metadata": {"name": "x"}, "status": {}}
    result, _, _ = run(Cluster(cr), resource="widget/x", timeout=4)
    assert result.exit_code == EXIT_TIMEOUT


def test_fake_clock_is_used():
    assert FakeClock()() == 0.0
