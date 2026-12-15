# Security

`kwait` runs `kubectl get` with the credentials of the current kubectl context. It does not write to the cluster and does not store credentials. Text that comes from the cluster or from an LLM server is stripped of control characters, bidirectional marks and overrides, and zero-width characters before it is printed or written to the JSON result.

## Network connections

Without the LLM options, kwait opens no network connection of its own. It starts `kubectl`, and kubectl talks to the cluster.

The LLM check does open connections. With `--llm-url`, kwait sends HTTP requests (`GET /v1/models` and a `POST` for a short completion) to the address given. When `--api-key-env` is set, the key is sent in an `Authorization` header to that address, and to no other. kwait refuses a plain `http` address together with an API key unless the host is loopback (`127.0.0.0/8`, `::1` or `localhost`), and exits with code 3. A redirect to another scheme, host or port is not followed, so the key does not follow it. The key is never printed or written to the JSON result, and the key value is replaced in any error text that a server returns. The replacement is an exact match on the key as sent, as a JSON-escaped string and as a URL-encoded string (percent form and plus form). It does not find a key that a server has changed in another way, for example base64. A key shorter than 8 characters is not redacted as a substring, only where it stands alone as a whole token, so use a longer key.

With `--llm-service`, kwait starts `kubectl port-forward` bound to `127.0.0.1` and sends the requests through that local port. The key, when set, goes to the Service through the tunnel. This needs the `create` verb on `pods/portforward`, which is more than read access. Because kubectl resolves a Service target to a pod, it also needs `get` on `services` and `get` and `list` on `pods`. That list comes from how kubectl works and has not been tested with a limited identity. Leave `--llm-service` unused when the identity must stay read-only.

## Permissions

The minimal read-only permissions that work, checked with a limited identity on a live cluster, are `get` and `list` on `deployments`, `replicasets`, `pods` and `events` in one namespace. Without `events`, an image pull cause is still found. Without `pods`, kwait falls back to "No known cause found".

kwait also makes optional reads, and skips the matching check when one is denied. `get` on `nodes` and on `nodepools.karpenter.sh` serves the scheduling checks. `get` on `persistentvolumeclaims` and on `storageclasses` serves the unbound volume check. With `--endpoints`, `get` on `services` and `endpointslices` is added. To wait for another kind (a StatefulSet, a Job or a custom resource), the identity needs `get` on that kind.
## Reporting a vulnerability

Use the private vulnerability reporting feature of this repository: https://github.com/avneetbansal-aws/kwait/security/advisories/new (Security tab, "Report a vulnerability"). Please do not open a public issue for it.

A first reply can be expected within one week. After a report is confirmed, a fix is released as soon as it is ready and the reporter is credited in the advisory unless they prefer otherwise. Details are published after the fix is available.

## Supported versions

The latest release.
