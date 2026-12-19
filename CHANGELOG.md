# Changelog

All notable changes are listed here. The format follows Keep a Changelog and the project uses Semantic Versioning. Before 1.0, explanation wording and JSON fields may change in a minor version. Exit codes 0 to 3 are the stable interface.

## 0.2.4 - 2026-12-18
### Fixed
- Readiness gate diagnostics now wait for native sidecars to be ready, just as they do for application containers (#52, #53).
## 0.2.3 - 2026-12-18
### Fixed
- Native sidecars now count in pod readiness summaries and name a failing readiness or startup probe, including a pod held Pending by sidecar startup. Ordinary init containers remain outside the readiness count. Unit tests and two kind scenarios on Kubernetes v1.37.0 cover the behavior.
- The container image installs the available Debian security updates at build time, which clears the fixable HIGH findings in libc6, libc-bin, openssl, libssl3t64, openssl-provider-legacy, libzstd1, login.defs and passwd. The kubectl binary findings remain until a kubectl release built with a newer Go toolchain (#50).

## 0.2.2 - 2026-12-14
### Changed
- The container image bundles kubectl v1.35.12 (was v1.35.0), built with a newer Go toolchain. The sha256 check in the Dockerfile uses the published value.
- `packaging/krew.py manifest` stops when the archive hash differs from `SHA256SUMS` or when the file has no entry for the archive, and the release attests `SHA256SUMS` with the other files.
- Dependabot also proposes updates for the Dockerfile base image digest.
### Fixed
- `--helm` no longer passes the release namespace as -n to kubectl for objects whose manifest names another namespace. Each object is reported in its own namespace, the release namespace applies only to objects that name none, and a cluster-scoped object has no namespace, with `--file` and `--helm` alike (#45).
- Argo Rollouts: a Rollout is judged by status.phase. Paused and Progressing wait, Degraded fails, Healthy is ready. A string status.observedGeneration older than metadata.generation counts as not yet observed (#23).
- Crossplane: Ready=True with Synced=False is not ready, and the Synced message is shown as a cause (#21).
- A Ready or Available condition whose observedGeneration is older than metadata.generation is not treated as current, for example on a cert-manager Certificate (#22).
- A Stalled or Failed condition from an older generation is not reported as a failure of the new spec (#34).
- A suspended Flux resource (spec.suspend true) is named as the cause of a wait that never sees the new spec (#35).
- A custom resource named Job, Deployment, StatefulSet, DaemonSet, ReplicaSet or Pod in another API group is no longer judged by the Kubernetes rule of that kind (#36).


- Bidirectional marks and overrides and zero-width characters in cluster text are removed with the control characters, in printed output, the JSON result and the GitHub step summary (#12).
- kubectl and helm output is decoded as UTF-8 with replacement, and printing no longer raises on a console that cannot encode a character, so non-ASCII cluster text no longer ends a wait with a traceback on Windows or in a non-UTF-8 locale (#16, #28).
- The LLM probe reports a server that does not answer with HTTP, and a null or malformed model list, as a failed rung instead of raising. A `--llm-url` without `http://` or `https://` exits 3 at startup (#19).
- `--file` without `-n` reads each object in the namespace its manifest names, so a manifest or kustomize output that names a namespace no longer exits 3 with a namespace mismatch (#24).
- `--file -` reads the manifest from standard input. Only `-` for `--file` is accepted with a leading dash (#30).
- After the resource has been seen once, a failed `kubectl get` is retried. Exit 3 follows after 3 failed polls in a row, or the wait ends with exit 2 at the deadline (#13).
- `--timeout`, `--progress-timeout`, `--interval`, `--stall`, `--settle` and `--llm-timeout` refuse nan, infinite and negative values, and `--interval` and `--llm-timeout` refuse 0, with exit 3 and the option name (#15).
- Ctrl-C prints `kwait: interrupted` and exits 130 instead of a traceback (#26).
- A closed output pipe (`| head -1`) ends kwait with exit 141 and no traceback (#27).
- SIGTERM exits 143 and stops the `kubectl port-forward` started for `--llm-service` (#25).

- A StatefulSet with a non-zero `partition` is ready only when `updatedReplicas` reaches `replicas` minus the partition (#20).
- A DaemonSet uses `numberAvailable`, so `minReadySeconds` counts, and a DaemonSet with `updateStrategy` `OnDelete` no longer waits for updated pods (#18, #31).
- A suspended Job says so in its summary and in the explanation (cause `job-suspended`), and a paused Deployment is named in the explanation (cause `deployment-paused`) (#18, #32).
- A resource that is ready from the first poll ends as ready when `--timeout` is shorter than the settle period or `minReadySeconds`; the settle period is cut to `--timeout` (#14).
- A single-resource wait for a built-in kind with no readiness rule exits 3 at once with a message instead of running to the timeout. A PersistentVolumeClaim (Bound) and a Namespace (Active) have rules (#17).
### Security
- A name taken from a cluster object, for example a volume claim name in a pod spec, is not passed to `kubectl get` when it starts with a dash, so cluster text cannot add a kubectl option.
- A line of cluster text that starts with a GitHub Actions workflow command (`::error::`, `::add-mask::`, `##[group]`) gets a space inside the marker, so it is not run in a CI log.
- The soft hyphen, filler characters, variation selectors and tag characters (U+E0000 to U+E007F) are removed from cluster text with the other invisible characters.
- The variable named by `--api-key-env` is removed from the environment of `kubectl`, `helm` and `kubectl port-forward`.
- A usage error of the command line (an unknown option, a missing resource) exits 3, as the exit code table says, not 2, which is the code for a timeout.
- SECURITY.md describes the untrusted-input rules, the reads of `--preflight`, `--helm` and `--file`, and the kubeconfig and `package` trust.
## 0.2.1 - 2026-12-14
### Added
- A unit test and a kind scenario (schedule-and-probe) for a rollout where one pod cannot be scheduled because of required pod anti-affinity and another pod runs but fails its readiness probe. The scheduling cause ranks first and the probe failure is listed after it. The ranking needed no change.
- `--progress-timeout SECONDS` ends the wait with exit 2 when the observed state has not changed for that long, separate from `--timeout`. It is off by default.
- While a pod of the resource is terminating, the explanation names it with its grace period and how long it has been terminating (cause code `pod-terminating`), instead of `No known cause found`. The cause is also the only one given for a terminating pod, so its failing readiness probe is no longer reported.
- README section on `--timeout`, `--progress-timeout`, `--stall`, `--fail-fast` and `progressDeadlineSeconds`, with the exit code of each.
- Dynamic scenarios `slow-stop-deployment` (maxSurge 0, maxUnavailable 1, a container that takes about 60 s to stop), `slow-rollout-passes` and `slow-rollout-progress-timeout` (a StatefulSet with the same container).
## 0.2.0 - 2026-12-14
### Changed
- The image pull Evidence line names the container, the image and a short reason (not found, unauthorized, manifest unknown, pull rate limit, invalid image name, registry unreachable). The full kubelet text is kept in a new `detail` field of the cause in the JSON result.
### Added
- The release builds `kwait.pyz` (a single file that runs with Python 3.10 or later) and publishes the container image `ghcr.io/avneetbansal-aws/kwait:<version>` to GHCR. Both are attested, and `kwait.pyz` is listed in `SHA256SUMS`.
- The release publishes to PyPI with trusted publishing (environment `pypi`) right after the attestation, with no TestPyPI step. An install-check job then installs `kwait==<version>` from PyPI on Python 3.10 and 3.13 and runs `kwait --version` and `kwait --help`.
- The GitHub Action installs kwait into a virtual environment from its own ref, no longer writes to `GITHUB_PATH`, and prints the cause when its step fails. The container image is rebuilt from source.
- `CODEOWNERS`, a pull request template and bug and feature issue templates.
- The release builds `wait-explain-<version>-unix.tar.gz` for krew from the attested `kwait.pyz` (launcher, zipapp and LICENSE), adds it to `SHA256SUMS` and the provenance subjects, and installs it with krew on Linux and macOS before the release is created. Linux and macOS only, because krew accepts only `.exe` entry points on Windows.
- When `GITHUB_STEP_SUMMARY` is set, kwait appends the outcome, the cause and the evidence to that file as short Markdown. The text is cleaned of control characters and the API key is never written.
- The API key is also redacted in URL-encoded form. A key shorter than 8 characters is redacted only as a whole token.
- A test shows that `--llm-service` with `--api-key-env` is not refused.
- `.gitleaks.toml` allows the made-up test key in `tests/test_llm_key.py`. `gitleaks git --log-opts=--all` reports no findings.
- `--preflight` checks whether the pods of a workload can be placed, from the extended resources they request (for example `nvidia.com/gpu`), the nodes, the Karpenter NodePools and the scheduler and Karpenter events. It runs only `kubectl get`, does not wait, and exits 0 or 1 with the cause. The rule for a NodePool that can create a node, and its limits, are in the README. On an EKS Auto Mode cluster with no nodes, three runs of `--fail-fast --timeout 60` took 15.1, 14.6 and 14.8 seconds (exit 1), against 65.2 to 67.1 seconds and exit 2 before the preflight fix, and three runs of `--preflight` took 9.0, 8.3 and 8.1 seconds (`docs/TESTING.md`).
- `--preflight` and `--fail-fast` read the EKS Auto Mode label `eks.amazonaws.com/instance-category` and `instance-family` as well as the `karpenter.k8s.aws/` ones. A NodePool that allows only categories without the accelerator (for example `c, m, r` for `nvidia.com/gpu`) is refused on that evidence, which now names the categories. The table is in `src/kwait/preflight.py` and applies to AWS Karpenter providers only.
- `--fail-fast` runs the placement check for any unschedulable pod that requests an extended resource, so it also stops on a cluster with no nodes, where the scheduler says `no nodes available`.
- `--preflight` reads the pods of every namespace only when a node has the resource, which saves one `kubectl get` in the common case.
- `--fail-fast` stops with exit 1 and the cause `resource-unobtainable` when a pod requests an extended resource that no node has and no NodePool can create. Before, kwait named the cause and waited for the full timeout.
- `--file FILE` waits for every Deployment, StatefulSet, DaemonSet, Job and custom resource in a manifest, read with `kubectl get -f`. Kinds without a readiness rule, and custom resources whose status has no `Ready` or `Available` condition, are listed and skipped.
- `--helm RELEASE` waits for the objects of a Helm release, read with `helm get manifest`. Both options wait for all resources at once, print one progress line per resource, and exit with the worst outcome (3, then 1, then 2, then 0). With `--json` the result has a `resources` list and an overall `outcome`; the single-resource JSON is unchanged.

## 0.1.4 - 2026-12-13

### Security
- Control characters (except tab and newline) are removed from cluster text and LLM server text before it is printed and before it is written to the JSON result. This covers admission policy and webhook messages, pod waiting and terminated messages, event messages, condition messages, scheduler messages and LLM error bodies. Before, an escape sequence in an admission policy message or a pod waiting message was printed unchanged in the Evidence line.
- A plain `http` LLM URL is refused when an API key is set, unless the host is loopback (`127.0.0.0/8`, `::1`, `localhost`). Exit code 3. `--llm-service` is not affected.
- The API key is replaced in server error text, so a server that repeats the Authorization header in an error body does not put the key into the output or the JSON result.
- The API key is also replaced when a server returns it JSON-escaped (a key with a quote or backslash), and in connection error text.
- A redirect to another scheme, host or port is not followed, so the API key does not follow it. Response bodies are read up to 1 MiB.
- A resource, namespace, context or `--llm-service` value that starts with a dash is refused by kwait itself with exit code 3. Before, only the argument parser stopped most of these, and `--namespace=-A` got through.

### Added
- Adoption guide `docs/ADOPTION.md`, example pipelines for GitHub Actions, GitLab CI and an Argo CD post-sync hook, a minimal read-only RBAC manifest, a reusable GitHub Action (`action.yml`) and a `Dockerfile` that bundles kubectl.
- Test results moved from the README to `docs/TESTING.md`.
- The kubectl context is the first line of output. Without `--context` it is read with `kubectl config current-context`. With `--json`, stdout stays one JSON document: the context is the `context` field and the first line on stderr.

### Release
- A release workflow builds the sdist and wheel, writes a CycloneDX SBOM and SHA256SUMS, attests build provenance, and publishes the files with a GitHub release when a `v*` tag is pushed.
### Documentation
- `SECURITY.md` now states that the LLM check opens network connections and sends the key to the address given, and lists the minimal read-only permissions, the optional extra reads and what `--llm-service` needs. The permissions are also in the README.
- README "Compared with other tools": added the krew plugin why-blocked, and stated that kwait is the CI gate that waits and explains, with no accuracy claim against the other tools.
## 0.1.3 - 2026-12-12

### Fixed

- When only tainted nodes are left (for example the EKS Auto Mode system node after other node pools scaled to zero), the scheduler message names only taints and never the pod's node selector, so kwait printed taints. kwait now checks the node selector and required node affinity against node labels with a label selector query, and reports `affinity` first when no node matches. It falls back to the scheduler message when nodes cannot be read or the affinity has no label selector form (`Gt`, `Lt`, `matchFields`). (#1)
- When the cluster has no nodes at all, the scheduler message is "no nodes available to schedule pods". kwait now reads the Karpenter NodePools, and reports `affinity` first when no NodePool can create a node with the labels the pod requires and taints it tolerates. Well-known labels (zone, instance type, architecture and similar) are left to the scheduler. Found on EKS Auto Mode v1.37 while #1 was rerun.
- A PersistentVolumeClaim whose storage class does not exist is reported as `pvc-unbound` even when the scheduler message says only that no nodes are available. Found in the same run.
- A cause printed during the wait could be missing from the final result, because the last look happened between container restarts or was cut short by the deadline. The final result now keeps the most recent explanation printed during the wait when the last look finds none or was cut short. (#2)
- `first_completion_at_seconds` held the time of the last successful completion, so `gap_seconds` was overstated by the settle period. It is now the first completion of the final ready period. A completion failure after a success, or the resource becoming not ready, starts the count again. (#3)
- With slow kubectl calls (an exec credential plugin such as `aws eks get-token`), kwait ran far past `--timeout`. Every kubectl call now gets the time left as `--request-timeout`, the kubectl process is stopped at the deadline, and no call starts after `--timeout` plus a grace of 10% (at most 10 seconds). The stall message reports the time without change, measured before the explanation is computed. (#4)
- README: the unit test code block was broken.

### Security

- `--llm-url` accepted any URL scheme, and Python's `urllib` also opens `file:` and `ftp:` URLs. kwait now refuses every scheme other than `http` and `https` before opening the URL.
- The GitHub Actions workflows pin every third-party action by commit SHA, set minimal permissions, and do not keep the checkout token. CodeQL, OpenSSF Scorecard and Dependabot are set up for the repository.

### Changed

- Package metadata uses an SPDX licence expression (needs setuptools 77 or newer to build) and lists project URLs and more classifiers.
- README: a comparison with `kubectl describe`, `kubectl wait`, kube-health, why-pending, why-fail, k8sgpt, HolmesGPT and Popeye.

## 0.1.2 - 2026-12-08

### Fixed

- A pod that crashes and restarts was reported as ready, because without a readiness probe it is Ready for a moment between crashes. kwait now reports ready only after the resource stayed ready with no new container restarts for a settle period. Found on EKS v1.36.5 and kind v1.37.0.
- On EKS Auto Mode, a taint on the system node pool was ranked above the pod's own node selector or affinity. A constraint the pod sets itself now ranks above taints, unless every node is tainted.
- A Deployment is ready only when `readyReplicas` also equals the desired replicas.
- `elapsed_seconds` in the JSON result could be earlier than the time of the first LLM completion. Both now use the same end time.

### Added

- `--settle` (default 10 seconds, at least `minReadySeconds`, 0 turns it off).
- Cloud capacity cause: Karpenter and EKS Auto Mode `InsufficientCapacityError` events on the pod or its NodeClaim rank first, with instance types and zones.
- Extended resources such as `nvidia.com/gpu` rank above CPU and memory when no node has them.
- A hint for a known vLLM problem: a Service named `vllm` without `enableServiceLinks: false` makes vLLM stop at start-up.
- LLM readiness: `--llm-url` or `--llm-service` make kwait wait for a real completion from an OpenAI-compatible server after the resource is ready, with a three-rung check, causes for each failure and a measured gap. Options `--llm-model`, `--llm-api`, `--llm-timeout` and `--api-key-env`.
- Seven scenarios for it, six on a simulated server and one on a real Ollama server.
- Results from an EKS cluster and from a vLLM server on one NVIDIA T4 GPU in the README.
- Kubernetes 1.36 and 1.37 in the e2e matrix, and three runs for the timing-dependent scenarios.

## 0.1.1 - 2026-12-08

### Added

- Real-cluster scenario runner in `e2e/` and a GitHub Actions workflow that runs it on kind for six Kubernetes versions (1.30 to 1.35).
- Scenarios for rollouts to a bad image, failing init containers, two faults in one pod, and read-only identities that cannot read events or pods.
- The `policy-denied` cause for ValidatingAdmissionPolicy denials.
- Tested-scenarios section in the README with recorded results.

### Fixed

- Exit code 137 with a memory limit is reported as a likely out-of-memory kill. Kubernetes 1.33 sometimes records "Error" instead of "OOMKilled".
- A create failure that repeated for every pod name (for example Pod Security Admission) is now reported once.
- The "Error creating:" prefix is removed from create-failure evidence.

## 0.1.0 - 2026-12-07

### Added

- First release: `kwait` waits for Deployments, StatefulSets, DaemonSets, ReplicaSets, Jobs, Pods and any resource with a Ready or Available condition, and explains the most likely cause on a stall, a failure or a timeout.
