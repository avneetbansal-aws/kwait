"""Issue #11: a scheduling problem and a readiness failure in the same rollout.
Expected result, written first: the scheduling cause prints first (affinity, or unschedulable when the scheduler
message holds only the generic text) and probe-failing is also listed. The objects are hand-written.
"""

import pytest
from builders import NS, Cluster, deployment, event, pending_unschedulable, pod

from kwait.diagnose import diagnose

ANTI_AFFINITY = "0/1 nodes are available: 1 node(s) didn't match pod anti-affinity rules. preemption: 0/1 nodes are available: 1 node(s) didn't match pod anti-affinity rules."
GENERIC = "0/1 nodes are available: 1 node(s) were unschedulable. preemption: 0/1 nodes are available: 1 Preemption is not helpful for scheduling."
PROBE = "Readiness probe failed: HTTP probe failed with statuscode: 404"


def _diagnose(message):
    probe = {"httpGet": {"path": "/does-not-exist", "port": 80}, "periodSeconds": 2}
    running = pod(
        "web-abc-1",
        phase="Running",
        ready=False,
        containers=[
            {"name": "app", "image": "nginx:1.27", "ready": False, "restartCount": 0, "state": {"running": {}}}
        ],
        spec_extra={"containers": [{"name": "app", "image": "nginx:1.27", "readinessProbe": probe}]},
    )
    pending = pending_unschedulable("web-abc-2", message)
    cluster = Cluster(
        deployment(replicas=2, updated=2, total=2, available=0),
        pods=[running, pending],
        events=[event("web-abc-1", "Unhealthy", PROBE)],
    )
    return diagnose(cluster.kube(), deployment(replicas=2, updated=2, total=2, available=0), NS)


@pytest.mark.parametrize(
    "message, first",
    [(ANTI_AFFINITY, "affinity"), (GENERIC, "unschedulable")],
)
def test_scheduling_problem_ranks_above_a_failing_readiness_probe(message, first):
    causes = _diagnose(message)
    codes = [c.code for c in causes]
    assert codes[0] == first
    assert "probe-failing" in codes
    assert codes.index(first) < codes.index("probe-failing")
    by_code = {c.code: c for c in causes}
    assert by_code["probe-failing"].pods == ["web-abc-1"]
    assert by_code[first].pods == ["web-abc-2"]
    assert "404" in by_code["probe-failing"].evidence
