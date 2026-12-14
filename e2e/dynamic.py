"""Dynamic scenarios: behaviour over time and scale. Kept out of the eight-version push matrix.
Run with: python e2e/run.py --set dynamic --out docs/e2e/dynamic-<cluster>

Expectations, written before any run
  crash-after-settle       The container serves for 40 s and then exits 1. With the default settle period
                           (10 s) kwait sees a ready deployment that stayed stable long enough, so it reports
                           ready: exit 0, no cause. The README lists crashes after the settle period as not covered.
  crash-after-settle-high  Same manifest with --settle 60. The restart at about 40 s resets the settle clock,
                           so kwait must not report ready. Expected exit 2 and crash-loop as the first cause.
  flapping-readiness       The readiness probe passes for 5 s and fails for 5 s, shorter than the default settle
                           period of 10 s. kwait must never print ready. Expected exit 2, first cause probe-failing.
  scale-healthy            300 pause pods, all healthy. Expected exit 0, no cause.
  scale-crash-fraction     300 pods, those whose hostname ends in 0 to 4 exit 1, so a fraction crash. Expected exit 2,
                           first cause crash-loop.
  slow-rollout-passes      Three replicas, maxSurge 0, maxUnavailable 1, and a container that needs about 60 s to stop
                           (terminationGracePeriodSeconds 120). A template change is applied about 45 s after the first
                           apply. The rollout replaces one pod at a time and takes minutes. With --timeout 420 and no
                           progress limit kwait must wait it out: exit 0, no cause. If the progress line stays the same
                           while an old pod terminates, the stall message must name that pod ("Waiting for pod ... to
                           terminate (grace period 120 s, terminating for N s)") and not "No known cause found".
  slow-rollout-progress-timeout
                           The same rollout with --progress-timeout 30, shorter than the 60 s a pod needs to stop. If the
                           observed state stays the same for 30 s, kwait must end the wait with exit 2 and the first cause
                           pod-terminating. This shows the limit working and why it must be larger than the longest step.
"""

from __future__ import annotations

import json

from scenarios import deployment

SERVE_THEN_EXIT = "nginx -g 'daemon off;' & sleep 40; exit 1"
CRASH_MANIFEST = deployment(
    "web",
    replicas=1,
    command='        command: ["sh", "-c", ' + json.dumps(SERVE_THEN_EXIT) + "]\n",
    extra_container="        readinessProbe: {httpGet: {path: /, port: 80}, periodSeconds: 2}\n",
)
FLAP_PROBE = "test $(( $(date +%s) / 5 % 2 )) -eq 0"
SLOW_STOP = "trap 'sleep 60; exit 0' TERM; while true; do sleep 1; done"


def slow_stop_deployment(revision):
    """Three replicas, replaced one at a time (maxSurge 0, maxUnavailable 1), each old pod needs about 60 s to stop."""
    return f"""
apiVersion: apps/v1
kind: Deployment
metadata: {{name: web}}
spec:
  replicas: 3
  strategy: {{type: RollingUpdate, rollingUpdate: {{maxSurge: 0, maxUnavailable: 1}}}}
  selector: {{matchLabels: {{app: web}}}}
  template:
    metadata: {{labels: {{app: web}}}}
    spec:
      terminationGracePeriodSeconds: 120
      containers:
      - name: app
        image: busybox:1.36
        env: [{{name: REVISION, value: "{revision}"}}]
        command: ["sh", "-c", {json.dumps(SLOW_STOP)}]
"""


CRASH_FRACTION = "case $(hostname) in *[0-4]) exit 1;; esac; sleep 3600"

DYNAMIC = [
    {
        "id": "slow-rollout-passes",
        "title": "Rollout with maxSurge 0 and a 60 s stop per pod, no progress limit",
        "kind": "slow but healthy rollout",
        "group": "rollout",
        "manifest": slow_stop_deployment(1),
        "manifest_late": slow_stop_deployment(2),
        "settle": 45,
        "resource": "deploy/web",
        "timeout": 420,
        "expect_exit": 0,
        "expect_cause": None,
        "heavy": False,
    },
    {
        "id": "slow-rollout-progress-timeout",
        "title": "Same rollout with --progress-timeout 30",
        "kind": "slow but healthy rollout",
        "group": "rollout",
        "manifest": slow_stop_deployment(1),
        "manifest_late": slow_stop_deployment(2),
        "settle": 45,
        "resource": "deploy/web",
        "args": ["--progress-timeout", "30"],
        "timeout": 420,
        "expect_exit": 2,
        "expect_cause": "pod-terminating",
        "heavy": False,
    },
    {
        "id": "crash-after-settle",
        "title": "Container serves for 40 s, then exits (default settle)",
        "kind": "crash after the settle period",
        "group": "behaviour",
        "manifest": CRASH_MANIFEST,
        "resource": "deploy/web",
        "timeout": 90,
        "expect_exit": 0,
        "expect_cause": None,
        "heavy": False,
    },
    {
        "id": "crash-after-settle-high",
        "title": "Container serves for 40 s, then exits (--settle 60)",
        "kind": "crash after the settle period",
        "group": "behaviour",
        "manifest": CRASH_MANIFEST,
        "resource": "deploy/web",
        "args": ["--settle", "60"],
        "timeout": 120,
        "expect_exit": 2,
        "expect_cause": "crash-loop",
        "heavy": False,
    },
    {
        "id": "flapping-readiness",
        "title": "Readiness passes for 5 s, fails for 5 s, repeatedly",
        "kind": "flapping readiness",
        "group": "behaviour",
        "manifest": deployment(
            "web",
            replicas=1,
            extra_container='        readinessProbe: {exec: {command: ["sh", "-c", '
            + json.dumps(FLAP_PROBE)
            + "]}, periodSeconds: 1}\n",
        ),
        "resource": "deploy/web",
        "timeout": 90,
        "expect_exit": 2,
        "expect_cause": "probe-failing",
        "heavy": False,
    },
    {
        "id": "scale-healthy",
        "title": "300 healthy pods",
        "kind": "scale",
        "group": "scale",
        "manifest": deployment("web", image="registry.k8s.io/pause:3.9", replicas=300),
        "resource": "deploy/web",
        "timeout": 600,
        "expect_exit": 0,
        "expect_cause": None,
        "metrics": True,
        "cluster_note": "4 kind worker nodes",
        "heavy": False,
    },
    {
        "id": "scale-crash-fraction",
        "title": "300 pods, those with hostname ending 0 to 4 exit 1",
        "kind": "scale",
        "group": "scale",
        "manifest": deployment(
            "web",
            image="busybox:1.36",
            replicas=300,
            command='        command: ["sh", "-c", ' + json.dumps(CRASH_FRACTION) + "]\n",
        ),
        "resource": "deploy/web",
        "timeout": 600,
        "expect_exit": 2,
        "expect_cause": "crash-loop",
        "metrics": True,
        "cluster_note": "4 kind worker nodes",
        "heavy": False,
    },
]
