# Tests and recorded results

This page holds the recorded test results for kwait. The README links here. Scenario names link to the full recorded output.

**How it was tested.** Every scenario below was run on real kind clusters in GitHub Actions, on eight Kubernetes versions (1.30 to 1.37). The expected exit code and the expected first cause were written before the run, in `e2e/scenarios.py`. The Actual columns are the recorded results. Each scenario name links to the full recorded output (progress lines, explanation and JSON) for the middle version of the matrix. Output for the other versions is in `docs/e2e/`.

<!-- scenarios:start -->
Scenarios that matched the expected result: 34 of 34 run on v1.30.13 (1 heavy skipped), 34 of 34 run on v1.31.14 (1 heavy skipped), 34 of 34 run on v1.32.11 (1 heavy skipped), 34 of 34 run on v1.33.12 (1 heavy skipped), 35 of 35 run on v1.34.11, 34 of 34 run on v1.35.8 (1 heavy skipped), 34 of 34 run on v1.36.4 (1 heavy skipped), 34 of 34 run on v1.37.0 (1 heavy skipped). kubectl client v1.35.0.

| Scenario | Expected (exit code, first cause) | Actual on v1.30.13 | Actual on v1.31.14 | Actual on v1.32.11 | Actual on v1.33.12 | Actual on v1.34.11 | Actual on v1.35.8 | Actual on v1.36.4 | Actual on v1.37.0 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| [Healthy Deployment, 2 replicas](e2e/k8s-v1.34.11/healthy.txt) | 0, - | match | match | match | match | match | match | match | match |
| [Readiness probe passes after an 8 second delay](e2e/k8s-v1.34.11/slow-start.txt) | 0, - | match | match | match | match | match | match | match | match |
| [Image tag does not exist](e2e/k8s-v1.34.11/bad-image.txt) | 2, image-pull | match | match | match | match | match | match | match | match |
| [Image tag does not exist, with --fail-fast](e2e/k8s-v1.34.11/bad-image-fail-fast.txt) | 1, image-pull | match | match | match | match | match | match | match | match |
| [Container exits with code 1](e2e/k8s-v1.34.11/crash-loop.txt) | 2, crash-loop | match (3 of 3 runs) | match (3 of 3 runs) | match (3 of 3 runs) | match (3 of 3 runs) | match (3 of 3 runs) | match (3 of 3 runs) | match (3 of 3 runs) | match (3 of 3 runs) |
| [Container allocates 200 MiB with a 40 MiB limit](e2e/k8s-v1.34.11/oom-killed.txt) | 2, oom-killed | match (3 of 3 runs) | match (3 of 3 runs) | match (3 of 3 runs) | match (3 of 3 runs) | match (3 of 3 runs) | match (3 of 3 runs) | match (3 of 3 runs) | match (3 of 3 runs) |
| [Environment variable reads a Secret that does not exist](e2e/k8s-v1.34.11/missing-secret.txt) | 2, config-error | match | match | match | match | match | match | match | match |
| [Readiness probe path returns 404](e2e/k8s-v1.34.11/failing-probe.txt) | 2, probe-failing | match | match | match | match | match | match | match | match |
| [Pod requests 1000 CPUs](e2e/k8s-v1.34.11/cpu-too-big.txt) | 2, insufficient-resources | match | match | match | match | match | match | match | match |
| [Every node has a taint the pod does not tolerate](e2e/k8s-v1.34.11/taint.txt) | 2, taints | match | match | match | match | match | match | match | match |
| [Node selector matches no node](e2e/k8s-v1.34.11/node-selector.txt) | 2, affinity | match | match | match | match | match | match | match | match |
| [PersistentVolumeClaim names a storage class that does not exist](e2e/k8s-v1.34.11/unbound-pvc.txt) | 2, pvc-unbound | match | match | match | match | match | match | match | match |
| [ResourceQuota allows 1 pod, Deployment wants 3](e2e/k8s-v1.34.11/quota.txt) | 2, quota-exceeded | match | match | match | match | match | match | match | match |
| [Privileged pod in a namespace that enforces the restricted profile](e2e/k8s-v1.34.11/pod-security.txt) | 2, pod-security | match | match | match | match | match | match | match | match |
| [ValidatingAdmissionPolicy denies every pod in the namespace](e2e/k8s-v1.34.11/admission-policy.txt) | 2, policy-denied | match | match | match | match | match | match | match | match |
| [Healthy Deployment, then an update to an image that does not exist](e2e/k8s-v1.34.11/bad-rollout.txt) | 2, image-pull | match | match | match | match | match | match | match | match |
| [Init container exits with code 1](e2e/k8s-v1.34.11/init-crash.txt) | 2, crash-loop | match (3 of 3 runs) | match (3 of 3 runs) | match (3 of 3 runs) | match (3 of 3 runs) | match (3 of 3 runs) | match (3 of 3 runs) | match (3 of 3 runs) | match (3 of 3 runs) |
| [Two containers: one cannot pull its image, the other crashes](e2e/k8s-v1.34.11/two-faults.txt) | 2, image-pull | match | match | match | match | match | match | match | match |
| [Read-only identity that cannot read events, bad image](e2e/k8s-v1.34.11/rbac-no-events.txt) | 2, image-pull | match | match | match | match | match | match | match | match |
| [Read-only identity that cannot read pods, bad image](e2e/k8s-v1.34.11/rbac-no-pods.txt) | 2, - | match | match | match | match | match | match | match | match |
| [Job that exits 0](e2e/k8s-v1.34.11/job-success.txt) | 0, - | match | match | match | match | match | match | match | match |
| [Job that exits 1 with backoffLimit 0](e2e/k8s-v1.34.11/job-failure.txt) | 1, job-failed | match | match | match | match | match | match | match | match |
| [StatefulSet, 2 replicas](e2e/k8s-v1.34.11/statefulset.txt) | 0, - | match | match | match | match | match | match | match | match |
| [DaemonSet on every node](e2e/k8s-v1.34.11/daemonset.txt) | 0, - | match | match | match | match | match | match | match | match |
| [cert-manager Certificate that names an Issuer that does not exist](e2e/k8s-v1.34.11/custom-resource.txt) | 2, condition-false | match | match | match | match | match | match | match | match |
| [Healthy Deployment behind a Service, with --endpoints](e2e/k8s-v1.34.11/endpoints-present.txt) | 0, - | match | match | match | match | match | match | match | match |
| [Simulated LLM server that completes at once](e2e/k8s-v1.34.11/llm-sim-healthy.txt) | 0, - | match | match | match | match | match | match | match | match |
| [Pod is Ready at once, /v1/models works, completions fail for the first 45 seconds](e2e/k8s-v1.34.11/llm-sim-warmup.txt) | 0, - | match | match | match | match | match | match | match | match |
| [Pod is Ready, models are listed, completions never work](e2e/k8s-v1.34.11/llm-sim-stuck.txt) | 2, llm-loading | match | match | match | match | match | match | match | match |
| [Pod is Ready, the server lists no model](e2e/k8s-v1.34.11/llm-sim-no-model.txt) | 2, llm-model-missing | match | match | match | match | match | match | match | match |
| [Server needs an API key and none is given, with --fail-fast](e2e/k8s-v1.34.11/llm-sim-auth-missing.txt) | 1, llm-auth | match | match | match | match | match | match | match | match |
| [Server needs an API key and it is given through --api-key-env](e2e/k8s-v1.34.11/llm-sim-auth-ok.txt) | 0, - | match | match | match | match | match | match | match | match |
| [Real Ollama server on CPU (smollm2:135m), model pulled while the Pod becomes Ready](e2e/k8s-v1.34.11/llm-ollama-real.txt) | 0, - | skipped | skipped | skipped | skipped | match | skipped | skipped | skipped |
| [Resource does not exist](e2e/k8s-v1.34.11/not-found.txt) | 3, - | match | match | match | match | match | match | match | match |
| [kubectl is not on the PATH](e2e/k8s-v1.34.11/kubectl-missing.txt) | 3, - | match | match | match | match | match | match | match | match |
<!-- scenarios:end -->

### Pipeline, scale and timing tests

These runs use kind v1.34.11 in GitHub Actions through `.github/workflows/dynamic.yml`, kept apart from the eight-version matrix above. The expected exit code and first cause were written in `e2e/dynamic.py` and in the workflow before the run. The actual values come from the recorded run, and each scenario links to its recording. The pipeline scenarios run kwait after `kubectl apply`, `helm install` and `helm upgrade` (helm v3.18.4). The scale scenarios use a kind cluster with four worker nodes and 300 pods.

<!-- dynamic:start -->
| Scenario | Expected (exit code, first cause) | Actual | Wall seconds | kubectl calls | Peak memory |
| --- | --- | --- | --- | --- | --- |
| [Container serves for 40 s, then exits (default settle)](e2e/dynamic-behaviour-v1.34.11/crash-after-settle.txt) | 0, - | match | 16.6 |  |  |
| [Container serves for 40 s, then exits (--settle 60)](e2e/dynamic-behaviour-v1.34.11/crash-after-settle-high.txt) | 2, crash-loop | match | 120.2 |  |  |
| [Readiness passes for 5 s, fails for 5 s, repeatedly](e2e/dynamic-behaviour-v1.34.11/flapping-readiness.txt) | 2, probe-failing | match | 90.2 |  |  |
| [Container serves for 40 s, then exits (default settle)](e2e/dynamic-behaviour-v1.34.11-before-fix/crash-after-settle.txt) | 0, - | match | 14.8 |  |  |
| [Container serves for 40 s, then exits (--settle 60)](e2e/dynamic-behaviour-v1.34.11-before-fix/crash-after-settle-high.txt) | 2, crash-loop | match | 120.3 |  |  |
| [Readiness passes for 5 s, fails for 5 s, repeatedly](e2e/dynamic-behaviour-v1.34.11-before-fix/flapping-readiness.txt) | 2, probe-failing | **MISMATCH** 2, - | 90.2 |  |  |
| [kubectl apply gate, healthy deployment](e2e/dynamic-pipeline-v1.34.11/kubectl-healthy.txt) | 0, - | match | 14.6 |  |  |
| [kubectl apply gate, missing image tag](e2e/dynamic-pipeline-v1.34.11/kubectl-broken.txt) | 2, image-pull | match | 90.2 |  |  |
| [helm install gate, good image](e2e/dynamic-pipeline-v1.34.11/helm-install.txt) | 0, - | match | 12.5 |  |  |
| [helm upgrade gate, missing image tag](e2e/dynamic-pipeline-v1.34.11/helm-upgrade-broken.txt) | 2, image-pull | match | 90.1 |  |  |
| [helm upgrade gate, good image](e2e/dynamic-pipeline-v1.34.11/helm-upgrade-good.txt) | 0, - | match | 10.6 |  |  |
| [300 healthy pods](e2e/dynamic-scale-v1.34.11/scale-healthy.txt) | 0, - | match | 77.9 | 41 | 79.6 MB |
| [300 pods, those with hostname ending 0 to 4 exit 1](e2e/dynamic-scale-v1.34.11/scale-crash-fraction.txt) | 2, crash-loop | match | 601.3 | 296 | 76.8 MB |
<!-- dynamic:end -->

The crash that happens after the settle period was reproduced. A container that becomes ready and crashes 40 seconds later was reported as ready after 14.8 seconds with the default `--settle`, so the late crash was not caught. With `--settle 60` kwait exited with code 2 and the cause crash-loop after 120.3 seconds, with the evidence "restarts 1".

The flapping readiness scenario did not match on the first recorded run. A probe that passes for 5 seconds and fails for 5 seconds never stayed ready for the 10 second stability check, so kwait did not report ready and exited with code 2 at the timeout, which is the correct exit code. The first cause was expected to be probe-failing, but kwait reported no cause, because the Deployment was available at the moment of the timeout and no rule matched. That recording is kept in [docs/e2e/dynamic-behaviour-v1.34.11-before-fix](e2e/dynamic-behaviour-v1.34.11-before-fix/flapping-readiness.txt). Now, when a wait times out with no other cause and the resource went from ready to not ready at least twice, kwait reports probe-failing with the number of flips as evidence. A unit test covers this case. The second recorded run matched, but the timeout fell in a not-ready phase there, so the existing probe rule explained it and the new rule was not needed in that run.

At 300 healthy pods kwait reported ready after 77.7 seconds with 41 kubectl calls and a peak memory of 79.6 MB. With a fraction of the 300 pods crashing it reached the 600 second timeout with 296 kubectl calls and 76.8 MB, and the first cause was crash-loop, as expected.

**What the runs found.** The first run of 23 scenarios matched 22 on two versions and 23 on the third. The mismatch was a race in the test harness: a ValidatingAdmissionPolicy had not taken effect when the Deployment was created. Reading the recorded output also showed a defect that the expected values did not catch. The Pod Security case listed the same cause eleven times, once for every pod name. Both are fixed, and a unit test covers the repeated listing. After five scenarios were added (rollout to a bad image, failing init container, two faults in one pod, two limited-permission identities) and the matrix grew to six versions, one scenario failed on Kubernetes 1.33: the out-of-memory case was reported as a plain crash, because the pod's last state said "Error" with exit code 137 instead of "OOMKilled". The tool now reports exit code 137 with a memory limit as a likely out-of-memory kill. The final run of the 28 scenarios matched on all six versions. The first run of 0.1.2 also found a defect in the test harness: each repeat of a scenario reused the namespace while the previous one was still being deleted, so runs 2 and 3 lost their Deployment and ended with exit code 3. Each repeat now gets its own namespace, and the next run matched every scenario, every repeat, on all eight versions. The LLM scenarios were added in a later run. For the real Ollama scenario, the first expectation was a gap of at least 5 seconds between Pod Ready and the first completion. The run showed 1.8 seconds, so that expectation was wrong and was changed to "completes", and the rerun matched. Each version has one run, not repeated runs, so timing and rare races are not measured.

**Runs on a managed cluster and newer kind versions.** These runs were made outside GitHub Actions, on an existing non-production EKS Auto Mode cluster with two nodes (Kubernetes v1.36.5, kubectl client v1.34.1) and on kind v1.37.0, and later on a second EKS Auto Mode cluster for 0.1.2. The taint scenario was not run on EKS, because it taints every node. The custom resource scenario was skipped on EKS, because those clusters have no cert-manager and the runner skips a scenario whose CRD is missing. The real Ollama scenario was not run on EKS. The recorded output of the earlier EKS and kind runs is not in the repository. The 0.1.2 EKS runs are linked in the table.

| Run | Version of kwait | Matched | Mismatches |
| --- | --- | --- | --- |
| kind v1.37.0 | 0.1.0 | 26 of 28 | crash-loop and oom-killed reported ready (exit 0) |
| EKS v1.36.5 | 0.1.0 | 27 of 28 | node-selector: taints printed first, affinity second |
| EKS v1.36.5 | 0.1.1 | 26 of 28 | oom-killed reported ready (exit 0) after the right cause was printed at 15s; node-selector as above |
| [EKS v1.37.1](e2e/eks-v1.37.1/) | 0.1.2 | 31 of 35 | node-selector, init-crash (1 of 3 runs), two-faults, llm-sim-healthy |
| [EKS v1.37.1, rerun of the four](e2e/eks-v1.37.1-rerun/) | 0.1.2 | 2 of 4 | init-crash (1 of 3 runs), llm-sim-healthy |
| [EKS v1.37.1, node-selector alone, no nodes](e2e/eks-v1.37-0.1.3-system-node-only/) | 0.1.3 (commit 65c679d) | 0 of 1 | node-selector: unschedulable |
| [EKS v1.37.1, no nodes at the start](e2e/eks-v1.37-0.1.3/) | 0.1.3 (commit 65c679d) | 33 of 35 | node-selector (final JSON listed taints), unbound-pvc: unschedulable |
| [EKS v1.37.1, rerun of the two](e2e/eks-v1.37-0.1.3-rerun/) | 0.1.3 | 2 of 2 | none |
| [EKS v1.37.1, final run](e2e/eks-v1.37-0.1.3-final/) | 0.1.3 | 35 of 35 | none |
| [EKS v1.37.1, main at 76e8bea](e2e/eks-v1.37.1-0.2.0/) | 0.2.0 (unreleased, src equal to origin/main) | 32 of 34 | gpu-fail-fast, llm-sim-healthy (taint, custom-resource and llm-ollama-real skipped) |

The runner counts the skipped scenarios (taint, custom resource, real Ollama) as matched in these totals.

Both defects are fixed in 0.1.2. First, a pod that crashes and restarts is Ready for a moment between crashes when it has no readiness probe, so the Deployment showed 1/1 available and kwait reported ready. The failure depends on timing, which is why crash-loop passed in one EKS run and failed in another. kwait now reports ready only after the resource stayed ready, with no new container restarts, for `--settle` seconds (default 10, or `minReadySeconds` if larger). The crash-loop, oom-killed and init-crash scenarios now run three times per version. Second, EKS Auto Mode has a system node pool whose node is tainted for critical add-ons. The scheduler message "0/2 nodes are available: 1 node(s) had untolerated taint(s), 1 node(s) didn't match Pod's node affinity/selector" made kwait print the taint first. A constraint the pod sets itself (node selector or affinity) now ranks above taints, unless every node is tainted.

The rerun of 0.1.2 was made on a new EKS Auto Mode cluster (Kubernetes v1.37.1, kubectl client v1.37.3) from a Windows host, and the cluster was deleted afterwards. The crash-loop and oom-killed fixes held, 3 of 3 runs each, and the four mismatched scenarios were run a second time. Three are open defects in kwait. In node-selector, the general-purpose nodes had been scaled away and only the system node was left, so the scheduler message was "0/2 nodes are available: 2 node(s) had untolerated taint(s)" and did not mention the selector at all. kwait printed taints. The second run, with a general-purpose node present, matched. To fix this, kwait has to compare the pod's selector and affinity with the node labels itself. In one of six init-crash runs, kwait printed the crash-loop cause at 21 seconds, but the JSON result at the timeout listed no cause. In llm-sim-healthy, `first_completion_at_seconds` is the time of a later completion, not the first: the progress line shows a completion at 3 seconds and at 29 seconds, while the result says 22.9 and 65.0, so the gap is overstated and the 15 second limit failed in both runs. Two mismatches came from the test harness. two-faults failed once because its namespace did not exist when the manifest was applied, and matched on the second run. One init-crash rerun found the namespace of the first run still present, with a Deployment that had passed its progress deadline. On this host every kubectl call also fetched an EKS token, so polls were slow and runs with `--timeout 90` took 105 to 188 seconds. kwait did not cap the total time when kubectl calls were slow.

The three defects and the timeout problem are fixed in 0.1.3 ([#1](https://github.com/avneetbansal-aws/kwait/issues/1) to [#4](https://github.com/avneetbansal-aws/kwait/issues/4)), and each has a unit test that fails on 0.1.2. When the scheduler message names only taints, kwait now checks the pod's node selector and required node affinity against the node labels, and reports `affinity` first when no node has them. A cause printed during the wait is kept in the final result when the last look finds none. `first_completion_at_seconds` is the first completion of the final ready period. Every kubectl call gets the time left as `--request-timeout`, no call starts after the deadline, and the stall message reports the time without change.

0.1.3 was run on a new EKS Auto Mode cluster (Kubernetes v1.37.1, platform eks.9), created with the AWS CLI in the default VPC and deleted afterwards. The cluster had no nodes when the run started, which showed two more forms of the scheduling problem. With no nodes at all, the scheduler message is "no nodes available to schedule pods" and names neither the node selector nor the volume, so kwait reported `unschedulable` for the node-selector and unbound-pvc scenarios. In the same run, node-selector also printed `affinity` first during the wait, but the final JSON listed taints, because the deadline stopped the node query in the last look (elapsed 49.5 seconds for `--timeout 45`, so the timeout fix held). These are fixed: kwait reads the Karpenter NodePools when there are no nodes, checks whether the storage class of a Pending claim exists, and keeps the explanation printed during the wait when the last look is cut short. Each has a unit test that fails on the previous commit. The two scenarios then matched, and a final run of every scenario matched with no mismatch. llm-sim-healthy, which failed on 0.1.2 with gaps of 19.2 and 65.0 seconds, reported Kubernetes ready at 3.5 seconds, the first completion at 9.2 seconds and a gap of 5.7 seconds, most of it the time to open the port-forward tunnel.

The 0.2.0 run used the existing EKS Auto Mode cluster described above (Kubernetes v1.37.1, kubectl client v1.37.3) from a Windows host, with no disruptive and no heavy scenarios. The manifest-file scenario does not exist yet, because origin/main had no `--file` option at the time. gpu-preflight matched. gpu-fail-fast did not: the cluster had no node, so the scheduler reported "no nodes available to schedule pods", kwait printed `unschedulable` and the run ended at the timeout (98.3 seconds), not with `resource-unobtainable`. llm-sim-healthy reported ready with a gap of 19.3 seconds against the limit of 15. The progress line shows the first completion at 17 seconds, and every kubectl call on this host fetches an EKS token, so the polls were slow. The other 32 scenarios matched. The raw files are in the linked folder.

To repeat the runs on a disposable cluster, install the package and run `python e2e/run.py --out docs/e2e/mine`. The workflow in `.github/workflows/e2e.yml` does the same for each Kubernetes version.
