"""Cases reported from the EKS and GPU runs of 2026-12-08 (handoffs H-20261207-01e and the GPU follow-up).

The scheduler and event messages are the texts quoted in those handoffs.
"""

from builders import NS, Cluster, FakeClock, deployment, event, pending_unschedulable, pod, waiting_pod
from fake_llm import FakeLlm

from kwait.diagnose import diagnose
from kwait.llm import LlmConfig
from kwait.status import PROGRESSING, evaluate
from kwait.waiter import EXIT_READY, EXIT_TIMEOUT, wait


def running_pod(name, restarts, ready=True, last=None):
    cs = {"name": "app", "image": "busybox:1.36", "ready": ready, "restartCount": restarts, "state": {"running": {}}}
    if last:
        cs["lastState"] = {"terminated": last}
    return pod(name, containers=[cs], conditions=[{"type": "Ready", "status": "True" if ready else "False"}])


class Sequence(Cluster):
    """Each poll of the target returns the next (deployment, pods) pair, then repeats the last one."""

    def __init__(self, frames, **kw):
        super().__init__([f[0] for f in frames], **kw)
        self.frames = frames

    def runner(self, argv):
        if "pods" in argv:
            idx = max(0, min(self.target_calls() - 1, len(self.frames) - 1))
            self.data["pods"] = self.frames[idx][1]
        return super().runner(argv)


def run(cluster, timeout=90, settle=None, **kw):
    clock = FakeClock()
    extra = {} if settle is None else {"settle": settle}
    return wait(
        cluster.kube(),
        "deployment/web",
        NS,
        timeout=timeout,
        interval=2,
        stall=10,
        clock=clock,
        sleep=clock.sleep,
        **extra,
        **kw,
    )


# ---- Bug 1: a crash-looping pod is briefly available between crashes

OOM = {"reason": "OOMKilled", "exitCode": 137}


def crash_frames():
    down = deployment(available=0)
    up = deployment()
    frames = []
    for restart in range(1, 30):
        frames.append((down, [waiting_pod("web-1", "CrashLoopBackOff", last=OOM, restarts=restart)]))
        frames.append((up, [running_pod("web-1", restart, last=OOM)]))  # one poll of "1/1 available"
        frames.append((down, [waiting_pod("web-1", "CrashLoopBackOff", last=OOM, restarts=restart + 1)]))
    return frames


def test_crash_looping_pod_that_is_briefly_available_is_not_ready():
    result = run(Sequence(crash_frames()))
    assert result.exit_code == EXIT_TIMEOUT
    assert result.causes[0].code == "oom-killed"


def test_healthy_deployment_is_ready_after_the_settle_period():
    result = run(Cluster(deployment(), pods=[running_pod("web-1", 0)]), settle=6)
    assert result.exit_code == EXIT_READY
    assert 6 <= result.elapsed <= 10


def test_restart_during_settle_restarts_the_settle_period():
    frames = [
        (deployment(), [running_pod("web-1", 0)]),
        (deployment(), [running_pod("web-1", 0)]),
        (deployment(), [running_pod("web-1", 1, last={"reason": "Error", "exitCode": 1})]),
    ]
    frames += [(deployment(), [running_pod("web-1", 1)])] * 10
    result = run(Sequence(frames), settle=6)
    assert result.exit_code == EXIT_READY and result.elapsed >= 10


def test_min_ready_seconds_extends_the_settle_period():
    dep = deployment()
    dep["spec"]["minReadySeconds"] = 20
    result = run(Cluster(dep, pods=[running_pod("web-1", 0)]), settle=4)
    assert result.exit_code == EXIT_READY and result.elapsed >= 20


def test_settle_zero_keeps_the_old_behaviour():
    result = run(Cluster(deployment(), pods=[running_pod("web-1", 0)]), settle=0)
    assert result.exit_code == EXIT_READY and result.elapsed == 0


# ---- Bug 2: taints from a system node pool hide the pod's own node selector

EKS_SELECTOR = (
    "0/2 nodes are available: 1 node(s) had untolerated taint(s), 1 node(s) didn't match Pod's node affinity/selector"
)


def first_cause(message):
    cluster = Cluster(deployment(), pods=[pending_unschedulable("web-1", message)])
    return diagnose(cluster.kube(), deployment(available=0), NS)


def test_node_selector_ranks_above_taints_from_other_nodes():
    causes = first_cause(
        EKS_SELECTOR + ". preemption: 0/2 nodes are available: 2 Preemption is not helpful for scheduling."
    )
    assert [c.code for c in causes] == ["affinity", "taints"]


def test_taints_stay_first_when_every_node_is_tainted():
    causes = first_cause("0/3 nodes are available: 3 node(s) had untolerated taint {dedicated: gpu}.")
    assert causes[0].code == "taints"


# ---- Finding 1: cloud capacity and extended resources

GPU_MSG = (
    "0/2 nodes are available: 2 Insufficient cpu, 2 Insufficient memory, 2 Insufficient nvidia.com/gpu. "
    "preemption: 0/2 nodes are available: 2 No preemption victims found for incoming pod."
)


def test_extended_resource_ranks_above_cpu_and_memory():
    causes = first_cause(GPU_MSG)
    assert causes[0].code == "insufficient-resources" and "nvidia.com/gpu" in causes[0].title


def test_cloud_capacity_error_ranks_first_with_instance_types_and_zones():
    pods = [pending_unschedulable("web-1", GPU_MSG)]
    events = [
        event("web-1", "Nominated", "Pod should schedule on: nodeclaim/gpu-abcde"),
        event(
            "gpu-abcde",
            "InsufficientCapacityError",
            "NodeClaim gpu-abcde event: creating instance, insufficient capacity, InsufficientInstanceCapacity: "
            "We currently do not have sufficient g5.xlarge capacity in the Availability Zone you requested (us-west-2a).",
            kind="NodeClaim",
        ),
        event(
            "web-1",
            "InsufficientCapacityError",
            "InsufficientInstanceCapacity: We currently do not have sufficient g6.xlarge capacity in the Availability Zone you requested (us-west-2b).",
        ),
    ]
    causes = diagnose(Cluster(deployment(), pods=pods, events=events).kube(), deployment(available=0), NS)
    assert causes[0].code == "cloud-capacity"
    assert "g5.xlarge" in causes[0].evidence and "g6.xlarge" in causes[0].evidence
    assert "us-west-2a" in causes[0].evidence and "us-west-2b" in causes[0].evidence
    assert causes[1].code == "insufficient-resources" and "nvidia.com/gpu" in causes[1].title


# ---- Finding 2: known vLLM Service name problem


def test_vllm_service_named_vllm_gets_a_hint():
    p = waiting_pod("web-1", "CrashLoopBackOff", last={"reason": "Error", "exitCode": 1}, restarts=5)
    p["spec"]["containers"][0]["image"] = "vllm/vllm-openai:v0.35.0"
    svc = {"kind": "Service", "metadata": {"name": "vllm", "namespace": NS}, "spec": {"selector": {"app": "web"}}}
    causes = diagnose(Cluster(deployment(), pods=[p], services=[svc]).kube(), deployment(available=0), NS)
    assert causes[0].code == "vllm-service-links" and "enableServiceLinks" in causes[0].evidence
    assert "crash-loop" in [c.code for c in causes]


def test_no_vllm_hint_when_service_links_are_disabled():
    p = waiting_pod("web-1", "CrashLoopBackOff", last={"reason": "Error", "exitCode": 1}, restarts=5)
    p["spec"]["containers"][0]["image"] = "vllm/vllm-openai:v0.35.0"
    p["spec"]["enableServiceLinks"] = False
    svc = {"kind": "Service", "metadata": {"name": "vllm", "namespace": NS}, "spec": {"selector": {"app": "web"}}}
    causes = diagnose(Cluster(deployment(), pods=[p], services=[svc]).kube(), deployment(available=0), NS)
    assert causes[0].code == "crash-loop"


# ---- Finding 3: timing fields


def test_deployment_with_old_pod_still_counted_is_not_ready():
    # Recreate rollout just started: the controller saw the new spec, but the counts still describe the old pod.
    dep = deployment(generation=3, observed=3, updated=0, total=1, available=1)
    assert evaluate(dep).state == PROGRESSING


def test_deployment_counts_ready_replicas():
    dep = deployment()
    dep["status"]["readyReplicas"] = 0
    assert evaluate(dep).state == PROGRESSING


def test_first_completion_is_not_later_than_elapsed():
    from kwait.llm import probe as real_probe

    with FakeLlm(fail_completions=2) as s:
        clock = FakeClock()

        def slow_probe(cfg, base):
            clock.now += 3.0  # the probe itself takes time
            return real_probe(cfg, base)

        result = wait(
            Cluster(deployment(), pods=[running_pod("web-1", 0)]).kube(),
            "deployment/web",
            NS,
            timeout=60,
            interval=2,
            clock=clock,
            sleep=clock.sleep,
            llm=LlmConfig(url=s.url, timeout=5, connect_timeout=2),
            llm_probe=slow_probe,
            settle=0,
        )
    assert result.exit_code == EXIT_READY
    assert result.llm.completion_at <= result.elapsed
