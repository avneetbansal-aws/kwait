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

## Other ways to run it
The GitHub Action, the container image and `kwait.pyz` ship from release 0.2.0. Until it is published, the references below to v0.2.0 do not resolve yet.
GitHub Action. Pin the ref to a release tag. The action installs the kwait version that ships with that tag, so the tag pins kwait as well. It needs `kubectl` and cluster access from an earlier step.
```
- uses: avneetbansal-aws/kwait@v0.2.0
  with:
    resource: deployment/web
    namespace: shop
    timeout: "300"
    fail-fast: "true"
```
When the Deployment is broken the step fails and the log shows the JSON result with the cause. Inputs are passed to the script through environment variables, never interpolated into it. Optional inputs are `context`, `endpoints` and `package`.

Container image. It holds kwait and `kubectl` and runs as user 10001. The kubeconfig that you mount must be readable by that user.
```
docker run --rm --network host \
  -v "$HOME/.kube/config:/home/kwait/.kube/config:ro" \
  ghcr.io/avneetbansal-aws/kwait:0.2.0 deployment/web -n shop --fail-fast
gh attestation verify oci://ghcr.io/avneetbansal-aws/kwait:0.2.0 --repo avneetbansal-aws/kwait
```
Single file. `kwait.pyz` needs only Python 3.10 or newer and no pip install. Download it from the release page, then verify and run it.
```
gh release download v0.2.0 --repo avneetbansal-aws/kwait --pattern kwait.pyz --pattern SHA256SUMS
sha256sum --check --ignore-missing SHA256SUMS
gh attestation verify kwait.pyz --repo avneetbansal-aws/kwait
python3 kwait.pyz deployment/web -n shop --fail-fast
```

As a kubectl plugin through krew. This path is tested on Linux, and the same archive installs on macOS. krew has no usable entry point for Windows here, so on Windows use pip, pipx or kwait.pyz. Python 3.10 or newer must be on the PATH as `python3`.

```
kubectl krew index add kwait https://github.com/avneetbansal-aws/kwait.git
kubectl krew install kwait/wait-explain
kubectl wait-explain deployment/web -n shop --fail-fast
```

## Roll out safely

1. Run `kwait ... || true` for a week. Read the explanations next to real failures.
2. Remove `|| true` and add `--fail-fast`.
3. Pin the version.

## Limits

- It checks one resource and its pods. It does not read logs or fix anything.
- A container that crashes after the first 10 seconds of readiness is not caught. Raise `--settle` for those.
