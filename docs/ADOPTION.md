# Adopting kwait

This page shows how to put kwait into a delivery pipeline in four steps. Each step is small and can be undone.

kwait only runs `kubectl get`. It never changes the cluster.

## 1. Install

```
pipx install kwait
kwait --version
```

Python 3.10 or newer and `kubectl` on the PATH are required. If you cannot install Python on the runner, use the container image (see step 4).

Until the first PyPI release is out, install from the repository:

```
pipx install "git+https://github.com/avneetbansal-aws/kwait@v0.1.4"
```

## 2. Give it read-only access

Apply [`examples/rbac.yaml`](../examples/rbac.yaml) in the namespace you deploy to, and bind it to the identity your pipeline uses. It allows `get` and `list` on deployments, replicasets, pods and events, and nothing else. Without the optional reads, kwait still works and prints a shorter explanation. The README section "Permissions" lists the optional reads.

## 3. Run it after the deploy step

Replace `kubectl rollout status` or `kubectl wait` with one call:

```
kubectl apply -f deploy.yaml
kwait deployment/web -n shop --timeout 300 --fail-fast
```

| Exit code | Meaning | What the pipeline should do |
| --- | --- | --- |
| 0 | Ready | Continue |
| 1 | Failed, or `--fail-fast` found a cause that will not clear | Stop the job and show the output |
| 2 | Timed out | Stop the job and show the output |
| 3 | kwait could not run (resource not found, kubectl missing, bad arguments) | Stop the job and fix the pipeline |

For a machine-readable result, add `--json`. Progress goes to stderr and stdout holds one JSON document:

```
kwait deployment/web -n shop --json > kwait.json || true
jq '{context, elapsed_seconds}' kwait.json
```

Ready-made pipeline files:

- GitHub Actions: [`examples/github-actions.yml`](../examples/github-actions.yml), or the reusable action in the repository root (`uses: avneetbansal-aws/kwait@v0.1.4`).
- GitLab CI: [`examples/gitlab-ci.yml`](../examples/gitlab-ci.yml).
- Argo CD post-sync hook: [`examples/argocd-postsync-job.yaml`](../examples/argocd-postsync-job.yaml).
- Helm: run `helm upgrade --install ...` first, then `kwait deployment/NAME -n NAMESPACE`. Do not use `--wait` and kwait together, because Helm would stop at its own timeout and print a shorter message.

## 4. Roll it out in stages

1. Week one, advisory: `kwait ... || true`. The pipeline never fails because of kwait, and the team reads the explanations next to real failures.
2. Week two, gate: remove `|| true` and add `--fail-fast`.
3. Pin the version (`kwait==0.1.4`) and update it on purpose. Before 1.0 the wording of explanations and the JSON fields may change in a minor version. Exit codes 0 to 3 are the stable interface.

If the runner has no Python, use the container image:

```
docker run --rm -v "$HOME/.kube:/home/kwait/.kube:ro" ghcr.io/avneetbansal-aws/kwait:0.1.4 deployment/web -n shop
```

## Things to know before you adopt it

- kwait waits for one resource and its pods. It does not scan a cluster, read container logs or fix anything.
- A container that crashes only after the settle period (default 10 seconds) is reported as ready. Raise `--settle` for those workloads.
- The explanation is a ranked guess with evidence, not a proof. Read the evidence line.
- kwait has been tested on kind (Kubernetes 1.30 to 1.37) and on EKS. GKE and AKS are not covered.
