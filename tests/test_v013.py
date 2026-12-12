"""Cases from the EKS v1.37.1 run of 2026-12-08, issues #1 to #4.

The scheduler message and the timings are the ones in docs/e2e/eks-v1.37.1/. The objects are hand-written.
"""

from builders import NS, Cluster, FakeClock, deployment, node, pending_unschedulable, pod, waiting_pod
from fake_llm import FakeLlm

from kwait.diagnose import diagnose
from kwait.kube import Kube, KubectlError
from kwait.llm import LlmConfig, Rung
from kwait.waiter import EXIT_READY, EXIT_TIMEOUT, wait

# ---- #1: only tainted nodes are left, and the message does not mention the pod's node selector

ONLY_TAINTS = "0/2 nodes are available: 2 node(s) had untolerated taint(s). preemption: 0/2 nodes are available: 2 Preemption is not helpful for scheduling."
SYSTEM = node("i-system", {"karpenter.sh/nodepool": "system"}, [{"key": "CriticalAddonsOnly", "effect": "NoSchedule"}])


def selector_pod(spec_extra):
    p = pending_unschedulable("web-1", ONLY_TAINTS)
    p["spec"].update(spec_extra)
    return p


def causes_for(p, nodes):
    return diagnose(Cluster(deployment(), pods=[p], nodes=nodes).kube(), deployment(available=0), NS)


def test_node_selector_that_no_node_has_ranks_above_taints():
    causes = causes_for(selector_pod({"nodeSelector": {"disktype": "ssd"}}), [SYSTEM])
    assert [c.code for c in causes] == ["affinity", "taints"]
    assert "disktype=ssd" in causes[0].evidence


def test_taints_stay_first_when_a_node_has_the_selected_label():
    tainted_ssd = node("i-ssd", {"disktype": "ssd"}, [{"key": "dedicated", "effect": "NoSchedule"}])
    causes = causes_for(selector_pod({"nodeSelector": {"disktype": "ssd"}}), [SYSTEM, tainted_ssd])
    assert [c.code for c in causes] == ["taints"]


def test_taints_stay_first_when_nodes_cannot_be_read():
    causes = causes_for(selector_pod({"nodeSelector": {"disktype": "ssd"}}), None)
    assert [c.code for c in causes] == ["taints"]


def test_pod_without_node_constraints_does_not_list_nodes():
    cluster = Cluster(deployment(), pods=[pending_unschedulable("web-1", ONLY_TAINTS)], nodes=[SYSTEM])
    causes = diagnose(cluster.kube(), deployment(available=0), NS)
    assert [c.code for c in causes] == ["taints"]
    assert not any("nodes" in argv for argv in cluster.argvs)


def affinity(*terms):
    return {
        "affinity": {
            "nodeAffinity": {"requiredDuringSchedulingIgnoredDuringExecution": {"nodeSelectorTerms": list(terms)}}
        }
    }


def test_required_affinity_that_no_node_matches_ranks_above_taints():
    term = {"matchExpressions": [{"key": "zone", "operator": "In", "values": ["z1", "z2"]}]}
    causes = causes_for(selector_pod(affinity(term)), [SYSTEM, node("i-z3", {"zone": "z3"})])
    assert causes[0].code == "affinity" and "zone in (z1,z2)" in causes[0].evidence


def test_affinity_terms_are_ored():
    no = {"matchExpressions": [{"key": "zone", "operator": "In", "values": ["z9"]}]}
    yes = {"matchExpressions": [{"key": "zone", "operator": "Exists"}]}
    causes = causes_for(selector_pod(affinity(no, yes)), [node("i-z3", {"zone": "z3"})])
    assert [c.code for c in causes] == ["taints"]


def test_affinity_that_has_no_label_selector_form_is_left_to_the_scheduler():
    term = {"matchExpressions": [{"key": "cores", "operator": "Gt", "values": ["64"]}]}
    causes = causes_for(selector_pod(affinity(term)), [SYSTEM])
    assert [c.code for c in causes] == ["taints"]


# ---- #1, second form: the cluster has no nodes, and no Karpenter NodePool can create one with the label

NO_NODES = "no nodes available to schedule pods"


def nodepool(name, labels=None, requirements=None, taints=None):
    return {
        "kind": "NodePool",
        "metadata": {"name": name},
        "spec": {
            "template": {
                "metadata": {"labels": labels or {}},
                "spec": {"requirements": requirements or [], "taints": taints or []},
            }
        },
    }


AUTO_MODE_POOLS = [
    nodepool(
        "general-purpose",
        requirements=[
            {"key": "karpenter.sh/capacity-type", "operator": "In", "values": ["on-demand"]},
            {"key": "eks.amazonaws.com/instance-category", "operator": "In", "values": ["c", "m", "r"]},
        ],
    ),
    nodepool(
        "system",
        requirements=[{"key": "karpenter.sh/capacity-type", "operator": "In", "values": ["on-demand"]}],
        taints=[{"key": "CriticalAddonsOnly", "effect": "NoSchedule"}],
    ),
]


def zero_node_causes(spec_extra, pools):
    p = pending_unschedulable("web-1", NO_NODES)
    p["spec"].update(spec_extra)
    cluster = Cluster(deployment(), pods=[p], nodes=[], nodepools=pools)
    return diagnose(cluster.kube(), deployment(available=0), NS)


def test_no_nodes_and_no_nodepool_offers_the_label_reports_affinity():
    causes = zero_node_causes({"nodeSelector": {"disktype": "ssd"}}, AUTO_MODE_POOLS)
    assert causes[0].code == "affinity"
    assert "disktype=ssd" in causes[0].evidence and "NodePool" in causes[0].evidence


def test_no_nodes_but_a_nodepool_offers_the_label_stays_unschedulable():
    pools = AUTO_MODE_POOLS + [nodepool("fast", labels={"disktype": "ssd"})]
    causes = zero_node_causes({"nodeSelector": {"disktype": "ssd"}}, pools)
    assert [c.code for c in causes] == ["unschedulable"]


def test_no_nodes_and_a_requirement_offers_the_value():
    pools = [nodepool("fast", requirements=[{"key": "disktype", "operator": "In", "values": ["ssd", "nvme"]}])]
    assert [c.code for c in zero_node_causes({"nodeSelector": {"disktype": "ssd"}}, pools)] == ["unschedulable"]


def test_well_known_labels_are_left_to_the_scheduler():
    causes = zero_node_causes({"nodeSelector": {"topology.kubernetes.io/zone": "us-east-2a"}}, AUTO_MODE_POOLS)
    assert [c.code for c in causes] == ["unschedulable"]


def test_no_nodes_without_karpenter_stays_unschedulable():
    assert [c.code for c in zero_node_causes({"nodeSelector": {"disktype": "ssd"}}, None)] == ["unschedulable"]


def pvc_pod(message):
    p = pending_unschedulable("web-1", message)
    p["spec"]["volumes"] = [{"name": "data", "persistentVolumeClaim": {"claimName": "data"}}]
    return p


PENDING_PVC = {
    "data": {
        "kind": "PersistentVolumeClaim",
        "metadata": {"name": "data"},
        "spec": {"storageClassName": "does-not-exist"},
        "status": {"phase": "Pending"},
    }
}


def test_missing_storage_class_is_reported_when_there_are_no_nodes():
    cluster = Cluster(deployment(), pods=[pvc_pod(NO_NODES)], pvcs=PENDING_PVC, storageclasses=["gp2"])
    causes = diagnose(cluster.kube(), deployment(available=0), NS)
    assert causes[0].code == "pvc-unbound" and "does-not-exist does not exist" in causes[0].evidence
    assert causes[0].evidence.count("PersistentVolumeClaim data") == 1


def test_pending_claim_with_an_existing_storage_class_is_not_a_cause():
    pvcs = {"data": dict(PENDING_PVC["data"], spec={"storageClassName": "gp2"})}
    cluster = Cluster(deployment(), pods=[pvc_pod(NO_NODES)], pvcs=pvcs, storageclasses=["gp2"])
    assert [c.code for c in diagnose(cluster.kube(), deployment(available=0), NS)] == ["unschedulable"]


# ---- #2: a cause printed during the wait must not be lost from the final result


def test_final_result_keeps_the_last_printed_cause():
    crashing = waiting_pod("web-1", "CrashLoopBackOff", last={"reason": "Error", "exitCode": 1}, restarts=2)
    between = pod(
        "web-1", phase="Pending", ready=False, containers=[], conditions=[{"type": "Ready", "status": "False"}]
    )

    class Flip(Cluster):
        def runner(self, argv):  # crashing during the wait, between restarts at the timeout
            self.data["pods"] = [crashing if self.clock.now < 20 else between]
            return super().runner(argv)

    cluster = Flip(deployment(available=0))
    clock = cluster.clock = FakeClock()
    printed = []
    result = wait(
        cluster.kube(),
        "deployment/web",
        NS,
        timeout=30,
        interval=2,
        stall=10,
        clock=clock,
        sleep=clock.sleep,
        report=printed.append,
    )
    assert result.exit_code == EXIT_TIMEOUT
    assert "keeps crashing" in printed[0]
    assert [c.code for c in result.causes] == ["crash-loop"]


# ---- #3: first_completion_at_seconds is the first completion, not the last one


def test_first_completion_time_is_kept_during_the_settle_period():
    with FakeLlm() as s:
        clock = FakeClock()
        result = wait(
            Cluster(deployment(), pods=[pod("web-1")]).kube(),
            "deployment/web",
            NS,
            timeout=60,
            interval=2,
            clock=clock,
            sleep=clock.sleep,
            llm=LlmConfig(url=s.url, timeout=5, connect_timeout=2),
            settle=10,
        )
    assert result.exit_code == EXIT_READY
    assert result.llm.attempts > 1
    assert result.llm.completion_at == 0 and result.llm.ready_at == 0
    assert result.elapsed >= 10


def scripted(outcomes, clock, step=0.0):
    calls = iter(outcomes)

    def probe(cfg, base):
        clock.now += step
        ok = next(calls, True)
        return (
            Rung("completion", True, 200, "ok", model="m", sample="ready")
            if ok
            else Rung("completion", False, 503, "loading", model="m")
        )

    return probe


def test_a_failure_after_a_success_restarts_the_completion_time():
    clock = FakeClock()
    result = wait(
        Cluster(deployment(), pods=[pod("web-1")]).kube(),
        "deployment/web",
        NS,
        timeout=60,
        interval=2,
        clock=clock,
        sleep=clock.sleep,
        llm=LlmConfig(url="http://x"),
        settle=6,
        llm_probe=scripted([True, False, True], clock),
    )
    assert result.exit_code == EXIT_READY
    assert result.llm.completion_at == 4  # the success after the failure, not the first one at 0


def test_gap_is_measured_from_the_last_time_the_resource_became_ready():
    frames = [deployment(), deployment(available=0)] + [deployment()] * 20
    clock = FakeClock()
    result = wait(
        Cluster(frames, pods=[pod("web-1")]).kube(),
        "deployment/web",
        NS,
        timeout=60,
        interval=2,
        clock=clock,
        sleep=clock.sleep,
        llm=LlmConfig(url="http://x"),
        settle=0,
        llm_probe=scripted([False, True], clock),
    )
    assert result.llm.ready_at == 4 and result.llm.completion_at == 4


# ---- #4: slow kubectl calls must not push kwait far past --timeout


class Slow(Cluster):
    """Every kubectl call takes `delay` seconds of the fake clock, like an exec credential plugin."""

    def __init__(self, *a, delay=5.0, **kw):
        super().__init__(*a, **kw)
        self.delay, self.clock = delay, FakeClock()

    def runner(self, argv):
        self.clock.now += self.delay
        return super().runner(argv)


def test_timeout_holds_when_every_kubectl_call_is_slow():
    pods = [waiting_pod("web-1", "ImagePullBackOff", "not found", restarts=0)]
    cluster = Slow(deployment(available=0), pods=pods, delay=5)
    result = wait(
        cluster.kube(),
        "deployment/web",
        NS,
        timeout=90,
        interval=2,
        stall=10,
        clock=cluster.clock,
        sleep=cluster.clock.sleep,
    )
    assert result.exit_code == EXIT_TIMEOUT
    assert result.elapsed <= 90 + 9 + 5  # timeout, grace (10% of 90), one call in flight
    assert result.causes and result.causes[0].code == "image-pull"


def test_final_result_keeps_the_printed_cause_when_the_deadline_cuts_the_last_look():
    # During the wait the node query runs and affinity ranks first. At the timeout the deadline stops the node
    # query, so a fresh look would only see the taints from the scheduler message.
    p = selector_pod({"nodeSelector": {"disktype": "ssd"}})

    class CutAtTimeout(Slow):
        def runner(self, argv):
            if "nodes" in argv and self.clock.now >= 45:
                from kwait.kube import KubectlError as E

                raise E("kubectl did not answer", deadline=True)
            return super().runner(argv)

    cluster = CutAtTimeout(deployment(available=0), pods=[p], nodes=[SYSTEM], delay=1)
    printed = []
    result = wait(
        cluster.kube(),
        "deployment/web",
        NS,
        timeout=45,
        interval=2,
        stall=10,
        clock=cluster.clock,
        sleep=cluster.clock.sleep,
        report=printed.append,
    )
    assert "matches no node" in printed[0]
    assert [c.code for c in result.causes][:2] == ["affinity", "taints"]


def test_stall_message_reports_the_time_without_change():
    pods = [waiting_pod("web-1", "ImagePullBackOff", "not found", restarts=0)]
    cluster = Slow(deployment(available=0), pods=pods, delay=4)
    printed = []
    wait(
        cluster.kube(),
        "deployment/web",
        NS,
        timeout=60,
        interval=2,
        stall=10,
        clock=cluster.clock,
        sleep=cluster.clock.sleep,
        report=printed.append,
    )
    seconds = int(printed[0].split("No change for ")[1].split("s.")[0])
    assert 10 <= seconds <= 16  # one poll of a slow call past the stall time, not the time diagnose takes


def test_kubectl_gets_a_request_timeout_from_the_time_left():
    cluster = Cluster(deployment())
    kube = cluster.kube()
    clock = FakeClock()
    kube.set_deadline(30, clock)
    clock.now = 12.5
    kube.get("deployment/web", namespace=NS)
    assert "--request-timeout=18s" in cluster.argvs[-1]
    clock.now = 31
    try:
        kube.get("deployment/web", namespace=NS)
        raise AssertionError("expected the deadline to stop the call")
    except KubectlError as exc:
        assert exc.deadline


def test_no_request_timeout_without_a_deadline():
    cluster = Cluster(deployment())
    Kube(runner=cluster.runner).get("deployment/web", namespace=NS)
    assert not any(a.startswith("--request-timeout") for a in cluster.argvs[-1])
