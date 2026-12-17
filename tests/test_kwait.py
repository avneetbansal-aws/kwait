import json

import pytest
from builders import (
    NS,
    Cluster,
    FakeClock,
    custom_resource,
    deployment,
    endpoint_slice,
    event,
    pending_unschedulable,
    pod,
    replicaset,
    service,
    sidecar_pod,
    waiting_pod,
)

from kwait import cli
from kwait.diagnose import diagnose
from kwait.status import FAILED, PROGRESSING, READY, evaluate
from kwait.waiter import EXIT_ERROR, EXIT_FAILED, EXIT_READY, EXIT_TIMEOUT, wait


def run(cluster, resource="deployment/web", timeout=60, **kw):
    clock = FakeClock()
    lines, reports = [], []
    result = wait(
        cluster.kube(),
        resource,
        NS,
        timeout=timeout,
        interval=2,
        stall=kw.pop("stall", 10),
        progress=lines.append,
        report=reports.append,
        clock=clock,
        sleep=clock.sleep,
        settle=kw.pop("settle", 0),
        **kw,
    )
    return result, lines, reports


# ---- readiness evaluation


def test_healthy_deployment_is_ready():
    result, lines, _ = run(Cluster(deployment()))
    assert result.exit_code == EXIT_READY and result.outcome == "ready"
    assert len(lines) == 1


def test_progress_line_prints_only_when_state_changes():
    steps = [
        deployment(updated=1, available=0, total=3),
        deployment(updated=1, available=0, total=3),
        deployment(updated=2, available=1, total=3),
        deployment(),
    ]
    result, lines, _ = run(Cluster(steps))
    assert result.outcome == "ready"
    assert len(lines) == 3  # the repeated second poll prints nothing


@pytest.mark.parametrize(
    "obj,state",
    [
        (deployment(updated=3, total=4, available=3), PROGRESSING),
        (deployment(generation=2, observed=1), PROGRESSING),
        (deployment(replicas=0, updated=0, total=0, available=0), READY),
        (
            deployment(
                available=1,
                conditions=[{"type": "Progressing", "status": "False", "reason": "ProgressDeadlineExceeded"}],
            ),
            FAILED,
        ),
        ({"kind": "Job", "status": {"conditions": [{"type": "Complete", "status": "True"}]}}, READY),
        (
            {
                "kind": "Job",
                "status": {"conditions": [{"type": "Failed", "status": "True", "reason": "BackoffLimitExceeded"}]},
            },
            FAILED,
        ),
        ({"kind": "Job", "spec": {"completions": 2}, "status": {"succeeded": 1, "active": 1}}, PROGRESSING),
        (
            {
                "kind": "DaemonSet",
                "status": {
                    "desiredNumberScheduled": 3,
                    "numberReady": 3,
                    "numberAvailable": 3,
                    "updatedNumberScheduled": 3,
                },
            },
            READY,
        ),
        (
            {
                "kind": "DaemonSet",
                "status": {"desiredNumberScheduled": 3, "numberReady": 2, "updatedNumberScheduled": 3},
            },
            PROGRESSING,
        ),
        ({"kind": "StatefulSet", "spec": {"replicas": 2}, "status": {"readyReplicas": 2, "updatedReplicas": 2}}, READY),
        (
            {"kind": "StatefulSet", "spec": {"replicas": 2}, "status": {"readyReplicas": 1, "updatedReplicas": 2}},
            PROGRESSING,
        ),
        (pod(), READY),
        (pod(ready=False), PROGRESSING),
        (pod(phase="Failed", ready=False), FAILED),
        (pod(phase="Succeeded", ready=False), READY),
        (custom_resource("True"), READY),
        (custom_resource("False", "Provisioning", "waiting for storage"), PROGRESSING),
        (
            {
                "kind": "Database",
                "status": {"conditions": [{"type": "Stalled", "status": "True", "reason": "Invalid"}]},
            },
            FAILED,
        ),
        ({"kind": "Database"}, PROGRESSING),
    ],
)
def test_evaluate(obj, state):
    assert evaluate(obj).state == state


# ---- diagnosis cases


def top(cluster, obj, **kw):
    return diagnose(cluster.kube(), obj, NS, **kw)


def test_image_pull_failure():
    pods = [
        waiting_pod("web-abc-1", "ImagePullBackOff", 'Back-off pulling image "web:nope"', image="web:nope"),
        waiting_pod("web-abc-2", "ErrImagePull", "manifest unknown", image="web:nope"),
    ]
    causes = top(Cluster(deployment(), pods=pods), deployment(available=0))
    assert causes[0].code == "image-pull"
    assert "web:nope" in causes[0].evidence


def test_crash_loop_reports_exit_code():
    last = {"reason": "Error", "exitCode": 1}
    pods = [waiting_pod("web-abc-1", "CrashLoopBackOff", last=last, restarts=5)]
    c = top(Cluster(deployment(), pods=pods), deployment(available=0))[0]
    assert c.code == "crash-loop" and "exit code 1" in c.evidence and "restarts 5" in c.evidence


def test_oom_killed_shows_memory_limit():
    pods = [waiting_pod("web-abc-1", "CrashLoopBackOff", last={"reason": "OOMKilled", "exitCode": 137}, restarts=3)]
    pods[0]["spec"]["containers"][0]["resources"] = {"limits": {"memory": "64Mi"}}
    c = top(Cluster(deployment(), pods=pods), deployment(available=0))[0]
    assert c.code == "oom-killed" and "64Mi" in c.evidence and "137" in c.evidence


def test_config_error():
    pods = [waiting_pod("web-abc-1", "CreateContainerConfigError", 'secret "db-pass" not found')]
    assert top(Cluster(deployment(), pods=pods), deployment(available=0))[0].code == "config-error"


def test_insufficient_cpu_is_ranked_by_node_count():
    msg = (
        "0/5 nodes are available: 3 Insufficient cpu, 2 node(s) had untolerated taint {dedicated: gpu}. "
        "preemption: 0/5 nodes are available: 5 Preemption is not helpful for scheduling."
    )
    pods = [pending_unschedulable("web-abc-1", msg)]
    causes = top(Cluster(deployment(), pods=pods), deployment(available=0))
    assert [c.code for c in causes] == ["insufficient-resources", "taints"]
    assert "cpu" in causes[0].title


def test_taints_only():
    msg = "0/3 nodes are available: 3 node(s) had untolerated taint {node-role.kubernetes.io/control-plane: }."
    causes = top(Cluster(deployment(), pods=[pending_unschedulable("p", msg)]), deployment(available=0))
    assert causes[0].code == "taints"


def test_node_selector_and_affinity():
    msg = "0/3 nodes are available: 3 node(s) didn't match Pod's node affinity/selector."
    causes = top(Cluster(deployment(), pods=[pending_unschedulable("p", msg)]), deployment(available=0))
    assert causes[0].code == "affinity"


def test_unbound_pvc_names_the_claim_and_storage_class():
    msg = "0/3 nodes are available: pod has unbound immediate PersistentVolumeClaims."
    unsched = pending_unschedulable("web-abc-1", msg)
    unsched["spec"]["volumes"] = [{"name": "data", "persistentVolumeClaim": {"claimName": "data-claim"}}]
    pvc = {"status": {"phase": "Pending"}, "spec": {"storageClassName": "gp3"}}
    causes = top(Cluster(deployment(), pods=[unsched], pvcs={"data-claim": pvc}), deployment(available=0))
    assert causes[0].code == "pvc-unbound"
    assert "data-claim" in causes[0].evidence and "gp3" in causes[0].evidence


def test_failing_readiness_probe_shows_path_and_message():
    p = pod(
        "web-abc-1",
        ready=False,
        spec_extra={"containers": [{"name": "app", "readinessProbe": {"httpGet": {"path": "/healthz", "port": 8080}}}]},
    )
    ev = [event("web-abc-1", "Unhealthy", "Readiness probe failed: HTTP probe failed with statuscode: 503")]
    c = top(Cluster(deployment(), pods=[p], events=ev), deployment(available=0))[0]
    assert c.code == "probe-failing"
    assert "/healthz" in c.evidence and "503" in c.evidence


def test_quota_exceeded_from_replicaset_condition():
    msg = (
        'pods "web-abc-x" is forbidden: exceeded quota: team-quota, requested: pods=1, used: pods=10, limited: pods=10'
    )
    rs = replicaset(conditions=[{"type": "ReplicaFailure", "status": "True", "message": msg}])
    c = top(Cluster(deployment(), rs=[rs]), deployment(available=0))[0]
    assert c.code == "quota-exceeded" and "team-quota" in c.evidence


def test_webhook_denial_from_event():
    msg = 'Error creating: admission webhook "policy.example.com" denied the request: images must come from the private registry'
    ev = [event("web-abc", "FailedCreate", msg, kind="ReplicaSet")]
    c = top(Cluster(deployment(), rs=[replicaset()], events=ev), deployment(available=0))[0]
    assert c.code == "webhook-denied" and "private registry" in c.evidence


def test_custom_resource_reports_reason_and_message():
    cr = custom_resource("False", "StorageProvisioning", "waiting for volume vol-1")
    c = top(Cluster(cr), cr)[0]
    assert c.code == "condition-false"
    assert "StorageProvisioning" in c.title and "vol-1" in c.evidence


def test_readiness_gate_unmet():
    p = pod(
        "web-abc-1",
        ready=False,
        spec_extra={"readinessGates": [{"conditionType": "target-health.elbv2.k8s.aws/tg-1"}]},
        conditions=[
            {
                "type": "target-health.elbv2.k8s.aws/tg-1",
                "status": "False",
                "message": "Target registration in progress",
            }
        ],
    )
    p["status"]["containerStatuses"][0]["ready"] = True
    c = top(Cluster(deployment(), pods=[p]), deployment(available=0))[0]
    assert c.code == "readiness-gate" and "Target registration" in c.evidence


def test_hard_errors_rank_above_symptoms():
    quota = replicaset(conditions=[{"type": "ReplicaFailure", "status": "True", "message": "exceeded quota: q"}])
    pods = [pending_unschedulable("p", "0/3 nodes are available: 3 Insufficient memory.")]
    causes = top(Cluster(deployment(), pods=pods, rs=[quota]), deployment(available=0))
    assert [c.code for c in causes][:2] == ["quota-exceeded", "insufficient-resources"]


# ---- ready but not able


def endpoint_cluster(slices):
    return Cluster(deployment(), pods=[pod(f"web-abc-{i}") for i in range(3)], services=[service()], slices=slices)


def test_ready_pods_but_service_without_endpoints_times_out_with_cause():
    result, lines, _ = run(endpoint_cluster({"web": endpoint_slice(0)}), timeout=10, endpoints=True)
    assert result.outcome == "timeout" and result.exit_code == EXIT_TIMEOUT
    assert result.causes[0].code == "no-endpoints"
    assert "Service web" in result.causes[0].title


def test_endpoints_present_means_ready():
    result, _, _ = run(endpoint_cluster({"web": endpoint_slice(3)}), endpoints=True)
    assert result.outcome == "ready"


def test_endpoints_check_is_off_by_default():
    result, _, _ = run(endpoint_cluster({"web": endpoint_slice(0)}))
    assert result.outcome == "ready"


def test_service_with_other_selector_is_ignored():
    cluster = Cluster(deployment(), pods=[pod()], services=[service("other", {"app": "different"})])
    result, _, _ = run(cluster, endpoints=True)
    assert result.outcome == "ready"


# ---- exit codes and loop behavior


def test_failed_deployment_exits_one_with_cause():
    dep = deployment(
        available=1,
        conditions=[
            {"type": "Progressing", "status": "False", "reason": "ProgressDeadlineExceeded", "message": "deadline"}
        ],
    )
    result, _, _ = run(Cluster(dep, pods=[waiting_pod("p", "ImagePullBackOff", "no", image="x:1")]))
    assert result.exit_code == EXIT_FAILED
    assert result.causes[0].code == "image-pull"


def test_timeout_exits_two_and_explains():
    pods = [waiting_pod("p", "ImagePullBackOff", "no", image="x:1")]
    result, _, reports = run(Cluster(deployment(available=0), pods=pods), timeout=20)
    assert result.exit_code == EXIT_TIMEOUT
    assert result.causes[0].code == "image-pull"
    assert len(reports) == 1  # stall explanation printed once, not on every poll


def test_fail_fast_stops_on_terminal_cause():
    pods = [waiting_pod("p", "ImagePullBackOff", "no", image="x:1")]
    result, _, _ = run(Cluster(deployment(available=0), pods=pods), timeout=600, fail_fast=True)
    assert result.exit_code == EXIT_FAILED and result.elapsed < 10


def test_fail_fast_keeps_waiting_on_transient_cause():
    steps = [deployment(available=0)] * 3 + [deployment()]
    pods = [pending_unschedulable("p", "0/3 nodes are available: 3 Insufficient cpu.")]
    result, _, _ = run(Cluster(steps, pods=pods), fail_fast=True)
    assert result.outcome == "ready"


def test_missing_resource_exits_three():
    result, _, _ = run(Cluster(None), resource="missing/thing")
    assert result.exit_code == EXIT_ERROR


def test_kwait_never_calls_a_mutating_kubectl_verb():
    cluster = endpoint_cluster({"web": endpoint_slice(0)})
    run(cluster, timeout=6, endpoints=True)  # the fake asserts on every call
    assert cluster.calls > 3


# ---- command line


def test_cli_json_output(capsys):
    code = cli.main(["deploy", "web", "-n", NS, "--json", "--settle", "0"], kube=Cluster(deployment()).kube())
    out = capsys.readouterr()
    data = json.loads(out.out)
    assert code == 0 and data["outcome"] == "ready" and data["name"] == "web"
    assert "available" in out.err


def test_cli_text_failure_output(capsys):
    pods = [waiting_pod("p", "ImagePullBackOff", "no", image="x:1")]
    code = cli.main(
        ["deployment/web", "-n", NS, "--timeout", "1", "--interval", "1", "--stall", "0"],
        kube=Cluster(deployment(available=0), pods=pods).kube(),
    )
    text = capsys.readouterr().out
    assert code == 2
    assert "Most likely cause: The container image cannot be pulled" in text
    assert "Evidence:" in text


def test_cli_rejects_three_positional_arguments(capsys):
    assert cli.main(["a", "b", "c"], kube=Cluster(deployment()).kube()) == 3


def test_validating_admission_policy_denial():
    msg = "Error creating: pods \"web-abc\" is forbidden: ValidatingAdmissionPolicy 'deny' with binding 'deny' denied request: pods are not allowed"
    ev = [event("web-abc", "FailedCreate", msg, kind="ReplicaSet")]
    c = top(Cluster(deployment(), rs=[replicaset()], events=ev), deployment(available=0))[0]
    assert c.code == "policy-denied" and "not allowed" in c.evidence


def test_same_create_failure_for_many_pods_is_reported_once():
    msgs = [
        f'Error creating: pods "web-{i}" is forbidden: violates PodSecurity "restricted:latest": privileged'
        for i in range(5)
    ]
    ev = [event("web-abc", "FailedCreate", m, kind="ReplicaSet") for m in msgs]
    causes = top(Cluster(deployment(), rs=[replicaset()], events=ev), deployment(available=0))
    assert [c.code for c in causes] == ["pod-security"]
    assert not causes[0].evidence.startswith("Error creating")


def test_exit_137_with_memory_limit_is_reported_as_likely_oom():
    pods = [waiting_pod("web-abc-1", "CrashLoopBackOff", last={"reason": "Error", "exitCode": 137}, restarts=3)]
    pods[0]["spec"]["containers"][0]["resources"] = {"limits": {"memory": "40Mi"}}
    c = top(Cluster(deployment(), pods=pods), deployment(available=0))[0]
    assert c.code == "oom-killed" and "SIGKILL" in c.title and "40Mi" in c.evidence


def test_exit_137_without_memory_limit_stays_a_crash_loop():
    pods = [waiting_pod("web-abc-1", "CrashLoopBackOff", last={"reason": "Error", "exitCode": 137}, restarts=3)]
    assert top(Cluster(deployment(), pods=pods), deployment(available=0))[0].code == "crash-loop"


def test_native_sidecar_readiness_is_explained():
    p = sidecar_pod()
    c = top(Cluster(p, pods=[p]), p)[0]
    assert c.code == "probe-failing" and "sidecar" in c.evidence
    assert "readiness" in c.title.lower()


def test_readiness_gate_waits_for_native_sidecar():
    p = sidecar_pod()
    p["spec"]["readinessGates"] = [{"conditionType": "example.com/registered"}]
    causes = top(Cluster(p, pods=[p]), p)
    assert any(c.code == "probe-failing" for c in causes)
    assert all(c.code != "readiness-gate" for c in causes)

    p["status"]["initContainerStatuses"][0]["ready"] = True
    causes = top(Cluster(p, pods=[p]), p)
    assert any(c.code == "readiness-gate" for c in causes)


def test_native_sidecar_startup_is_explained_while_pending():
    p = sidecar_pod(started=False, phase="Pending")
    c = top(Cluster(p, pods=[p]), p)[0]
    assert c.code == "probe-failing" and "sidecar" in c.evidence
    assert "startup" in c.title.lower()


def test_pod_summary_counts_native_sidecar():
    assert "1/2 containers ready" in evaluate(sidecar_pod()).summary
    assert "2/2 containers ready" in evaluate(sidecar_pod(ready=True)).summary


def test_ordinary_init_container_does_not_count_as_readiness_container():
    p = sidecar_pod(restartable=False)
    assert "1/1 containers ready" in evaluate(p).summary
    assert not top(Cluster(p, pods=[p]), p)
