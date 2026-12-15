# Security

`kwait` runs `kubectl get` with the credentials of the current kubectl context. It does not write to the cluster and does not store credentials. Text that comes from the cluster or from an LLM server is stripped of control characters, bidirectional marks and overrides, zero-width characters, the soft hyphen, filler characters, variation selectors and tag characters (U+E0000 to U+E007F) before it is printed or written to the JSON result. Stripping is silent: nothing marks the place where a character was removed. A line of that text that starts with a GitHub Actions workflow command (`::error::`, `::add-mask::`, `##[group]`) gets a space inside the marker, so it is not run as a command in a CI log.

## Network connections

Without the LLM options, kwait opens no network connection of its own. It starts `kubectl`, and kubectl talks to the cluster.

The LLM check does open connections. With `--llm-url`, kwait sends HTTP requests (`GET /v1/models` and a `POST` for a short completion) to the address given. When `--api-key-env` is set, the key is sent in an `Authorization` header to that address, and to no other. kwait refuses a plain `http` address together with an API key unless the host is loopback (`127.0.0.0/8`, `::1` or `localhost`), and exits with code 3. A redirect to another scheme, host or port is not followed, so the key does not follow it. The key is never printed or written to the JSON result, and the key value is replaced in any error text that a server returns. The replacement is an exact match on the key as sent, as a JSON-escaped string and as a URL-encoded string (percent form and plus form). It does not find a key that a server has changed in another way, for example base64. A key shorter than 8 characters is not redacted as a substring, only where it stands alone as a whole token, so use a longer key.

With `--llm-service`, kwait starts `kubectl port-forward` bound to `127.0.0.1` and sends the requests through that local port. The key, when set, goes to the Service through the tunnel. This needs the `create` verb on `pods/portforward`, which is more than read access. Because kubectl resolves a Service target to a pod, it also needs `get` on `services` and `get` and `list` on `pods`. That list comes from how kubectl works and has not been tested with a limited identity. Leave `--llm-service` unused when the identity must stay read-only.

## Untrusted input
A name that kwait takes from the cluster and passes to `kubectl get`, for example the claim name of a volume in a pod spec, is refused when it starts with a dash, so a tenant who can create a pod cannot add a kubectl option such as `--server` to a call that you run. The call is skipped and that check shows no result.
The environment variable named by `--api-key-env` is removed from the environment of `kubectl`, `helm` and `kubectl port-forward`, so exec credential plugins do not inherit the key.
A kubeconfig is executable: kubectl and helm run the exec credential plugins and auth-provider commands that it names. Use only a kubeconfig that you trust.
`--file` hands the path to `kubectl get -f`, which also accepts a directory and an `http` or `https` URL. In the GitHub Action, `package` is passed to `pip install` and accepts any requirement, including a URL. Never fill it from event data such as a pull request title. The Action prints the JSON result to the job log, which is public on a public repository.
kwait sets no limit on the size of what kubectl, helm or standard input return, so a very large cluster or stream uses memory in proportion. `--file` and `--helm` start one `kubectl` loop per object in the manifest.
## Permissions

The minimal read-only permissions that work, checked with a limited identity on a live cluster, are `get` and `list` on `deployments`, `replicasets`, `pods` and `events` in one namespace. Without `events`, an image pull cause is still found. Without `pods`, kwait falls back to "No known cause found".

kwait also makes optional reads, and skips the matching check when one is denied. `get` on `nodes` and on `nodepools.karpenter.sh` serves the scheduling checks. `get` on `persistentvolumeclaims` and on `storageclasses` serves the unbound volume check. With `--endpoints`, `get` on `services` and `endpointslices` is added. `--preflight` also reads `pods` in all namespaces. `--helm` runs `helm get manifest`, which reads the release record (a Secret in the namespace) with the credentials of the context. `--file` reads the objects named in the manifest and never applies it. To wait for another kind (a StatefulSet, a Job or a custom resource), the identity needs `get` on that kind.
## Reporting a vulnerability

Use the private vulnerability reporting feature of this repository: https://github.com/avneetbansal-aws/kwait/security/advisories/new (Security tab, "Report a vulnerability"). Please do not open a public issue for it.

A first reply can be expected within one week. After a report is confirmed, a fix is released as soon as it is ready and the reporter is credited in the advisory unless they prefer otherwise. Details are published after the fix is available.

## Supported versions

The latest release.
