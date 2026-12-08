# Changelog

All notable changes are listed here. The format follows Keep a Changelog and the project uses Semantic Versioning. Before 1.0, explanation wording and JSON fields may change in a minor version. Exit codes 0 to 3 are the stable interface.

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
