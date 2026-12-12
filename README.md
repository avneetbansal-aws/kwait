# kwait

[![test](https://github.com/avneetbansal-aws/kwait/actions/workflows/test.yml/badge.svg)](https://github.com/avneetbansal-aws/kwait/actions/workflows/test.yml) [![e2e](https://github.com/avneetbansal-aws/kwait/actions/workflows/e2e.yml/badge.svg)](https://github.com/avneetbansal-aws/kwait/actions/workflows/e2e.yml)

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

## Adoption and tested scenarios

**Maturity.** Version 0.1.3. The exit codes 0 to 3 are the stable interface. The wording of explanations and the JSON fields may still change before 1.0. The tool is read-only: the tests fail if it ever runs a `kubectl` verb other than `get`.

**Where it fits.** Use it where a script needs to know that a deployment finished, and where a person needs to know why it did not. It replaces `kubectl rollout status` or `kubectl wait` in a CI/CD step after `kubectl apply`, `helm upgrade` or a GitOps sync, and works for any resource with a `Ready` or `Available` condition. A step that fails now says which cause is most likely instead of printing a timeout.

```
kubectl apply -f deploy.yaml
kwait deployment/web -n shop --timeout 300 --fail-fast || exit 1
```

**How it was tested.** Every scenario below was run on real kind clusters in GitHub Actions, on eight Kubernetes versions (1.30 to 1.37). The expected exit code and the expected first cause were written before the run, in `e2e/scenarios.py`. The Actual columns are the recorded results. Each scenario name links to the full recorded output (progress lines, explanation and JSON) for the middle version of the matrix. Output for the other versions is in `docs/e2e/`.

<!-- scenarios:start -->
Scenarios that matched the expected result: 34 of 34 run on v1.30.13 (1 heavy skipped), 34 of 34 run on v1.31.14 (1 heavy skipped), 34 of 34 run on v1.32.11 (1 heavy skipped), 34 of 34 run on v1.33.12 (1 heavy skipped), 35 of 35 run on v1.34.11, 34 of 34 run on v1.35.8 (1 heavy skipped), 34 of 34 run on v1.36.4 (1 heavy skipped), 34 of 34 run on v1.37.0 (1 heavy skipped). kubectl client v1.35.0.

| Scenario | Expected (exit code, first cause) | Actual on v1.30.13 | Actual on v1.31.14 | Actual on v1.32.11 | Actual on v1.33.12 | Actual on v1.34.11 | Actual on v1.35.8 | Actual on v1.36.4 | Actual on v1.37.0 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| [Healthy Deployment, 2 replicas](docs/e2e/k8s-v1.34.11/healthy.txt) | 0, - | match | match | match | match | match | match | match | match |
| [Readiness probe passes after an 8 second delay](docs/e2e/k8s-v1.34.11/slow-start.txt) | 0, - | match | match | match | match | match | match | match | match |
| [Image tag does not exist](docs/e2e/k8s-v1.34.11/bad-image.txt) | 2, image-pull | match | match | match | match | match | match | match | match |
| [Image tag does not exist, with --fail-fast](docs/e2e/k8s-v1.34.11/bad-image-fail-fast.txt) | 1, image-pull | match | match | match | match | match | match | match | match |
| [Container exits with code 1](docs/e2e/k8s-v1.34.11/crash-loop.txt) | 2, crash-loop | match (3 of 3 runs) | match (3 of 3 runs) | match (3 of 3 runs) | match (3 of 3 runs) | match (3 of 3 runs) | match (3 of 3 runs) | match (3 of 3 runs) | match (3 of 3 runs) |
| [Container allocates 200 MiB with a 40 MiB limit](docs/e2e/k8s-v1.34.11/oom-killed.txt) | 2, oom-killed | match (3 of 3 runs) | match (3 of 3 runs) | match (3 of 3 runs) | match (3 of 3 runs) | match (3 of 3 runs) | match (3 of 3 runs) | match (3 of 3 runs) | match (3 of 3 runs) |
| [Environment variable reads a Secret that does not exist](docs/e2e/k8s-v1.34.11/missing-secret.txt) | 2, config-error | match | match | match | match | match | match | match | match |
| [Readiness probe path returns 404](docs/e2e/k8s-v1.34.11/failing-probe.txt) | 2, probe-failing | match | match | match | match | match | match | match | match |
| [Pod requests 1000 CPUs](docs/e2e/k8s-v1.34.11/cpu-too-big.txt) | 2, insufficient-resources | match | match | match | match | match | match | match | match |
| [Every node has a taint the pod does not tolerate](docs/e2e/k8s-v1.34.11/taint.txt) | 2, taints | match | match | match | match | match | match | match | match |
| [Node selector matches no node](docs/e2e/k8s-v1.34.11/node-selector.txt) | 2, affinity | match | match | match | match | match | match | match | match |
| [PersistentVolumeClaim names a storage class that does not exist](docs/e2e/k8s-v1.34.11/unbound-pvc.txt) | 2, pvc-unbound | match | match | match | match | match | match | match | match |
| [ResourceQuota allows 1 pod, Deployment wants 3](docs/e2e/k8s-v1.34.11/quota.txt) | 2, quota-exceeded | match | match | match | match | match | match | match | match |
| [Privileged pod in a namespace that enforces the restricted profile](docs/e2e/k8s-v1.34.11/pod-security.txt) | 2, pod-security | match | match | match | match | match | match | match | match |
| [ValidatingAdmissionPolicy denies every pod in the namespace](docs/e2e/k8s-v1.34.11/admission-policy.txt) | 2, policy-denied | match | match | match | match | match | match | match | match |
| [Healthy Deployment, then an update to an image that does not exist](docs/e2e/k8s-v1.34.11/bad-rollout.txt) | 2, image-pull | match | match | match | match | match | match | match | match |
| [Init container exits with code 1](docs/e2e/k8s-v1.34.11/init-crash.txt) | 2, crash-loop | match (3 of 3 runs) | match (3 of 3 runs) | match (3 of 3 runs) | match (3 of 3 runs) | match (3 of 3 runs) | match (3 of 3 runs) | match (3 of 3 runs) | match (3 of 3 runs) |
| [Two containers: one cannot pull its image, the other crashes](docs/e2e/k8s-v1.34.11/two-faults.txt) | 2, image-pull | match | match | match | match | match | match | match | match |
| [Read-only identity that cannot read events, bad image](docs/e2e/k8s-v1.34.11/rbac-no-events.txt) | 2, image-pull | match | match | match | match | match | match | match | match |
| [Read-only identity that cannot read pods, bad image](docs/e2e/k8s-v1.34.11/rbac-no-pods.txt) | 2, - | match | match | match | match | match | match | match | match |
| [Job that exits 0](docs/e2e/k8s-v1.34.11/job-success.txt) | 0, - | match | match | match | match | match | match | match | match |
| [Job that exits 1 with backoffLimit 0](docs/e2e/k8s-v1.34.11/job-failure.txt) | 1, job-failed | match | match | match | match | match | match | match | match |
| [StatefulSet, 2 replicas](docs/e2e/k8s-v1.34.11/statefulset.txt) | 0, - | match | match | match | match | match | match | match | match |
| [DaemonSet on every node](docs/e2e/k8s-v1.34.11/daemonset.txt) | 0, - | match | match | match | match | match | match | match | match |
| [cert-manager Certificate that names an Issuer that does not exist](docs/e2e/k8s-v1.34.11/custom-resource.txt) | 2, condition-false | match | match | match | match | match | match | match | match |
| [Healthy Deployment behind a Service, with --endpoints](docs/e2e/k8s-v1.34.11/endpoints-present.txt) | 0, - | match | match | match | match | match | match | match | match |
| [Simulated LLM server that completes at once](docs/e2e/k8s-v1.34.11/llm-sim-healthy.txt) | 0, - | match | match | match | match | match | match | match | match |
| [Pod is Ready at once, /v1/models works, completions fail for the first 45 seconds](docs/e2e/k8s-v1.34.11/llm-sim-warmup.txt) | 0, - | match | match | match | match | match | match | match | match |
| [Pod is Ready, models are listed, completions never work](docs/e2e/k8s-v1.34.11/llm-sim-stuck.txt) | 2, llm-loading | match | match | match | match | match | match | match | match |
| [Pod is Ready, the server lists no model](docs/e2e/k8s-v1.34.11/llm-sim-no-model.txt) | 2, llm-model-missing | match | match | match | match | match | match | match | match |
| [Server needs an API key and none is given, with --fail-fast](docs/e2e/k8s-v1.34.11/llm-sim-auth-missing.txt) | 1, llm-auth | match | match | match | match | match | match | match | match |
| [Server needs an API key and it is given through --api-key-env](docs/e2e/k8s-v1.34.11/llm-sim-auth-ok.txt) | 0, - | match | match | match | match | match | match | match | match |
| [Real Ollama server on CPU (smollm2:135m), model pulled while the Pod becomes Ready](docs/e2e/k8s-v1.34.11/llm-ollama-real.txt) | 0, - | skipped | skipped | skipped | skipped | match | skipped | skipped | skipped |
| [Resource does not exist](docs/e2e/k8s-v1.34.11/not-found.txt) | 3, - | match | match | match | match | match | match | match | match |
| [kubectl is not on the PATH](docs/e2e/k8s-v1.34.11/kubectl-missing.txt) | 3, - | match | match | match | match | match | match | match | match |
<!-- scenarios:end -->

### Pipeline, scale and timing tests

These runs use kind v1.34.11 in GitHub Actions through `.github/workflows/dynamic.yml`, kept apart from the eight-version matrix above. The expected exit code and first cause were written in `e2e/dynamic.py` and in the workflow before the run. The actual values come from the recorded run, and each scenario links to its recording. The pipeline scenarios run kwait after `kubectl apply`, `helm install` and `helm upgrade` (helm v3.18.4). The scale scenarios use a kind cluster with four worker nodes and 300 pods.

<!-- dynamic:start -->
| Scenario | Expected (exit code, first cause) | Actual | Wall seconds | kubectl calls | Peak memory |
| --- | --- | --- | --- | --- | --- |
| [Container serves for 40 s, then exits (default settle)](docs/e2e/dynamic-behaviour-v1.34.11/crash-after-settle.txt) | 0, - | match | 16.6 |  |  |
| [Container serves for 40 s, then exits (--settle 60)](docs/e2e/dynamic-behaviour-v1.34.11/crash-after-settle-high.txt) | 2, crash-loop | match | 120.2 |  |  |
| [Readiness passes for 5 s, fails for 5 s, repeatedly](docs/e2e/dynamic-behaviour-v1.34.11/flapping-readiness.txt) | 2, probe-failing | match | 90.2 |  |  |
| [Container serves for 40 s, then exits (default settle)](docs/e2e/dynamic-behaviour-v1.34.11-before-fix/crash-after-settle.txt) | 0, - | match | 14.8 |  |  |
| [Container serves for 40 s, then exits (--settle 60)](docs/e2e/dynamic-behaviour-v1.34.11-before-fix/crash-after-settle-high.txt) | 2, crash-loop | match | 120.3 |  |  |
| [Readiness passes for 5 s, fails for 5 s, repeatedly](docs/e2e/dynamic-behaviour-v1.34.11-before-fix/flapping-readiness.txt) | 2, probe-failing | **MISMATCH** 2, - | 90.2 |  |  |
| [kubectl apply gate, healthy deployment](docs/e2e/dynamic-pipeline-v1.34.11/kubectl-healthy.txt) | 0, - | match | 14.6 |  |  |
| [kubectl apply gate, missing image tag](docs/e2e/dynamic-pipeline-v1.34.11/kubectl-broken.txt) | 2, image-pull | match | 90.2 |  |  |
| [helm install gate, good image](docs/e2e/dynamic-pipeline-v1.34.11/helm-install.txt) | 0, - | match | 12.5 |  |  |
| [helm upgrade gate, missing image tag](docs/e2e/dynamic-pipeline-v1.34.11/helm-upgrade-broken.txt) | 2, image-pull | match | 90.1 |  |  |
| [helm upgrade gate, good image](docs/e2e/dynamic-pipeline-v1.34.11/helm-upgrade-good.txt) | 0, - | match | 10.6 |  |  |
| [300 healthy pods](docs/e2e/dynamic-scale-v1.34.11/scale-healthy.txt) | 0, - | match | 77.9 | 41 | 79.6 MB |
| [300 pods, those with hostname ending 0 to 4 exit 1](docs/e2e/dynamic-scale-v1.34.11/scale-crash-fraction.txt) | 2, crash-loop | match | 601.3 | 296 | 76.8 MB |
<!-- dynamic:end -->

The crash that happens after the settle period was reproduced. A container that becomes ready and crashes 40 seconds later was reported as ready after 14.8 seconds with the default `--settle`, so the late crash was not caught. With `--settle 60` kwait exited with code 2 and the cause crash-loop after 120.3 seconds, with the evidence "restarts 1".

The flapping readiness scenario did not match on the first recorded run. A probe that passes for 5 seconds and fails for 5 seconds never stayed ready for the 10 second stability check, so kwait did not report ready and exited with code 2 at the timeout, which is the correct exit code. The first cause was expected to be probe-failing, but kwait reported no cause, because the Deployment was available at the moment of the timeout and no rule matched. That recording is kept in [docs/e2e/dynamic-behaviour-v1.34.11-before-fix](docs/e2e/dynamic-behaviour-v1.34.11-before-fix/flapping-readiness.txt). Now, when a wait times out with no other cause and the resource went from ready to not ready at least twice, kwait reports probe-failing with the number of flips as evidence. A unit test covers this case. The second recorded run matched, but the timeout fell in a not-ready phase there, so the existing probe rule explained it and the new rule was not needed in that run.

At 300 healthy pods kwait reported ready after 77.7 seconds with 41 kubectl calls and a peak memory of 79.6 MB. With a fraction of the 300 pods crashing it reached the 600 second timeout with 296 kubectl calls and 76.8 MB, and the first cause was crash-loop, as expected.

**What the runs found.** The first run of 23 scenarios matched 22 on two versions and 23 on the third. The mismatch was a race in the test harness: a ValidatingAdmissionPolicy had not taken effect when the Deployment was created. Reading the recorded output also showed a defect that the expected values did not catch. The Pod Security case listed the same cause eleven times, once for every pod name. Both are fixed, and a unit test covers the repeated listing. After five scenarios were added (rollout to a bad image, failing init container, two faults in one pod, two limited-permission identities) and the matrix grew to six versions, one scenario failed on Kubernetes 1.33: the out-of-memory case was reported as a plain crash, because the pod's last state said "Error" with exit code 137 instead of "OOMKilled". The tool now reports exit code 137 with a memory limit as a likely out-of-memory kill. The final run of the 28 scenarios matched on all six versions. The first run of 0.1.2 also found a defect in the test harness: each repeat of a scenario reused the namespace while the previous one was still being deleted, so runs 2 and 3 lost their Deployment and ended with exit code 3. Each repeat now gets its own namespace, and the next run matched every scenario, every repeat, on all eight versions. The LLM scenarios were added in a later run. For the real Ollama scenario, the first expectation was a gap of at least 5 seconds between Pod Ready and the first completion. The run showed 1.8 seconds, so that expectation was wrong and was changed to "completes", and the rerun matched. Each version has one run, not repeated runs, so timing and rare races are not measured.

**Runs on a managed cluster and newer kind versions.** These runs were made outside GitHub Actions, on an existing non-production EKS Auto Mode cluster with two nodes (Kubernetes v1.36.5, kubectl client v1.34.1) and on kind v1.37.0, and later on a second EKS Auto Mode cluster for 0.1.2. The taint scenario was not run on EKS, because it taints every node. The custom resource scenario was skipped on EKS, because those clusters have no cert-manager and the runner skips a scenario whose CRD is missing. The real Ollama scenario was not run on EKS. The recorded output of the earlier EKS and kind runs is not in the repository. The 0.1.2 EKS runs are linked in the table.

| Run | Version of kwait | Matched | Mismatches |
| --- | --- | --- | --- |
| kind v1.37.0 | 0.1.0 | 26 of 28 | crash-loop and oom-killed reported ready (exit 0) |
| EKS v1.36.5 | 0.1.0 | 27 of 28 | node-selector: taints printed first, affinity second |
| EKS v1.36.5 | 0.1.1 | 26 of 28 | oom-killed reported ready (exit 0) after the right cause was printed at 15s; node-selector as above |
| [EKS v1.37.1](docs/e2e/eks-v1.37.1/) | 0.1.2 | 31 of 35 | node-selector, init-crash (1 of 3 runs), two-faults, llm-sim-healthy |
| [EKS v1.37.1, rerun of the four](docs/e2e/eks-v1.37.1-rerun/) | 0.1.2 | 2 of 4 | init-crash (1 of 3 runs), llm-sim-healthy |
| [EKS v1.37.1, node-selector alone, no nodes](docs/e2e/eks-v1.37-0.1.3-system-node-only/) | 0.1.3 (commit 65c679d) | 0 of 1 | node-selector: unschedulable |
| [EKS v1.37.1, no nodes at the start](docs/e2e/eks-v1.37-0.1.3/) | 0.1.3 (commit 65c679d) | 33 of 35 | node-selector (final JSON listed taints), unbound-pvc: unschedulable |
| [EKS v1.37.1, rerun of the two](docs/e2e/eks-v1.37-0.1.3-rerun/) | 0.1.3 | 2 of 2 | none |
| [EKS v1.37.1, final run](docs/e2e/eks-v1.37-0.1.3-final/) | 0.1.3 | 35 of 35 | none |

The runner counts the skipped scenarios (taint, custom resource, real Ollama) as matched in these totals.

Both defects are fixed in 0.1.2. First, a pod that crashes and restarts is Ready for a moment between crashes when it has no readiness probe, so the Deployment showed 1/1 available and kwait reported ready. The failure depends on timing, which is why crash-loop passed in one EKS run and failed in another. kwait now reports ready only after the resource stayed ready, with no new container restarts, for `--settle` seconds (default 10, or `minReadySeconds` if larger). The crash-loop, oom-killed and init-crash scenarios now run three times per version. Second, EKS Auto Mode has a system node pool whose node is tainted for critical add-ons. The scheduler message "0/2 nodes are available: 1 node(s) had untolerated taint(s), 1 node(s) didn't match Pod's node affinity/selector" made kwait print the taint first. A constraint the pod sets itself (node selector or affinity) now ranks above taints, unless every node is tainted.

The rerun of 0.1.2 was made on a new EKS Auto Mode cluster (Kubernetes v1.37.1, kubectl client v1.37.3) from a Windows host, and the cluster was deleted afterwards. The crash-loop and oom-killed fixes held, 3 of 3 runs each, and the four mismatched scenarios were run a second time. Three are open defects in kwait. In node-selector, the general-purpose nodes had been scaled away and only the system node was left, so the scheduler message was "0/2 nodes are available: 2 node(s) had untolerated taint(s)" and did not mention the selector at all. kwait printed taints. The second run, with a general-purpose node present, matched. To fix this, kwait has to compare the pod's selector and affinity with the node labels itself. In one of six init-crash runs, kwait printed the crash-loop cause at 21 seconds, but the JSON result at the timeout listed no cause. In llm-sim-healthy, `first_completion_at_seconds` is the time of a later completion, not the first: the progress line shows a completion at 3 seconds and at 29 seconds, while the result says 22.9 and 65.0, so the gap is overstated and the 15 second limit failed in both runs. Two mismatches came from the test harness. two-faults failed once because its namespace did not exist when the manifest was applied, and matched on the second run. One init-crash rerun found the namespace of the first run still present, with a Deployment that had passed its progress deadline. On this host every kubectl call also fetched an EKS token, so polls were slow and runs with `--timeout 90` took 105 to 188 seconds. kwait did not cap the total time when kubectl calls were slow.

The three defects and the timeout problem are fixed in 0.1.3 ([#1](https://github.com/avneetbansal-aws/kwait/issues/1) to [#4](https://github.com/avneetbansal-aws/kwait/issues/4)), and each has a unit test that fails on 0.1.2. When the scheduler message names only taints, kwait now checks the pod's node selector and required node affinity against the node labels, and reports `affinity` first when no node has them. A cause printed during the wait is kept in the final result when the last look finds none. `first_completion_at_seconds` is the first completion of the final ready period. Every kubectl call gets the time left as `--request-timeout`, no call starts after the deadline, and the stall message reports the time without change.

0.1.3 was run on a new EKS Auto Mode cluster (Kubernetes v1.37.1, platform eks.9), created with the AWS CLI in the default VPC and deleted afterwards. The cluster had no nodes when the run started, which showed two more forms of the scheduling problem. With no nodes at all, the scheduler message is "no nodes available to schedule pods" and names neither the node selector nor the volume, so kwait reported `unschedulable` for the node-selector and unbound-pvc scenarios. In the same run, node-selector also printed `affinity` first during the wait, but the final JSON listed taints, because the deadline stopped the node query in the last look (elapsed 49.5 seconds for `--timeout 45`, so the timeout fix held). These are fixed: kwait reads the Karpenter NodePools when there are no nodes, checks whether the storage class of a Pending claim exists, and keeps the explanation printed during the wait when the last look is cut short. Each has a unit test that fails on the previous commit. The two scenarios then matched, and a final run of every scenario matched with no mismatch. llm-sim-healthy, which failed on 0.1.2 with gaps of 19.2 and 65.0 seconds, reported Kubernetes ready at 3.5 seconds, the first completion at 9.2 seconds and a gap of 5.7 seconds, most of it the time to open the port-forward tunnel.

**Not covered yet.**
- GKE, AKS, and clusters with many nodes or thousands of pods. EKS is covered by the runs above.
- The Service endpoint check when pods are Ready and the Service has no ready endpoint. That state is hard to produce on a real cluster. The unit tests cover it with hand-written objects, and the real run only covers the case where endpoints are present.
- Windows nodes, and Kubernetes versions other than 1.30 to 1.37.
- Containers that crash only after running for longer than the settle period. Raise `--settle` for those.

To repeat the runs on a disposable cluster, install the package and run `python e2e/run.py --out docs/e2e/mine`. The workflow in `.github/workflows/e2e.yml` does the same for each Kubernetes version.

## Install

```
pip install .
```

Python 3.10 or newer and `kubectl` on the PATH are required. The package is not on PyPI yet. Release files carry signed build provenance and an SBOM, and [RELEASING.md](RELEASING.md#verifying-a-download) describes how to verify a download.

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
| `--timeout` | Seconds to wait, default 300. kubectl calls may use up to 10% more (at most 10 seconds) to explain the timeout, then they are stopped. |
| `--interval` | Seconds between checks, default 2. |
| `--stall` | Seconds without change before the first explanation, default 30. |
| `--settle` | Seconds the resource must stay ready with no container restarts before kwait reports ready. Default 10. The resource's `minReadySeconds` is used when it is larger. 0 turns the check off. |
| `--endpoints` | Also require at least one ready endpoint for every Service that selects the pods. |
| `--fail-fast` | Stop at once when the cause will not clear by itself (image pull, configuration error, quota, webhook denial, out of memory). |
| `--json` | Print one JSON result on stdout. Progress goes to stderr. |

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

With the `/health` probe, vLLM v0.35.0 answered `/health` only after "Application startup complete" (engine start-up took 47.8 s, including 19 s of compilation), so Pod Ready was an honest signal in this version. Most of the 7.6 s gap was the local tunnel: the first attempt failed with connection refused while `kubectl port-forward` was opening. Without a readiness probe, Kubernetes reported the Deployment available at once, and the 23 attempts before the first completion failed with connection refused or connection reset until the server was up. That is the gap this check is for. The 0 s value needs care, because the Deployment had just been changed with the Recreate strategy. kwait 0.1.2 also checks `readyReplicas`, and it already required `observedGeneration` to reach `generation` and the updated and available counts to equal the desired replicas. This was one run per set-up on one model and one GPU type. The numbers are the values reported from that run, and the recorded files will be added under `docs/e2e/` when they are copied over. Issue [#3](https://github.com/avneetbansal-aws/kwait/issues/3) made `first_completion_at_seconds` the time of the last successful completion. That only differs from the first when kwait makes more completions after the first success. In both runs above, the attempt count is the number of failed attempts plus one (1 and 23 failures), so the reported time is the first completion. The raw output has not been checked yet.

Known problem with vLLM on Kubernetes: a Service named `vllm` makes Kubernetes inject the variable `VLLM_PORT=tcp://IP:PORT` into pods in the namespace. vLLM reads it as its own port setting and stops at start-up. Set `enableServiceLinks: false` in the pod spec, or give the Service another name. When a vLLM container keeps crashing and a Service named `vllm` exists without that setting, kwait names this as the likely cause. Use the Recreate strategy for a Deployment that holds the only GPU, because with RollingUpdate the new pod stays Pending while the old pod holds the GPU.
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
- The cloud has no capacity for the instance types the pod needs. Karpenter and EKS Auto Mode report this in events of type `InsufficientCapacityError` on the pod or on the NodeClaim it was nominated for. kwait ranks it first and lists the instance types and zones.
- No node has an extended resource the pod requests, such as `nvidia.com/gpu`. This ranks above CPU and memory.
- The pod cannot be scheduled because of insufficient CPU or memory, taints, a node selector or affinity, or an unbound PersistentVolumeClaim (with the claim and its storage class). When the scheduler message names only taints, kwait lists nodes with the pod's selector as a label selector to see whether any node has the labels at all. This needs `get` on nodes. When the cluster has no nodes, kwait reads the Karpenter NodePools to see whether any of them can create a node with those labels and taints the pod tolerates. This needs `get` on `nodepools.karpenter.sh`. Without these permissions, kwait uses the scheduler message alone.
- The readiness probe fails, with the probe path and the last failure message.
- A readiness gate is not met.
- A custom resource has `Ready` set to `False`, with its reason and message.
- With `--endpoints`: the pods are Ready, but a Service that selects them has no ready endpoints.

## Permissions

kwait runs `kubectl get` with the current context. The minimal read-only permissions that work are `get` and `list` on `deployments`, `replicasets`, `pods` and `events` in the namespace that is waited on. Without `events`, an image pull cause is still found. Without `pods`, kwait falls back to "No known cause found".

Optional reads, each skipped when denied, add checks. `get` on `nodes` and on `nodepools.karpenter.sh` serves the scheduling checks. `get` on `persistentvolumeclaims` and on `storageclasses` serves the unbound volume check. With `--endpoints`, `get` on `services` and `endpointslices` is added. To wait for another kind, the identity needs `get` on that kind.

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

## Licence

MIT. See `LICENSE`.
