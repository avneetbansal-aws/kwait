"""GPU preflight and the fail-fast cause for an extended resource nobody can provide.

The EKS shape follows the 0.1.4 run of 2026-12-13 (2 nodes without GPUs, a general-purpose NodePool that allows only
the instance categories c, m and r). The objects are hand-written, not recordings.
"""

import json

from builders import NS, Cluster, FakeClock, deployment, event, node, pending_unschedulable, pod

from kwait.cli import main
from kwait.diagnose import diagnose
from kwait.preflight import extended_requests, preflight
from kwait.waiter import EXIT_FAILED, EXIT_TIMEOUT, wait

GPU = "nvidia.com/gpu"
SCHEDULER = (
    "0/2 nodes are available: 2 Insufficient nvidia.com/gpu. "
    "preemption: 0/2 nodes are available: 2 No preemption victims found for incoming pod."
)


def alloc(name, gpus=None, labels=None, taints=None):
    n = node(name, labels, taints)
    n["status"] = {"allocatable": {"cpu": "4", "memory": "16Gi", **({GPU: str(gpus)} if gpus is not None else {})}}
    return n


def pool(name, requirements=(), taints=(), limits=None, used=None):
    return {
        "kind": "NodePool",
        "metadata": {"name": name},
        "spec": {
            "template": {"spec": {"requirements": list(requirements), "taints": list(taints)}},
            **({"limits": limits} if limits else {}),
        },
        "status": {"resources": used or {}},
    }


def req(key, operator, *values):
    return {"key": key, "operator": operator, "values": list(values)}


CATEGORY = "karpenter.k8s.aws/instance-category"
CMR = pool(
    "general-purpose",
    [req(CATEGORY, "In", "c", "m", "r"), req("karpenter.sh/capacity-type", "In", "on-demand")],
)
SYSTEM = pool("system", [req(CATEGORY, "In", "c", "m", "r")], [{"key": "CriticalAddonsOnly", "effect": "NoSchedule"}])
TWO_NODES = [alloc("i-a"), alloc("i-b")]


def gpu_pod(name="web-1", count=1, message=SCHEDULER, spec_extra=None):
    p = pending_unschedulable(name, message)
    p["spec"]["containers"] = [{"name": "app", "image": "web:1", "resources": {"limits": {GPU: str(count)}}}]
    p["spec"].update(spec_extra or {})
    return p


def gpu_deployment(available=0):
    d = deployment(available=available)
    d["spec"]["template"]["spec"] = {
        "containers": [{"name": "app", "image": "web:1", "resources": {"limits": {GPU: "1"}}}]
    }
    return d


def run(cluster, *flags):
    return preflight(cluster.kube(), "deployment/web", NS)


def test_eks_shape_no_gpu_node_and_pool_with_only_c_m_r_cannot_place():
    cluster = Cluster(gpu_deployment(), pods=[gpu_pod()], nodes=TWO_NODES, nodepools=[CMR, SYSTEM])
    result = run(cluster)
    assert (result.outcome, result.exit_code) == ("failed", 1)
    cause = result.causes[0]
    assert cause.code == "resource-unobtainable"
    assert cause.title == "No node has enough nvidia.com/gpu and no NodePool can create one"
    assert "instance categories c, m, r" in cause.evidence
    assert "2 node(s) checked" in cause.evidence
    assert "general-purpose" in cause.evidence


def test_preflight_runs_only_kubectl_get():
    cluster = Cluster(gpu_deployment(), pods=[gpu_pod()], nodes=TWO_NODES, nodepools=[CMR])
    run(cluster)
    assert cluster.argvs and all("get" in argv for argv in cluster.argvs)


def test_node_with_a_free_gpu_places_the_pod():
    cluster = Cluster(gpu_deployment(), pods=[gpu_pod()], nodes=[alloc("i-a"), alloc("i-gpu", 1)], nodepools=[CMR])
    result = run(cluster)
    assert result.exit_code == 0 and "i-gpu has 1 nvidia.com/gpu free" in result.summary


def test_gpu_in_use_by_another_pod_is_busy_and_not_terminal():
    holder = pod("trainer", spec_extra={"nodeName": "i-gpu"})
    holder["spec"]["containers"] = [{"name": "t", "image": "t:1", "resources": {"limits": {GPU: "1"}}}]
    cluster = Cluster(gpu_deployment(), pods=[gpu_pod(), holder], nodes=[alloc("i-gpu", 1)])
    result = run(cluster)
    assert result.exit_code == 1 and result.causes[0].code == "insufficient-resources"
    assert "in use" in result.causes[0].title


def test_pool_that_allows_gpu_categories_can_create_a_node():
    gpu = pool("gpu", [req(CATEGORY, "In", "g", "p")])
    result = run(Cluster(gpu_deployment(), pods=[gpu_pod()], nodes=TWO_NODES, nodepools=[CMR, gpu]))
    assert result.exit_code == 0 and "NodePool gpu can create one" in result.summary


def test_pool_that_never_mentions_gpus_is_counted_as_able_to_create_one():
    result = run(Cluster(gpu_deployment(), pods=[gpu_pod()], nodes=TWO_NODES, nodepools=[pool("default")]))
    assert result.exit_code == 0


def test_pool_with_a_gpu_count_requirement_is_counted():
    p = pool("gpu", [req("karpenter.k8s.aws/instance-gpu-count", "Gt", "0")])
    assert run(Cluster(gpu_deployment(), pods=[gpu_pod()], nodes=TWO_NODES, nodepools=[p])).exit_code == 0


def test_pool_that_forbids_gpu_instances_is_refused():
    p = pool("cpu", [req("karpenter.k8s.aws/instance-gpu-count", "DoesNotExist")])
    assert run(Cluster(gpu_deployment(), pods=[gpu_pod()], nodes=TWO_NODES, nodepools=[p])).exit_code == 1


def test_pool_limited_by_instance_family_without_gpu_types_is_refused():
    p = pool("m5", [req("karpenter.k8s.aws/instance-family", "In", "m5", "c5")])
    assert run(Cluster(gpu_deployment(), pods=[gpu_pod()], nodes=TWO_NODES, nodepools=[p])).exit_code == 1


def test_pool_with_a_used_up_gpu_limit_is_refused():
    p = pool("gpu", [req(CATEGORY, "In", "g")], limits={GPU: "4"}, used={GPU: "4"})
    result = run(Cluster(gpu_deployment(), pods=[gpu_pod()], nodes=TWO_NODES, nodepools=[p]))
    assert result.exit_code == 1 and "limit of 4" in result.causes[0].evidence


def test_pool_taint_the_pod_does_not_tolerate_is_refused_and_a_toleration_is_enough():
    taint = [{"key": GPU, "value": "true", "effect": "NoSchedule"}]
    p = pool("gpu", [req(CATEGORY, "In", "g")], taint)
    assert run(Cluster(gpu_deployment(), pods=[gpu_pod()], nodes=TWO_NODES, nodepools=[p])).exit_code == 1
    tolerant = gpu_pod(spec_extra={"tolerations": [{"key": GPU, "operator": "Exists"}]})
    assert run(Cluster(gpu_deployment(), pods=[tolerant], nodes=TWO_NODES, nodepools=[p])).exit_code == 0


def test_gpu_node_that_the_pod_cannot_use_because_of_a_taint_does_not_count():
    tainted = alloc("i-gpu", 1, taints=[{"key": GPU, "effect": "NoSchedule"}])
    result = run(Cluster(gpu_deployment(), pods=[gpu_pod()], nodes=[tainted], nodepools=[CMR]))
    assert result.exit_code == 1 and result.causes[0].code == "resource-unobtainable"
    assert "1 have 1 or more nvidia.com/gpu allocatable, 0 usable by this pod" in result.causes[0].evidence


def test_cluster_without_karpenter_is_decided_from_the_nodes_alone():
    result = run(Cluster(gpu_deployment(), pods=[gpu_pod()], nodes=TWO_NODES))
    assert result.exit_code == 1
    cause = result.causes[0]
    assert cause.code == "resource-unobtainable"
    assert "NodePools are not installed" in cause.evidence


def test_karpenter_no_instance_type_event_is_strong_evidence():
    msg = 'Failed to schedule pod, incompatible with nodepool "default", no instance type has enough resources'
    cluster = Cluster(
        gpu_deployment(),
        pods=[gpu_pod()],
        nodes=TWO_NODES,
        nodepools=[pool("default")],
        events=[event("web-1", "FailedScheduling", msg)],
    )
    result = run(cluster)
    assert result.exit_code == 1
    assert "Karpenter event" in result.causes[0].evidence and "no instance type has enough" in result.causes[0].evidence


def test_pod_template_is_used_when_no_pod_exists_yet():
    result = run(Cluster(gpu_deployment(), pods=[], nodes=TWO_NODES, nodepools=[CMR]))
    assert result.exit_code == 1 and result.causes[0].code == "resource-unobtainable"


def test_pods_that_are_already_placed_pass():
    placed = pod("web-1", spec_extra={"nodeName": "i-a"})
    result = run(Cluster(gpu_deployment(), pods=[placed], nodes=TWO_NODES))
    assert result.exit_code == 0 and "already placed" in result.summary


def test_workload_without_extended_resources_has_nothing_to_check():
    result = run(Cluster(deployment(available=0), pods=[], nodes=TWO_NODES))
    assert result.exit_code == 0 and "no extended resources" in result.summary


def test_unreadable_nodes_cannot_be_decided():
    result = run(Cluster(gpu_deployment(), pods=[gpu_pod()], nodes=None))
    assert result.exit_code == 3


def test_unreadable_nodepools_are_not_read_as_no_karpenter():
    cluster = Cluster(gpu_deployment(), pods=[gpu_pod()], nodes=TWO_NODES, nodepools=[CMR])
    run_orig = cluster.runner

    def forbidden(argv):
        if "nodepools.karpenter.sh" in argv:
            return 1, "", "Error from server (Forbidden): nodepools.karpenter.sh is forbidden"
        return run_orig(argv)

    cluster.runner = forbidden
    result = run(cluster)
    assert (result.outcome, result.exit_code) == ("error", 3)
    assert "cannot decide" in result.summary


def test_resource_without_a_rule_is_not_called_placeable():
    p = gpu_pod()
    p["spec"]["containers"][0]["resources"] = {"limits": {"example.com/fpga": "1"}}
    result = run(Cluster(gpu_deployment(), pods=[p], nodes=TWO_NODES, nodepools=[pool("default")]))
    assert result.exit_code == 3


def test_requests_take_the_larger_of_init_and_app_containers():
    p = pod()
    p["spec"]["containers"] = [
        {"name": "a", "resources": {"limits": {GPU: "1"}}},
        {"name": "b", "resources": {"limits": {GPU: "1", "cpu": "1"}}},
    ]
    p["spec"]["initContainers"] = [{"name": "i", "resources": {"limits": {GPU: "4"}}}]
    assert extended_requests(p) == {GPU: 4}


def test_cli_exit_codes_and_json(capsys):
    cluster = Cluster(gpu_deployment(), pods=[gpu_pod()], nodes=TWO_NODES, nodepools=[CMR, SYSTEM])
    assert main(["deployment/web", "-n", NS, "--preflight"], kube=cluster.kube()) == 1
    out = capsys.readouterr().out
    assert "Most likely cause: No node has enough nvidia.com/gpu and no NodePool can create one" in out
    assert main(["deployment/web", "-n", NS, "--preflight", "--json"], kube=cluster.kube()) == 1
    data = json.loads(capsys.readouterr().out)
    assert data["outcome"] == "failed" and data["causes"][0]["code"] == "resource-unobtainable"
    ok = Cluster(gpu_deployment(), pods=[gpu_pod()], nodes=[alloc("i-gpu", 1)])
    assert main(["deployment/web", "-n", NS, "--preflight"], kube=ok.kube()) == 0


def test_diagnose_names_the_unobtainable_resource_first():
    cluster = Cluster(gpu_deployment(), pods=[gpu_pod()], nodes=TWO_NODES, nodepools=[CMR, SYSTEM])
    causes = diagnose(cluster.kube(), gpu_deployment(), NS)
    assert [c.code for c in causes][:2] == ["resource-unobtainable", "insufficient-resources"]


def test_diagnose_adds_nothing_when_a_pool_can_create_the_node():
    gpu = pool("gpu", [req(CATEGORY, "In", "g")])
    cluster = Cluster(gpu_deployment(), pods=[gpu_pod()], nodes=TWO_NODES, nodepools=[gpu])
    assert [c.code for c in diagnose(cluster.kube(), gpu_deployment(), NS)] == ["insufficient-resources"]


def wait_for(cluster, fail_fast):
    clock = FakeClock()
    return clock, wait(
        cluster.kube(),
        "deployment/web",
        NS,
        timeout=60,
        interval=2,
        stall=30,
        fail_fast=fail_fast,
        clock=clock,
        sleep=clock.sleep,
    )


def test_fail_fast_stops_on_a_gpu_nobody_can_provide():
    cluster = Cluster(gpu_deployment(), pods=[gpu_pod()], nodes=TWO_NODES, nodepools=[CMR, SYSTEM])
    clock, result = wait_for(cluster, True)
    assert (result.outcome, result.exit_code) == ("failed", EXIT_FAILED)
    assert result.causes[0].code == "resource-unobtainable"
    assert clock.now < 10


def test_without_fail_fast_the_wait_still_runs_to_the_timeout():
    cluster = Cluster(gpu_deployment(), pods=[gpu_pod()], nodes=TWO_NODES, nodepools=[CMR, SYSTEM])
    _, result = wait_for(cluster, False)
    assert result.exit_code == EXIT_TIMEOUT


def test_fail_fast_keeps_waiting_when_a_pool_can_create_the_gpu_node():
    gpu = pool("gpu", [req(CATEGORY, "In", "g")])
    cluster = Cluster(gpu_deployment(), pods=[gpu_pod()], nodes=TWO_NODES, nodepools=[gpu])
    _, result = wait_for(cluster, True)
    assert result.exit_code == EXIT_TIMEOUT


def test_fail_fast_keeps_waiting_when_the_gpu_is_only_in_use():
    holder = pod("trainer", spec_extra={"nodeName": "i-gpu"})
    holder["spec"]["containers"] = [{"name": "t", "image": "t:1", "resources": {"limits": {GPU: "1"}}}]
    cluster = Cluster(gpu_deployment(), pods=[gpu_pod(), holder], nodes=[alloc("i-gpu", 1)])
    _, result = wait_for(cluster, True)
    assert result.exit_code == EXIT_TIMEOUT
