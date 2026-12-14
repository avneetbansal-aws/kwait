"""Defects found by the EKS Auto Mode run of 2026-12-14: a cluster with zero nodes and a general-purpose NodePool
that allows the instance categories c, m and r (label eks.amazonaws.com/instance-category).

The pod, NodePool and event objects follow the output recorded in that run (names changed). The pod condition message
is the scheduler text for a cluster without nodes.
"""

import json

from builders import NS, Cluster, FakeClock, deployment, event, pending_unschedulable

from kwait.cli import main
from kwait.preflight import preflight
from kwait.waiter import EXIT_FAILED, EXIT_TIMEOUT, wait

GPU = "nvidia.com/gpu"
NO_NODES = "no nodes available to schedule pods"
EKS_CATEGORY = "eks.amazonaws.com/instance-category"
KARPENTER_EVENT = (
    "Failed to schedule pod, did not tolerate taint (taint=CriticalAddonsOnly:NoSchedule); no instance type has "
    "enough resources, requirements=eks.amazonaws.com/instance-category In [c m r], "
    "eks.amazonaws.com/instance-generation Exists >=5, eks.amazonaws.com/nodeclass In [default], "
    "karpenter.sh/capacity-type In [on-demand], karpenter.sh/initialized In [true], "
    'karpenter.sh/nodepool In [general-purpose], resources={"nvidia.com/gpu":"1","pods":"1"}'
)


def req(key, operator, *values):
    return {"key": key, "operator": operator, "values": list(values)}


def nodepool(name, requirements, taints=()):
    return {
        "apiVersion": "karpenter.sh/v1",
        "kind": "NodePool",
        "metadata": {"name": name},
        "spec": {
            "template": {
                "spec": {
                    "nodeClassRef": {"group": "eks.amazonaws.com", "kind": "NodeClass", "name": "default"},
                    "requirements": requirements,
                    "taints": list(taints),
                }
            }
        },
        "status": {"resources": {"cpu": "0", "memory": "0", "nodes": "0", "pods": "0"}},
    }


def general_purpose(category=None):
    return nodepool(
        "general-purpose",
        [
            req("karpenter.sh/capacity-type", "In", "on-demand"),
            category or req(EKS_CATEGORY, "In", "c", "m", "r"),
            req("eks.amazonaws.com/instance-generation", "Gt", "4"),
            req("kubernetes.io/arch", "In", "amd64"),
            req("kubernetes.io/os", "In", "linux"),
        ],
    )


SYSTEM = nodepool(
    "system",
    [req(EKS_CATEGORY, "In", "c", "m", "r")],
    [{"key": "CriticalAddonsOnly", "effect": "NoSchedule"}],
)


def gpu_pod():
    p = pending_unschedulable("web-6cbbcdcfbd-sszmr", NO_NODES)
    p["spec"]["containers"] = [
        {"name": "web", "image": "nginx:1.27", "resources": {"limits": {GPU: "1"}, "requests": {GPU: "1"}}}
    ]
    p["spec"]["tolerations"] = [{"key": GPU, "operator": "Exists", "effect": "NoSchedule"}]
    return p


def gpu_deployment():
    d = deployment(replicas=1, updated=1, total=1, available=0)
    d["spec"]["template"]["spec"] = {
        "containers": [{"name": "web", "image": "nginx:1.27", "resources": {"limits": {GPU: "1"}}}]
    }
    return d


def events():
    return [
        event("web-6cbbcdcfbd-sszmr", "FailedScheduling", NO_NODES),
        event("web-6cbbcdcfbd-sszmr", "FailedScheduling", KARPENTER_EVENT),
    ]


def cluster(pools, with_events=True):
    return Cluster(
        gpu_deployment(), pods=[gpu_pod()], events=events() if with_events else [], nodes=[], nodepools=pools
    )


def wait_for(c):
    clock = FakeClock()
    result = wait(
        c.kube(), "deployment/web", NS, timeout=60, interval=2, stall=30, fail_fast=True, clock=clock, sleep=clock.sleep
    )
    return clock, result


def test_preflight_names_the_categories_the_pool_allows():
    result = preflight(cluster([general_purpose(), SYSTEM]).kube(), "deployment/web", NS)
    assert (result.outcome, result.exit_code) == ("failed", 1)
    evidence = result.causes[0].evidence
    assert result.causes[0].code == "resource-unobtainable"
    assert "NodePool general-purpose allows instance categories c, m, r, which have no GPU instance types" in evidence
    assert "0 node(s) checked" in evidence


def test_preflight_verdict_does_not_depend_on_the_karpenter_event():
    result = preflight(cluster([general_purpose(), SYSTEM], with_events=False).kube(), "deployment/web", NS)
    assert result.exit_code == 1 and result.causes[0].code == "resource-unobtainable"
    assert "allows instance categories c, m, r" in result.causes[0].evidence
    assert "Karpenter event" not in result.causes[0].evidence


def test_the_karpenter_event_stays_as_supporting_evidence():
    result = preflight(cluster([general_purpose()]).kube(), "deployment/web", NS)
    assert "Karpenter event: Failed to schedule pod" in result.causes[0].evidence


def test_family_requirement_with_the_eks_label_is_read():
    pool = general_purpose(req("eks.amazonaws.com/instance-family", "In", "m5", "c6i"))
    result = preflight(cluster([pool], with_events=False).kube(), "deployment/web", NS)
    assert result.exit_code == 1
    assert "allows instance families c6i, m5, which have no GPU instance types" in result.causes[0].evidence


def test_a_pool_that_allows_a_gpu_category_is_not_refused():
    pool = general_purpose(req(EKS_CATEGORY, "In", "c", "g"))
    assert preflight(cluster([pool], with_events=False).kube(), "deployment/web", NS).exit_code == 0


def test_notin_exists_or_no_category_requirement_stay_undecided_by_category():
    for category in (req(EKS_CATEGORY, "NotIn", "c"), req(EKS_CATEGORY, "Exists")):
        result = preflight(cluster([general_purpose(category)], with_events=False).kube(), "deployment/web", NS)
        assert result.exit_code == 0, category
    bare = nodepool("open", [req("kubernetes.io/os", "In", "linux")])
    assert preflight(cluster([bare], with_events=False).kube(), "deployment/web", NS).exit_code == 0


def test_fail_fast_stops_with_zero_nodes_and_the_no_nodes_scheduler_message():
    clock, result = wait_for(cluster([general_purpose(), SYSTEM]))
    assert (result.outcome, result.exit_code) == ("failed", EXIT_FAILED)
    assert result.causes[0].code == "resource-unobtainable"
    assert clock.now < 10


def test_fail_fast_keeps_waiting_when_the_check_is_inconclusive():
    pool = general_purpose(req(EKS_CATEGORY, "Exists"))
    _, result = wait_for(cluster([pool], with_events=False))
    assert result.exit_code == EXIT_TIMEOUT


def test_fail_fast_keeps_waiting_when_the_nodes_cannot_be_read():
    c = cluster([general_purpose()])
    c.nodes = None
    _, result = wait_for(c)
    assert result.exit_code == EXIT_TIMEOUT


def test_preflight_cli_exit_code_and_json(capsys):
    c = cluster([general_purpose(), SYSTEM])
    code = main(["deployment/web", "-n", NS, "--preflight", "--json"], kube=c.kube())
    out = json.loads(capsys.readouterr().out)
    assert code == 1 and out["causes"][0]["code"] == "resource-unobtainable"


def test_preflight_reads_the_pods_of_every_namespace_only_when_a_node_has_the_resource():
    c = cluster([general_purpose()])
    preflight(c.kube(), "deployment/web", NS)
    assert len(c.argvs) == 5  # the workload, its pods, events, nodes and NodePools (6 before: also pods -A)
    assert not any("-A" in argv for argv in c.argvs)
