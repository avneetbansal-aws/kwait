# Changelog

All notable changes are listed here. The format follows Keep a Changelog and the project uses Semantic Versioning. Before 1.0, explanation wording and JSON fields may change in a minor version. Exit codes 0 to 3 are the stable interface.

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
