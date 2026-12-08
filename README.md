# kwait

`kwait` waits until a Kubernetes resource is ready. When it is not ready, it says why in plain words.

```
$ kwait deployment/web -n demo --timeout 4 --stall 2
[0s] deployment/web: 0/3 available, 3 updated
No change for 2s. Most likely cause: The container image cannot be pulled [1 pod]
  Evidence: container "app" image "web:nope": Back-off pulling image "web:nope"
Timed out after 4s: deployment/web (0/3 available, 3 updated)
Most likely cause: The container image cannot be pulled [1 pod]
  Evidence: container "app" image "web:nope": Back-off pulling image "web:nope"
```

This sample comes from a test fixture, not a live cluster (see "How it was tested").

It is a small Python program with no dependencies. It calls `kubectl`, so it uses your current context and needs no Kubernetes client library. It only runs `kubectl get`. It never changes the cluster.

## Install

```
pip install .
```

Python 3.10 or newer and `kubectl` on the PATH are required. The package is not on PyPI yet.

## Use

```
kwait deployment/web
kwait statefulset db -n data --timeout 600
kwait deploy/web --endpoints
kwait job/migrate --fail-fast --json
kwait mydatabases.example.io/orders -n prod
```

Any resource works if it has a `Ready` or `Available` condition in its status, including custom resources. Deployments, StatefulSets, DaemonSets, ReplicaSets, Jobs and Pods use their own rules.

The progress line is printed again only when the state changes. If nothing changes for `--stall` seconds (default 30), `kwait` prints the most likely cause once and keeps waiting. It prints the cause again if the wait ends in a failure or a timeout.

| Option | Meaning |
| --- | --- |
| `-n`, `--namespace` | Namespace, default `default`. |
| `--context` | kubectl context, default is the current one. |
| `--timeout` | Seconds to wait, default 300. |
| `--interval` | Seconds between checks, default 2. |
| `--stall` | Seconds without change before the first explanation, default 30. |
| `--endpoints` | Also require at least one ready endpoint for every Service that selects the pods. |
| `--fail-fast` | Stop at once when the cause will not clear by itself (image pull, configuration error, quota, webhook denial, out of memory). |
| `--json` | Print one JSON result on stdout. Progress goes to stderr. |

## Exit codes

| Code | Meaning |
| --- | --- |
| 0 | Ready. |
| 1 | Failed. The resource reported a failure, or `--fail-fast` found a cause that will not clear. |
| 2 | Timed out. |
| 3 | Could not run. The resource was not found, `kubectl` is missing, or the arguments are wrong. |

## What it can explain

When several causes apply, the most likely one prints first. Errors that stop pod creation rank above scheduling problems, and scheduling problems rank above probe failures. Within one kind of cause, the larger share of nodes or pods ranks first.

- A ResourceQuota, an admission webhook or Pod Security Admission blocks creating pods.
- The image cannot be pulled, or the container configuration is wrong (for example a missing Secret).
- The container crashes, with the last exit reason and exit code, or runs out of memory, with the memory limit.
- The pod cannot be scheduled because of insufficient CPU or memory, taints, a node selector or affinity, or an unbound PersistentVolumeClaim (with the claim and its storage class).
- The readiness probe fails, with the probe path and the last failure message.
- A readiness gate is not met.
- A custom resource has `Ready` set to `False`, with its reason and message.
- With `--endpoints`: the pods are Ready, but a Service that selects them has no ready endpoints.

## What it does not do

It does not fix anything. It does not read container logs. It does not use an LLM, so it works offline and gives the same answer for the same cluster state. A Service is matched to a workload by comparing its selector with the pod template labels, so a Service whose selector matches nothing is not reported.

## How it was tested

The unit tests run against Kubernetes API objects written by hand in `tests/builders.py`. They follow the real API shapes but they are not recordings from a live cluster. Run them with:

```
pip install -e ".[test]"
pytest
```

`docs/examples-fixtures.txt` shows the program output for three of those fixtures. A run against a real kind cluster is prepared in `e2e/` and is not part of version 0.1.0 results.

## Related tools

`kubectl wait` and `kubectl rollout status` block until a condition is met but do not explain a stall. [kube-health](https://github.com/iNecas/kube-health) reports the health of a resource and its sub-resources and can wait for reconciliation. The krew plugins `why-pending` and `why-fail` explain one Pod. `kwait` combines a wait with a ranked explanation, adds quota, webhook, readiness gate and Service endpoint checks, and installs with pip.

## Licence

MIT. See `LICENSE`.
