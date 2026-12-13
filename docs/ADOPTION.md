# Adopt kwait

kwait waits for a Kubernetes resource and says why when it fails. It only runs `kubectl get`.

## 1. Install

```
pip install kwait
```

Needs Python 3.10 or newer and `kubectl`.

## 2. Add one line after your deploy step

```
kubectl apply -f deploy.yaml          # your own manifest
kwait deployment/web -n shop --timeout 300 --fail-fast
```

kwait uses the same cluster access as `kubectl`. If your pipeline can run `kubectl rollout status`, it can run kwait.

## 3. Read the result

| Exit code | Meaning |
| --- | --- |
| 0 | Ready |
| 1 | Failed (the output names the cause) |
| 2 | Timed out (the output names the likely cause) |
| 3 | kwait could not run |

Add `--json` for one JSON result on stdout.

## Try it first (2 minutes)

```
kubectl create namespace demo
kubectl apply -n demo -f https://raw.githubusercontent.com/avneetbansal-aws/kwait/main/examples/deploy.yaml
kwait deployment/web -n demo                      # exit 0

kubectl set image -n demo deployment/web '*=public.ecr.aws/nginx/nginx:no-such-tag'
kwait deployment/web -n demo --timeout 90 --fail-fast   # names the image-pull cause
kubectl delete namespace demo
```

## Pipeline examples

[GitHub Actions](../examples/github-actions.yml), [GitLab CI](../examples/gitlab-ci.yml), [Argo CD post-sync hook](../examples/argocd-postsync-job.yaml).

## Restricted pipeline identity?

Only needed if your pipeline cannot already run `kubectl get`. Apply [`examples/rbac.yaml`](../examples/rbac.yaml). It grants `get` and `list` on deployments, replicasets, pods and events.

## Roll out safely

1. Run `kwait ... || true` for a week. Read the explanations next to real failures.
2. Remove `|| true` and add `--fail-fast`.
3. Pin the version.

## Limits

- It checks one resource and its pods. It does not read logs or fix anything.
- A container that crashes after the first 10 seconds of readiness is not caught. Raise `--settle` for those.
