# kwait

[![test](https://github.com/avneetbansal-aws/kwait/actions/workflows/test.yml/badge.svg)](https://github.com/avneetbansal-aws/kwait/actions/workflows/test.yml) [![e2e](https://github.com/avneetbansal-aws/kwait/actions/workflows/e2e.yml/badge.svg)](https://github.com/avneetbansal-aws/kwait/actions/workflows/e2e.yml) [![DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.25202829.svg)](https://doi.org/10.5281/zenodo.25202829)

`kwait` waits until a Kubernetes resource is ready. When it is not ready, it says why in plain words.

```
$ kwait deployment/web -n demo --timeout 4 --stall 2
[0s] deployment/web: 0/3 available, 3 updated
No change for 2s. Most likely cause: The container image cannot be pulled [1 pod]
  Evidence: container "app" image "web:nope": pull failed, kubelet is backing off
Timed out after 4s: deployment/web (0/3 available, 3 updated)
Most likely cause: The container image cannot be pulled [1 pod]
  Evidence: container "app" image "web:nope": pull failed, kubelet is backing off
```

This sample comes from a test fixture, not a live cluster (see "How it was tested").

It is a small Python program with no dependencies. It calls `kubectl`, so it uses your current context and needs no Kubernetes client library. It only runs `kubectl get`. It never changes the cluster.

## Adopt it in your pipeline

```
pip install kwait
kubectl apply -f deploy.yaml
kwait deployment/web -n shop --timeout 300 --fail-fast
```

Exit code 0 means ready, 1 failed, 2 timed out, 3 could not run. A failure prints the most likely cause and the evidence. When `GITHUB_STEP_SUMMARY` is set (GitHub Actions), the outcome, cause and evidence are also appended to the job summary.

Also available as a GitHub Action (avneetbansal-aws/kwait@v0.2.4), a container image (ghcr.io/avneetbansal-aws/kwait) and a single file (kwait.pyz, attached to each release with a checksum and build provenance). Details and a 2-minute trial: [docs/ADOPTION.md](docs/ADOPTION.md).

**Maturity.** Version 0.2.4. The exit codes 0 to 3, and 130 for an interrupt, are the stable interface. The wording of explanations and the JSON fields may still change before 1.0. The tool is read-only: the tests fail if it ever runs a `kubectl` verb other than `get`.

Every scenario was run on real kind clusters on eight Kubernetes versions (1.30 to 1.37) and on EKS Auto Mode. The expected result was written before each run. The recorded results, including the mismatches that were found and fixed, are in [docs/TESTING.md](docs/TESTING.md).

**Not covered yet.**
- GKE, AKS, and clusters with many nodes or thousands of pods. EKS is covered by the runs above.
- The Service endpoint check when pods are Ready and the Service has no ready endpoint. That state is hard to produce on a real cluster. The unit tests cover it with hand-written objects, and the real run only covers the case where endpoints are present.
- Windows nodes, and Kubernetes versions other than 1.30 to 1.37.
- Containers that crash only after running for longer than the settle period. Raise `--settle` for those.


To repeat the runs on a disposable cluster, see the end of [docs/TESTING.md](docs/TESTING.md).

## Install

```
pip install kwait
```

kwait is on [PyPI](https://pypi.org/project/kwait/). Python 3.10 or newer and `kubectl` on the PATH are required. To install from a clone of this repository instead, run `pip install .`. The files on each [GitHub release](https://github.com/avneetbansal-aws/kwait/releases) carry signed build provenance and an SBOM, and [RELEASING.md](RELEASING.md#verifying-a-download) describes how to verify a download.

On Linux and macOS, kwait also installs as a kubectl plugin through krew from the index in this repository, with Python 3.10 or newer as `python3` on the PATH: `kubectl krew index add kwait https://github.com/avneetbansal-aws/kwait.git`, then `kubectl krew install kwait/wait-explain`, then `kubectl wait-explain --version`.

## Use

```
kwait deployment/web
kwait statefulset db -n data --timeout 600
kwait deploy/web --endpoints
kwait job/migrate --fail-fast --json
kwait mydatabases.example.io/orders -n prod
kwait --file k8s/app.yaml -n shop
helm template shop ./chart | kwait --file -
kwait --helm shop -n shop
```

Any resource works if it has a `Ready` or `Available` condition in its status, including custom resources. Deployments, StatefulSets, DaemonSets, ReplicaSets, Jobs and Pods use their own rules.

Rules worth knowing. A StatefulSet with `updateStrategy.rollingUpdate.partition` P is ready when `updatedReplicas` reaches `replicas` minus P, and a StatefulSet or DaemonSet with `OnDelete` is not checked for updated pods, because the controller replaces pods only after a user deletes them. A DaemonSet is ready when `numberAvailable` reaches `desiredNumberScheduled`, so `minReadySeconds` counts. A suspended Job (`spec.suspend: true`) stays in progress, its summary says it is suspended, and the explanation names the suspension. A paused Deployment (`spec.paused: true`) stays in progress and the explanation names the pause.

Single resource of a built-in kind with no general rule: a PersistentVolumeClaim is ready when its phase is `Bound` (failed when `Lost`), and a Namespace is ready when its phase is `Active`. Any other built-in kind, for example a ConfigMap, a Service or a CronJob, exits 3 at once with a message that names the kind and says kwait has no readiness rule for it, in line with the skipped list of `--file`. Custom resources keep the `Ready` or `Available` rule.

The progress line is printed again only when the state changes. If nothing changes for `--stall` seconds (default 30), `kwait` prints the most likely cause once and keeps waiting. It prints the cause again if the wait ends in a failure or a timeout.

| Option | Meaning |
| --- | --- |
| `-n`, `--namespace` | Namespace, default `default`. With `--file` and no `-n`, each object is read in the namespace its manifest names. |
| `--context` | kubectl context, default is the current one. |
| `--timeout` | Seconds to wait, default 300. kubectl calls may use up to 10% more (at most 10 seconds) to explain the timeout, then they are stopped. |
| `--progress-timeout` | Stop with exit 2 when the observed state has not changed for this many seconds, whatever `--timeout` still allows. Default 0 (off). See [Slow rollouts and stuck rollouts](#slow-rollouts-and-stuck-rollouts). |
| `--interval` | Seconds between checks, default 2. Must be more than 0. |
| `--stall` | Seconds without change before the first explanation, default 30. |
| `--settle` | Seconds the resource must stay ready with no container restarts before kwait reports ready. Default 10. The resource's `minReadySeconds` is used when it is larger. When `--timeout` is shorter than that period, the period is cut to `--timeout`, so a resource that is ready from the first poll ends as ready at the timeout and the progress line says so. 0 turns the check off. |
| `--endpoints` | Also require at least one ready endpoint for every Service that selects the pods. |
| `--fail-fast` | Stop at once when the cause will not clear by itself (image pull, configuration error, quota, webhook denial, out of memory). |
| `--preflight` | Do not wait. Check whether the pods can be placed, given the extended resources they request (for example `nvidia.com/gpu`), the nodes and the Karpenter NodePools. See [Preflight for extended resources](#preflight-for-extended-resources). |
| `-f`, `--file` | Wait for every resource in a manifest file. `--file -` reads the manifest from standard input. See below. |
| `--helm` | Wait for every resource of the Helm release in `--namespace`. Each object keeps the namespace its manifest names. See below. |
| `--json` | Print one JSON result on stdout. Progress goes to stderr. |

## Slow rollouts and stuck rollouts

A rollout can be slow and healthy, for example a StatefulSet whose pods need minutes to start or to stop, replaced one at a time. A rollout can also be stuck. Four settings decide how kwait treats them.

| Setting | What it does | Exit code |
| --- | --- | --- |
| `--timeout` | Total deadline for the whole wait. A slow rollout that needs longer than this fails the step. | 2 |
| `--progress-timeout` | Deadline for no change. The clock restarts every time the progress line changes (replica counts, conditions, a pod that becomes ready). Use it with a large `--timeout` to let a long rollout finish and still end a stuck one early. Off by default. | 2 |
| `--stall` | Prints the most likely cause once after that many seconds without change. It never ends the wait. | none |
| `--fail-fast` | Ends the wait at once for causes that do not clear by themselves (image pull, configuration error, quota, admission denial, out of memory, unobtainable extended resources). Slowness is not one of them. | 1 |

The Deployment controller has its own limit, `progressDeadlineSeconds` (600 seconds unless the Deployment sets it). When the controller sees no progress for that long it sets `Progressing=False` with reason `ProgressDeadlineExceeded`, and kwait reports the Deployment as failed with exit 1. The controller restarts that deadline whenever the rollout makes progress, so a slow rollout does not trip it.

`--progress-timeout` does not default to `progressDeadlineSeconds`. The controller already reports that deadline as a failure, and only Deployments have it. A default would also end waits with exit 2 for users who have not asked for it, and the controller measures progress by ReplicaSet scaling while kwait measures the state it prints. Set `--progress-timeout` yourself, larger than the longest step of the rollout. A value shorter than the time one pod needs to stop ends a healthy StatefulSet rollout while it waits for an old pod to terminate.

A StatefulSet rolling update creates the new pod only after the old one is gone, so the replica counts can stay the same for as long as the old pod takes to stop, up to its grace period. The stall message then reads `Waiting for pod web-2 to terminate (grace period 120 s, terminating for 45 s)` instead of `No known cause found`. A Deployment does not wait this way. It starts the replacement as soon as the old pod begins to terminate, so `maxSurge: 0` with a long `terminationGracePeriodSeconds` does not slow the rollout by itself. In the kind scenario `slow-stop-deployment` (kind v1.34.11, three replicas, maxSurge 0, a container that needs about 60 s to stop) the rollout was ready in 14.7 s.
## Preflight for extended resources

`kwait deploy/web --preflight` answers one question without waiting: can the pod be placed? It reads the extended resources the pod requests (any resource name that is not cpu, memory, ephemeral-storage or hugepages, for example `nvidia.com/gpu`), the nodes' allocatable values, taints and cordon state, the pods already running on each node, the Karpenter NodePools, and the events of the pending pods. It uses the pods that are waiting for a node, or the pod template when no pod exists yet, and it only runs `kubectl get`.

| Exit code | Meaning |
| --- | --- |
| 0 | A node has the resource free and the pod can use it (selector and taints), or a NodePool can create a node with it. Also 0 when the pod requests no extended resource, or when every pod is already on a node. |
| 1 | No node has the resource free and no NodePool can create one. The cause names the nodes checked and, for each NodePool, the instance categories it allows and why it was refused. |
| 3 | kwait cannot decide: the nodes cannot be read, the NodePools cannot be read for a reason other than Karpenter being absent, or the resource is one kwait has no rule for. |

The rule for "a NodePool can create one". A NodePool is refused when the pod does not tolerate its taints, when the pod's node selector or required affinity cannot be met by the nodes it creates, or when its `limits` for the resource are used up (limits are read from `spec.limits` and `status.resources`). It is also refused when its requirements exclude every instance type that has the resource. For `nvidia.com/gpu` on AWS that means one of these: `instance-category` is `In` a list without `g`, `gr` or `p` (for example `c, m, r`, the categories of the EKS Auto Mode general-purpose NodePool), or `NotIn` a list with all three; `instance-family` or an instance type requirement lists only types that are not in the g, gr or p families; `instance-gpu-count` is `DoesNotExist` or `In` values below the request, or another `instance-gpu-*` requirement is `DoesNotExist`. The label keys are read with both prefixes, `eks.amazonaws.com/` (EKS Auto Mode) and `karpenter.k8s.aws/` (Karpenter on AWS). The evidence then reads, for example, `NodePool general-purpose allows instance categories c, m, r, which have no GPU instance types`. A requirement that is `Exists`, or a `NotIn` list that leaves a GPU category open, does not decide, and the NodePool counts as able. A NodePool that passes these checks is counted as able to create a node. That includes a NodePool that never mentions GPUs: Karpenter chooses among the instance types that fit the pod, and on AWS those include GPU types. This is a reading of the requirements, not a promise. kwait does not read the EC2NodeClass, instance availability, quotas or the cloud account, so a NodePool counted as able can still fail to get a GPU node. The category table in `src/kwait/preflight.py` (`ACCELERATORS`) lists the categories that have each accelerator: `g`, `gr` and `p` for `nvidia.com/gpu`, `inf` and `trn` for `aws.amazon.com/neuron` and `aws.amazon.com/neuroncore`, `dl` for `habana.ai/gaudi`. Its sources are the [EC2 accelerated computing instance list](https://docs.aws.amazon.com/ec2/latest/instancetypes/ac.html) and the [Karpenter well-known labels](https://karpenter.sh/docs/concepts/scheduling/). The table applies to AWS Karpenter providers only (Karpenter on AWS and EKS Auto Mode). Another provider, or another cloud that reuses these label names, needs its own table, and until then the NodePool counts as able. For any other resource name, a NodePool that is not refused by taints, selector or limits gives exit 3.

When Karpenter has put a `no instance type` message on the pending pod and the message names the resource or says no instance type has enough resources, kwait treats it as evidence that no node can be created and exits 1, even when the requirements look permissive.

Without Karpenter (the NodePool resource does not exist), the answer comes from the nodes alone and the cause says so. Other autoscalers, such as Cluster Autoscaler node groups scaled to zero, are not checked. A node that has the resource but has all of it in use gives exit 1 with the cause `insufficient-resources`, because the pod may place once the holder ends. Free capacity is the node's allocatable value minus the requests of the pods on it, counted from every namespace. When pods cannot be listed, nothing counts as used. Several pending pods are not summed: each pod is checked on its own.

`--fail-fast` uses the same check. When a pod is unschedulable and requests an extended resource, whatever the scheduler message says (on a cluster with no nodes it is `no nodes available to schedule pods`, not `Insufficient`), and the check finds no node with the resource and no NodePool that can create one, kwait stops with exit 1 and the cause `resource-unobtainable`. A resource that is only in use does not stop the wait. In the wait loop this happens after the scheduler has marked the pod unschedulable, so it is later than `--preflight`.

What was tested. The unit tests use hand-written objects, including 2 nodes without GPUs and a NodePool that allows only the categories c, m and r. The kind end-to-end scenarios `gpu-preflight` and `gpu-fail-fast` run a pod that requests one `nvidia.com/gpu` on a cluster with no GPU node and no Karpenter, so only the node check is exercised there. The unit tests also use NodePool, pod and event objects copied from an EKS Auto Mode run with no nodes (the scheduler message of the pod condition is the one in the event) (labels `eks.amazonaws.com/...`). The NodePool rule has not been run against a real Karpenter cluster since that change.

## Waiting for several resources
`--file FILE` reads the manifest with `kubectl get -f FILE -o json` and waits for every Deployment, StatefulSet, DaemonSet, Job and custom resource in it, each with the rules for a single resource. A custom resource is waited for only when its status already has a `Ready` or `Available` condition; one without, such as a ServiceMonitor, is skipped, so an object created a moment ago whose controller has not yet written conditions is skipped too. Objects that kwait has no rule for, such as Services, ConfigMaps and CronJobs, are listed on the first lines of output and left out of the wait. `--helm RELEASE` does the same for the objects of a Helm release: kwait runs `helm get manifest RELEASE --namespace NAMESPACE` (with `--kube-context` when `--context` is given), reads the objects of that manifest the same way. The namespace of each object comes from its own `metadata.namespace`, in the progress lines, the causes and the JSON report. `--namespace` (default `default`) finds the release and is the namespace of the objects that name none; an object that names another namespace is read there, and a cluster-scoped object has no namespace. `--file` and `--helm` cannot be combined with a resource, with each other or with the `--llm` options.

Every resource is waited on at the same time and gets the full `--timeout`. Progress has one line per resource, starting with its name, and the same state is printed once. When the wait ends, kwait prints one overall line, one line per resource, and the causes of each resource that failed or timed out. The worst outcome sets the exit code, in this order from worst to best: could not check (3), failed (1), timed out (2), ready (0). A failure ranks above a timeout because a failure is a verdict and a timeout is not. `--fail-fast` and `--endpoints` apply to each resource on its own: a resource that fails fast ends only its own wait.

An object that the manifest names but the cluster does not have is not waited for. It counts as could not check (exit 3), like a missing resource in the single form. A file with no objects, and a file whose objects are all of kinds kwait skips, also exit 3. A Helm release that does not exist exits 3 too.

With `--json` the result for `--file` and `--helm` always has this shape, also when the file holds one resource. Each entry in `resources` has the fields of the single-resource result. The single-resource form (`kwait deploy/web --json`) is unchanged.
```
{
  "outcome": "timeout",
  "exit_code": 2,
  "context": "kind-kwait",
  "summary": "1 of 2 resources ready; not ready: deployment/api",
  "elapsed_seconds": 60.2,
  "resources": [ { "outcome": "ready", "kind": "Deployment", "name": "web", "causes": [] },
                 { "outcome": "timeout", "kind": "Deployment", "name": "api", "causes": [ ... ] } ],
  "skipped": ["Service/web"]
}
```
Why `helm get manifest` and not labels: the manifest lists exactly the objects the release installed. The labels `app.kubernetes.io/instance` and `app.kubernetes.io/managed-by` are a convention that many charts do not follow, and a label query also finds objects that another tool created with the same labels. The price is that the `helm` binary must be on the PATH, the identity needs `get` on Secrets in the release namespace (Helm 3 stores releases there), and hook resources are not part of the manifest. kwait only runs `helm get manifest`. It never installs or upgrades.

What was tested: a manifest with a healthy Deployment and one with a missing image tag, and a manifest that names a Deployment that does not exist, on kind v1.30 to v1.37. `helm install`, then `helm upgrade` to a missing image tag and back, with `--helm`, on kind v1.34 with Helm v3.18.4 (the chart also has a Service, which is skipped). A release with a Deployment in the release namespace and one in another namespace was waited for with `--helm` on kind v1.34 (exit 0, each Deployment reported in its own namespace). The results are in [docs/TESTING.md](docs/TESTING.md). Jobs, StatefulSets, DaemonSets and custom resources in a file go through the same code and are covered by unit tests with hand-written objects only.

## Waiting for a real completion (LLM servers)

A Pod of an LLM server can be Ready long before the server can answer. The usual probes check that the process runs or that `/v1/models` answers. Neither proves that a completion works. Public reports describe the gap: the vLLM `/health` route answers 200 once the API server is up, before the model is ready ([vllm-project/vllm#6073](https://github.com/vllm-project/vllm/issues/6073)), and keeps answering 200 after a GPU fault that makes inference impossible ([vllm-project/vllm#36960](https://github.com/vllm-project/vllm/issues/36960)). The llm-d documentation says the same and recommends `/v1/models` for probes ([llm-d readiness probes](https://llm-d.ai/docs/0.8/operations/readiness-probes)).

`kwait` can wait one step further. When the resource is ready, it sends a tiny request to the OpenAI-compatible API and succeeds only when a non-empty completion comes back.

```
kwait deployment/llm -n serving --llm-service svc/llm:8000
kwait deployment/llm -n serving --llm-url https://llm.example.com --api-key-env LLM_API_KEY
```

The check has three rungs, and each needs the one below it: the server answers HTTP, `GET /v1/models` lists a model, and `POST /v1/chat/completions` returns text. When a rung fails, the output names it and gives the likely cause with the evidence: the server is up but still loading (HTTP 503), the model is not listed or not pulled (with the list of models that are there), the API key is wrong, the first completion is very slow (for example while kernels compile or caches warm up), the answer is empty, or the server returns an error with its own message. The result also records when Kubernetes reported ready and when the first completion succeeded, so the gap is measured.

`--llm-service svc/NAME:PORT` opens a local tunnel with `kubectl port-forward`, so it works without an ingress. `--llm-url` uses an address you already have. The API key is read from the environment variable named by `--api-key-env` and is never printed. Other options are `--llm-model`, `--llm-api completions` and `--llm-timeout`.

What was tested on kind: a simulated server (Python standard library) whose Pod is Ready at once while completions fail for 45 seconds, and variants that never complete, list no model, or need an API key. In those runs the gap between Kubernetes ready and the first completion was about 44 seconds, and the failures were explained correctly. A real Ollama server serving a small model on CPU also passed. Its first completion came 1.8 seconds after the Pod became Ready, so that run did not show a gap.

What was tested on a GPU: vLLM v0.35.0 (image `vllm/vllm-openai:v0.35.0`) serving Qwen/Qwen2.5-0.5B-Instruct with a maximum model length of 2048, on one g4dn.xlarge node (NVIDIA T4) in an EKS Auto Mode cluster, Kubernetes v1.36.5. vLLM fell back from bfloat16 to float16 on the T4 and served correctly. kwait ran with `--llm-service` and `--json`. Two set-ups were compared.

| Set-up | Kubernetes ready at | First completion at | Gap | Attempts |
| --- | --- | --- | --- | --- |
| Readiness probe on `/health` | 204.8 s | 212.4 s | 7.6 s | 2 |
| No readiness probe | 0 s | 99.5 s | 99.5 s | 24 |

With the `/health` probe, vLLM v0.35.0 answered `/health` only after "Application startup complete" (engine start-up took 47.8 s, including 19 s of compilation), so Pod Ready was an honest signal in this version. Most of the 7.6 s gap was the local tunnel: the first attempt failed with connection refused while `kubectl port-forward` was opening. Without a readiness probe, Kubernetes reported the Deployment available at once, and the 23 attempts before the first completion failed with connection refused or connection reset until the server was up. That is the gap this check is for. The 0 s value needs care, because the Deployment had just been changed with the Recreate strategy. kwait 0.1.2 also checks `readyReplicas`, and it already required `observedGeneration` to reach `generation` and the updated and available counts to equal the desired replicas. This was one run per set-up on one model and one GPU type. The numbers are the values reported from that run. Its recorded files are not in this repository. Issue [#3](https://github.com/avneetbansal-aws/kwait/issues/3) made `first_completion_at_seconds` the time of the last successful completion. That only differs from the first when kwait makes more completions after the first success. In both runs above, the attempt count is the number of failed attempts plus one (1 and 23 failures), so the reported time is the first completion. The raw output has not been checked yet.

Known problem with vLLM on Kubernetes: a Service named `vllm` makes Kubernetes inject the variable `VLLM_PORT=tcp://IP:PORT` into pods in the namespace. vLLM reads it as its own port setting and stops at start-up. Set `enableServiceLinks: false` in the pod spec, or give the Service another name. When a vLLM container keeps crashing and a Service named `vllm` exists without that setting, kwait names this as the likely cause. Use the Recreate strategy for a Deployment that holds the only GPU, because with RollingUpdate the new pod stays Pending while the old pod holds the GPU.
## Exit codes

| Code | Meaning |
| --- | --- |
| 0 | Ready. |
| 1 | Failed. The resource reported a failure, or `--fail-fast` found a cause that will not clear. With `--preflight`, the pods cannot be placed. |
| 2 | Timed out. Either --timeout passed, or --progress-timeout seconds went by with no change. |
| 3 | Could not run. The resource was not found, `kubectl` is missing, or the arguments are wrong (a usage error of the command line, such as an unknown option, also exits 3, not argparse's 2). A numeric option (`--timeout`, `--progress-timeout`, `--interval`, `--stall`, `--settle`, `--llm-timeout`) that is nan, infinite or negative, or an `--interval` or `--llm-timeout` of 0, gives exit 3 and names the option. With `--file` and `--helm` also: the file has nothing to wait for, or a named object does not exist. After the resource has been seen once, a failed `kubectl get` does not end the wait: kwait polls again, and exit 3 follows only after 3 failed polls in a row. A resource that is not found on the first poll still gives exit 3 at once. |
| 130 | Interrupted with Ctrl-C (SIGINT). kwait prints `kwait: interrupted` and nothing else. |
| 141 | The reader of standard output closed the pipe, for example `kwait ... \| head -1`. kwait stops the wait without a traceback. |
| 143 | Terminated by SIGTERM. kwait stops a `kubectl port-forward` that it started for `--llm-service` before it exits. |

## What it can explain

Native sidecars (`initContainers` with `restartPolicy: Always`) count in the pod's ready-container summary. A running sidecar that is not ready names its readiness probe; a sidecar whose startup probe has not passed is explained even while the pod is Pending. Both cases are covered by unit tests and kind scenarios on Kubernetes v1.37.0.

When several causes apply, the most likely one prints first. Errors that stop pod creation rank above scheduling problems, and scheduling problems rank above probe failures. Within one kind of cause, the larger share of nodes or pods ranks first. When pods of one rollout have different problems, for example one pod that cannot be scheduled and another that runs but fails its readiness probe, the scheduling cause prints first and the probe failure is listed after it. This case is covered by a unit test and a kind scenario.

- A ResourceQuota, an admission webhook or Pod Security Admission blocks creating pods.
- The image cannot be pulled, or the container configuration is wrong (for example a missing Secret).
- The container crashes, with the last exit reason and exit code, or runs out of memory, with the memory limit.
- The cloud has no capacity for the instance types the pod needs. Karpenter and EKS Auto Mode report this in events of type `InsufficientCapacityError` on the pod or on the NodeClaim it was nominated for. kwait ranks it first and lists the instance types and zones.
- No node has an extended resource the pod requests, such as `nvidia.com/gpu`. This ranks above CPU and memory.
- The pod cannot be scheduled because of insufficient CPU or memory, taints, a node selector or affinity, or an unbound PersistentVolumeClaim (with the claim and its storage class). When the scheduler message names only taints, kwait lists nodes with the pod's selector as a label selector to see whether any node has the labels at all. This needs `get` on nodes. When the cluster has no nodes, kwait reads the Karpenter NodePools to see whether any of them can create a node with those labels and taints the pod tolerates. This needs `get` on `nodepools.karpenter.sh`. Without these permissions, kwait uses the scheduler message alone.
- The readiness probe fails, with the probe path and the last failure message.
- A readiness gate is not met.
- A custom resource has `Ready` set to `False`, with its reason and message.
- A pod of the resource is terminating, for example the old pod of a StatefulSet rollout. The cause `pod-terminating` names the pod, its grace period and how long it has been terminating.
- A suspended Job (cause `job-suspended`), a paused Deployment (cause `deployment-paused`) and a suspended Flux resource (`spec.suspend` true) are named as the reason that nothing progresses.
- With `--endpoints`: the pods are Ready, but a Service that selects them has no ready endpoints.

Some custom resources are judged by their own status fields, not by a `Ready` condition alone.

- Argo Rollouts: `status.phase` decides. `Healthy` is ready, `Degraded` is failed, and `Paused` and `Progressing` keep waiting, with the phase message in the summary. A Rollout whose `status.observedGeneration` is older than `metadata.generation` has not seen the new spec and is not ready.
- Crossplane: `Ready` and `Synced`. `Ready=True` with `Synced=False` is not ready, and the `Synced` message, which carries the `ReconcileError` text, is shown as a cause.
- Flux: `Ready`, `Stalled` and `Reconciling`. A resource with `spec.suspend` set to true is named as the reason that a new spec is never observed.
- cert-manager and any other resource: a `Ready`, `Available`, `Failed` or `Stalled` condition whose `observedGeneration` is older than `metadata.generation` is treated as not yet current.
- A custom resource named Job, Deployment, StatefulSet, DaemonSet, ReplicaSet or Pod in another API group is not judged by the Kubernetes rule of that kind.

## Permissions

kwait runs `kubectl get` with the current context. The minimal read-only permissions that work are `get` and `list` on `deployments`, `replicasets`, `pods` and `events` in the namespace that is waited on. Without `events`, an image pull cause is still found. Without `pods`, kwait falls back to "No known cause found".

Optional reads, each skipped when denied, add checks. `--preflight` and the extended resource check also read `pods` in all namespaces. `get` on `nodes` and on `nodepools.karpenter.sh` serves the scheduling checks. `get` on `persistentvolumeclaims` and on `storageclasses` serves the unbound volume check. With `--endpoints`, `get` on `services` and `endpointslices` is added. To wait for another kind, the identity needs `get` on that kind. `--file` needs `get` on every kind in the file, and `--helm` needs `get` on Secrets in the release namespace.

`--llm-service` starts `kubectl port-forward svc/NAME`, which needs `create` on `pods/portforward`. Because kubectl resolves a Service target to a pod, it also needs `get` on `services` and `get` and `list` on `pods`. That list comes from how kubectl works and has not been tested with a limited identity. `--llm-url` sends the API key to the address given and refuses plain `http` with a key unless the host is loopback. See `SECURITY.md`.
## What it does not do

It does not fix anything. It does not read container logs. It does not use an LLM, so it works offline and gives the same answer for the same cluster state. A Service is matched to a workload by comparing its selector with the pod template labels, so a Service whose selector matches nothing is not reported.

## Unit tests

The unit tests use Kubernetes objects written by hand in `tests/builders.py`. They follow the real API shapes but are not recordings. They run in a second, with no cluster.

```
pip install -e ".[test]"
pytest
```

`docs/examples-fixtures.txt` shows the program output for three of those fixtures.

## Compared with other tools

kwait answers one question for one resource: is it ready yet, and if not, what is the most likely reason. Other tools answer neighbouring questions. The table is based on each project's own documentation as of December 2026. None of these tools were benchmarked against kwait, and this section makes no claim about accuracy against them.

| Tool | What it is for | Waits until ready | Explains a stall | Needs an LLM | Scope |
| --- | --- | --- | --- | --- | --- |
| `kubectl describe` | Show one object with its conditions and recent events | No | You read the events yourself | No | One object |
| `kubectl wait`, `kubectl rollout status` | Block a script until a condition or a rollout finishes | Yes | No | No | One resource |
| [kube-health](https://github.com/iNecas/kube-health) (krew `health`) | Health of a resource and its sub-resources, progressing or stalled | Yes | Shows the unhealthy parts of the tree | No | One resource and what it owns |
| [kubectl-why-pending](https://github.com/SaiRohithGuntupally/kubectl-why-pending) (krew `why-pending`) | Re-run the scheduler's filters for a Pending pod | No | Scheduling only | No | One pod |
| [kubectl-why-fail](https://github.com/iyedM/kubectl-why-fail) (krew `why-fail`) | Plain-language cause for a failing pod, about ten common failure modes | No | Yes | No | One pod |
| [k8sgpt](https://github.com/k8sgpt-ai/k8sgpt) | Scan a cluster with rule-based analyzers, optionally explain the findings with an LLM (`--explain`), also as an operator and an MCP server | No | Yes, per analyzer | Only for `--explain` | Whole cluster or filtered kinds |
| [why-blocked](https://github.com/opensource-alison/why-blocked) (krew `why-blocked`) | Check manifests against security rules, and read a rejected `kubectl apply` message to name the admission system that blocked it (`diagnose`) | No | Yes, for a rejected apply and for rule violations, not for a rollout that stalls after admission | No | Manifests and the text of an apply error |
| [HolmesGPT](https://github.com/HolmesGPT/holmesgpt) | AI agent that investigates incidents across Kubernetes, logs, metrics and other sources | No | Yes, through an LLM | Yes | Incident across many systems |
| [Popeye](https://github.com/derailed/popeye) | Lint live resources for misconfiguration | No | Reports problems, not one rollout | No | Whole cluster |
| kwait | Wait for one resource, and explain once with a ranked cause when it stalls or times out | Yes | Yes, ranked, with evidence | No | One resource, its pods, and optionally its Services and an LLM endpoint |

The closest tools are kube-health, which also waits and reports a tree of health, and k8sgpt, whose analyzers cover many more kinds than kwait. kwait differs in three ways. It is built to gate a pipeline step: one call, a timeout, exit codes 0 to 3 and one JSON result. It ranks several possible causes into one most likely cause with the evidence that supports it, for example a ResourceQuota above an image pull, or a node selector that no node or Karpenter NodePool can satisfy above the taints in the scheduler message. And it can wait past Pod Ready until an OpenAI-compatible server returns a real completion, which none of the tools above do. It gives the same answer for the same cluster state because it uses no model, and it works offline apart from the cluster connection that kubectl already has. In short, kwait is the CI gate that waits and explains. The other tools are for looking around, scanning or investigating.

kwait does less in other places. It does not read container logs, which why-fail and HolmesGPT use. It covers fewer kinds of problem than the k8sgpt analyzers, and it explains one resource at a time, not the whole cluster. why-pending models the scheduler's filters in more depth than kwait's reading of the scheduler message. It needs Python, while kube-health, why-pending, why-fail, k8sgpt and Popeye ship as single binaries.

## Maintainer

kwait is written and maintained by Avneet Bansal ([@avneetbansal-aws](https://github.com/avneetbansal-aws)), a Senior Delivery Consultant at AWS Professional Services who builds cloud-native platforms and Generative AI systems and contributes upstream to KEDA, Argo and external-dns. More about his work is on [his website](https://avneetbansal-aws.github.io/). Contributions are welcome. See [CONTRIBUTING.md](CONTRIBUTING.md).

## Citing

kwait is archived on Zenodo. The concept DOI [10.5281/zenodo.25202829](https://doi.org/10.5281/zenodo.25202829) always points to the latest version, and each release has its own DOI (0.2.0: [10.5281/zenodo.25202830](https://doi.org/10.5281/zenodo.25202830), 0.2.1: [10.5281/zenodo.25211675](https://doi.org/10.5281/zenodo.25211675)). [CITATION.cff](CITATION.cff) holds the citation metadata, and GitHub shows it under "Cite this repository".

## Licence

MIT. See `LICENSE`.
