"""Scenarios for the real-cluster run. Each one states the expected result before anything runs.

Fields
  id, title      short name and one-line description
  kind           what the scenario checks
  manifest       YAML applied into a fresh namespace. {ns} is replaced by the namespace name.
  resource       what kwait waits for
  args           extra kwait options
  timeout        seconds
  expect_exit    expected kwait exit code
  expect_cause   code of the cause that must print first, or None
  pre, post      shell steps run with kubectl before and after. {ns} is replaced.
  requires_crd   skip the scenario when this CRD is not installed
  file           true when kwait is given the manifest through --file instead of a resource. The file holds
                 file_manifest when that is set, else manifest.
  expect_resources  outcome expected for each resource name, for scenarios that use --file
"""

NGINX = "nginx:1.27"


def deployment(name, image=NGINX, replicas=1, extra_container="", extra_pod="", command=""):
    return f"""
apiVersion: apps/v1
kind: Deployment
metadata: {{name: {name}}}
spec:
  replicas: {replicas}
  selector: {{matchLabels: {{app: {name}}}}}
  template:
    metadata: {{labels: {{app: {name}}}}}
    spec:
{extra_pod}      containers:
      - name: app
        image: {image}
{command}{extra_container}"""


def job(name, command, backoff=0):
    return f"""
apiVersion: batch/v1
kind: Job
metadata: {{name: {name}}}
spec:
  backoffLimit: {backoff}
  template:
    spec:
      restartPolicy: Never
      containers:
      - name: app
        image: busybox:1.36
        command: ["sh", "-c", "{command}"]
"""


SIM_SERVER = """
import json, os, time, http.server
START = time.time()
WARM = float(os.environ.get("WARMUP", "0"))
MODE = os.environ.get("MODE", "ok")
KEY = os.environ.get("KEY", "")

class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass
    def send_json(self, code, body):
        raw = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)
    def authorized(self):
        if KEY and self.headers.get("Authorization") != "Bearer " + KEY:
            self.send_json(401, {"error": {"message": "Invalid API key"}})
            return False
        return True
    def do_GET(self):
        if self.path == "/health":
            return self.send_json(200, {})
        if self.path == "/v1/models" and self.authorized():
            data = [] if MODE == "nomodel" else [{"id": "sim-model"}]
            return self.send_json(200, {"object": "list", "data": data})
    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        self.rfile.read(n)
        if not self.authorized():
            return
        if MODE == "stuck" or time.time() - START < WARM:
            return self.send_json(503, {"error": {"message": "Model is loading"}})
        self.send_json(200, {"choices": [{"message": {"role": "assistant", "content": "ready"}}]})

http.server.ThreadingHTTPServer(("0.0.0.0", 8000), H).serve_forever()
"""


def sim_llm(warmup=0, mode="ok", key=""):
    """A simulated OpenAI-compatible server. /health and the pod probe are always healthy, like a server that is up but not warm."""
    script = "".join("    " + line + "\n" if line else "\n" for line in SIM_SERVER.strip("\n").split("\n"))
    return f"""
apiVersion: v1
kind: ConfigMap
metadata: {{name: sim}}
data:
  server.py: |
{script}---
apiVersion: apps/v1
kind: Deployment
metadata: {{name: llm}}
spec:
  replicas: 1
  selector: {{matchLabels: {{app: llm}}}}
  template:
    metadata: {{labels: {{app: llm}}}}
    spec:
      containers:
      - name: server
        image: python:3.12-alpine
        command: ["python", "/app/server.py"]
        env:
        - {{name: WARMUP, value: "{warmup}"}}
        - {{name: MODE, value: "{mode}"}}
        - {{name: KEY, value: "{key}"}}
        ports: [{{containerPort: 8000}}]
        readinessProbe: {{httpGet: {{path: /health, port: 8000}}, periodSeconds: 2}}
        volumeMounts: [{{name: app, mountPath: /app}}]
      volumes: [{{name: app, configMap: {{name: sim}}}}]
---
apiVersion: v1
kind: Service
metadata: {{name: llm}}
spec:
  selector: {{app: llm}}
  ports: [{{port: 8000}}]
"""


OLLAMA = """
apiVersion: apps/v1
kind: Deployment
metadata: {name: llm}
spec:
  replicas: 1
  selector: {matchLabels: {app: llm}}
  template:
    metadata: {labels: {app: llm}}
    spec:
      containers:
      - name: ollama
        image: ollama/ollama:0.40.21
        command: ["sh", "-c", "ollama serve & until ollama list >/dev/null 2>&1; do sleep 1; done; ollama pull smollm2:135m; wait"]
        ports: [{containerPort: 11434}]
        readinessProbe: {httpGet: {path: /, port: 11434}, periodSeconds: 2}
---
apiVersion: v1
kind: Service
metadata: {name: llm}
spec:
  selector: {app: llm}
  ports: [{port: 11434}]
"""

LLM = ["--llm-service"]

SCENARIOS = [
    dict(
        id="healthy",
        title="Healthy Deployment, 2 replicas",
        kind="baseline",
        manifest=deployment("web", replicas=2),
        resource="deployment/web",
        timeout=120,
        expect_exit=0,
        expect_cause=None,
    ),
    dict(
        id="slow-start",
        title="Readiness probe passes after an 8 second delay",
        kind="baseline",
        manifest=deployment(
            "web",
            replicas=2,
            extra_container="""        readinessProbe: {httpGet: {path: /, port: 80}, initialDelaySeconds: 8, periodSeconds: 2}
""",
        ),
        resource="deployment/web",
        timeout=120,
        expect_exit=0,
        expect_cause=None,
    ),
    dict(
        id="bad-image",
        title="Image tag does not exist",
        kind="pod",
        manifest=deployment("web", image="nginx:does-not-exist"),
        resource="deployment/web",
        timeout=45,
        expect_exit=2,
        expect_cause="image-pull",
    ),
    dict(
        id="bad-image-fail-fast",
        title="Image tag does not exist, with --fail-fast",
        kind="pod",
        manifest=deployment("web", image="nginx:does-not-exist"),
        resource="deployment/web",
        timeout=120,
        args=["--fail-fast"],
        expect_exit=1,
        expect_cause="image-pull",
    ),
    dict(
        id="crash-loop",
        title="Container exits with code 1",
        kind="pod",
        manifest=deployment(
            "web",
            image="busybox:1.36",
            command="""        command: ["sh", "-c", "echo boom; exit 1"]
""",
        ),
        resource="deployment/web",
        timeout=90,
        expect_exit=2,
        expect_cause="crash-loop",
        repeat=3,
    ),
    dict(
        id="oom-killed",
        title="Container allocates 200 MiB with a 40 MiB limit",
        kind="pod",
        manifest=deployment(
            "web",
            image="python:3.12-alpine",
            command="""        command: ["python", "-c", "x = bytearray(200*1024*1024); import time; time.sleep(600)"]
""",
            extra_container="""        resources: {limits: {memory: 40Mi}}
""",
        ),
        resource="deployment/web",
        timeout=90,
        expect_exit=2,
        expect_cause="oom-killed",
        repeat=3,
    ),
    dict(
        id="missing-secret",
        title="Environment variable reads a Secret that does not exist",
        kind="pod",
        manifest=deployment(
            "web",
            extra_container="""        env:
        - name: DB_PASSWORD
          valueFrom: {secretKeyRef: {name: db-pass, key: password}}
""",
        ),
        resource="deployment/web",
        timeout=45,
        expect_exit=2,
        expect_cause="config-error",
    ),
    dict(
        id="failing-probe",
        title="Readiness probe path returns 404",
        kind="pod",
        manifest=deployment(
            "web",
            extra_container="""        readinessProbe: {httpGet: {path: /nope, port: 80}, periodSeconds: 3}
""",
        ),
        resource="deployment/web",
        timeout=60,
        expect_exit=2,
        expect_cause="probe-failing",
    ),
    dict(
        id="cpu-too-big",
        title="Pod requests 1000 CPUs",
        kind="scheduling",
        manifest=deployment(
            "web",
            extra_container="""        resources: {requests: {cpu: "1000"}}
""",
        ),
        resource="deployment/web",
        timeout=45,
        expect_exit=2,
        expect_cause="insufficient-resources",
    ),
    # Expected before the first run (0.2.0 GPU preflight). kind has no GPU node and no Karpenter, so the cause comes
    # from the node check alone: no node has nvidia.com/gpu allocatable and there is no NodePool to create one.
    # --preflight must answer from the pods or the template without waiting and exit 1 with resource-unobtainable.
    # --fail-fast must stop on the same cause once the scheduler marks the pod Unschedulable and exit 1, not 2.
    # On kwait 0.1.4 neither option exists for this (--preflight is rejected, --fail-fast waits for the timeout, exit 2).
    dict(
        id="gpu-preflight",
        title="Pod requests 1 nvidia.com/gpu, no node has a GPU and there is no Karpenter, with --preflight",
        kind="scheduling",
        manifest=deployment(
            "web",
            extra_container="""        resources: {limits: {nvidia.com/gpu: 1}}
""",
        ),
        resource="deployment/web",
        args=["--preflight"],
        timeout=45,
        expect_exit=1,
        expect_cause="resource-unobtainable",
    ),
    dict(
        id="gpu-fail-fast",
        title="Pod requests 1 nvidia.com/gpu, no node has a GPU and there is no Karpenter, with --fail-fast",
        kind="scheduling",
        manifest=deployment(
            "web",
            extra_container="""        resources: {limits: {nvidia.com/gpu: 1}}
""",
        ),
        resource="deployment/web",
        args=["--fail-fast"],
        timeout=90,
        expect_exit=1,
        expect_cause="resource-unobtainable",
    ),
    dict(
        id="taint",
        title="Every node has a taint the pod does not tolerate",
        kind="scheduling",
        pre=["kubectl taint nodes --all kwait-test=true:NoSchedule --overwrite"],
        post=["kubectl taint nodes --all kwait-test-"],
        manifest=deployment("web"),
        resource="deployment/web",
        timeout=45,
        expect_exit=2,
        expect_cause="taints",
        disruptive=True,
    ),
    dict(
        id="node-selector",
        title="Node selector matches no node",
        kind="scheduling",
        manifest=deployment(
            "web",
            extra_pod="""      nodeSelector: {disktype: ssd}
""",
        ),
        resource="deployment/web",
        timeout=45,
        expect_exit=2,
        expect_cause="affinity",
    ),
    dict(
        id="unbound-pvc",
        title="PersistentVolumeClaim names a storage class that does not exist",
        kind="scheduling",
        manifest="""
apiVersion: v1
kind: PersistentVolumeClaim
metadata: {name: data}
spec:
  accessModes: [ReadWriteOnce]
  storageClassName: does-not-exist
  resources: {requests: {storage: 1Gi}}
"""
        + "---"
        + deployment(
            "web",
            extra_container="""        volumeMounts: [{name: data, mountPath: /data}]
""",
            extra_pod="""      volumes: [{name: data, persistentVolumeClaim: {claimName: data}}]
""",
        ),
        resource="deployment/web",
        timeout=45,
        expect_exit=2,
        expect_cause="pvc-unbound",
    ),
    dict(
        id="quota",
        title="ResourceQuota allows 1 pod, Deployment wants 3",
        kind="admission",
        manifest="""
apiVersion: v1
kind: ResourceQuota
metadata: {name: tiny}
spec: {hard: {pods: "1"}}
"""
        + "---"
        + deployment("web", replicas=3),
        resource="deployment/web",
        timeout=60,
        expect_exit=2,
        expect_cause="quota-exceeded",
    ),
    dict(
        id="pod-security",
        title="Privileged pod in a namespace that enforces the restricted profile",
        kind="admission",
        pre=["kubectl label ns {ns} pod-security.kubernetes.io/enforce=restricted"],
        manifest=deployment(
            "web",
            extra_container="""        securityContext: {privileged: true}
""",
        ),
        resource="deployment/web",
        timeout=60,
        expect_exit=2,
        expect_cause="pod-security",
    ),
    dict(
        id="admission-policy",
        title="ValidatingAdmissionPolicy denies every pod in the namespace",
        kind="admission",
        manifest="""
apiVersion: admissionregistration.k8s.io/v1
kind: ValidatingAdmissionPolicy
metadata: {name: kwait-deny-{ns}}
spec:
  failurePolicy: Fail
  matchConstraints:
    resourceRules:
    - {apiGroups: [""], apiVersions: [v1], operations: [CREATE], resources: [pods]}
  validations:
  - expression: "false"
    message: "pods are not allowed in this namespace"
---
apiVersion: admissionregistration.k8s.io/v1
kind: ValidatingAdmissionPolicyBinding
metadata: {name: kwait-deny-{ns}}
spec:
  policyName: kwait-deny-{ns}
  validationActions: [Deny]
  matchResources:
    namespaceSelector: {matchLabels: {kubernetes.io/metadata.name: "{ns}"}}
""",
        manifest_late=deployment("web"),
        post=[
            "kubectl delete validatingadmissionpolicybinding,validatingadmissionpolicy kwait-deny-{ns} --ignore-not-found"
        ],
        resource="deployment/web",
        timeout=60,
        expect_exit=2,
        expect_cause="policy-denied",
        settle=15,
    ),
    dict(
        id="bad-rollout",
        title="Healthy Deployment, then an update to an image that does not exist",
        kind="pod",
        manifest=deployment("web", replicas=2),
        settle=30,
        manifest_late=deployment("web", replicas=2, image="nginx:does-not-exist"),
        resource="deployment/web",
        timeout=60,
        expect_exit=2,
        expect_cause="image-pull",
    ),
    dict(
        id="init-crash",
        title="Init container exits with code 1",
        kind="pod",
        manifest=deployment(
            "web",
            extra_pod="""      initContainers:
      - {name: setup, image: "busybox:1.36", command: ["sh", "-c", "echo init failed; exit 1"]}
""",
        ),
        resource="deployment/web",
        timeout=90,
        expect_exit=2,
        expect_cause="crash-loop",
        repeat=3,
    ),
    dict(
        id="two-faults",
        title="Two containers: one cannot pull its image, the other crashes",
        kind="pod",
        manifest=deployment(
            "web",
            image="busybox:1.36",
            command="""        command: ["sh", "-c", "exit 1"]
""",
            extra_container="""      - name: sidecar
        image: nginx:does-not-exist
""",
        ),
        resource="deployment/web",
        timeout=90,
        expect_exit=2,
        expect_cause="image-pull",
        expect_also=["crash-loop"],
    ),
    dict(
        id="schedule-and-probe",
        title="Two replicas with required pod anti-affinity on one node, and a readiness probe that always fails",
        kind="pod",
        manifest=deployment(
            "web",
            replicas=2,
            extra_pod="""      affinity:
        podAntiAffinity:
          requiredDuringSchedulingIgnoredDuringExecution:
          - labelSelector: {matchLabels: {app: web}}
            topologyKey: kubernetes.io/hostname
""",
            extra_container="""        readinessProbe: {httpGet: {path: /does-not-exist, port: 80}, periodSeconds: 2}
""",
        ),
        resource="deployment/web",
        timeout=60,
        expect_exit=2,
        expect_cause="affinity",
        expect_also=["probe-failing"],
    ),
    dict(
        id="rbac-no-events",
        title="Read-only identity that cannot read events, bad image",
        kind="rbac",
        manifest=deployment("web", image="nginx:does-not-exist"),
        rbac_rules=[
            {"apiGroups": ["apps"], "resources": ["deployments", "replicasets"], "verbs": ["get", "list"]},
            {"apiGroups": [""], "resources": ["pods", "services"], "verbs": ["get", "list"]},
            {"apiGroups": ["discovery.k8s.io"], "resources": ["endpointslices"], "verbs": ["get", "list"]},
        ],
        resource="deployment/web",
        timeout=45,
        expect_exit=2,
        expect_cause="image-pull",
    ),
    dict(
        id="rbac-no-pods",
        title="Read-only identity that cannot read pods, bad image",
        kind="rbac",
        manifest=deployment("web", image="nginx:does-not-exist"),
        rbac_rules=[{"apiGroups": ["apps"], "resources": ["deployments"], "verbs": ["get"]}],
        resource="deployment/web",
        timeout=30,
        expect_exit=2,
        expect_cause=None,
    ),
    dict(
        id="job-success",
        title="Job that exits 0",
        kind="workload",
        manifest=job("task", "echo ok"),
        resource="job/task",
        timeout=90,
        expect_exit=0,
        expect_cause=None,
    ),
    dict(
        id="job-failure",
        title="Job that exits 1 with backoffLimit 0",
        kind="workload",
        manifest=job("task", "echo bad; exit 1"),
        resource="job/task",
        timeout=90,
        expect_exit=1,
        expect_cause="job-failed",
    ),
    dict(
        id="statefulset",
        title="StatefulSet, 2 replicas",
        kind="workload",
        manifest="""
apiVersion: apps/v1
kind: StatefulSet
metadata: {name: db}
spec:
  serviceName: db
  replicas: 2
  selector: {matchLabels: {app: db}}
  template:
    metadata: {labels: {app: db}}
    spec:
      containers: [{name: app, image: nginx:1.27}]
""",
        resource="statefulset/db",
        timeout=120,
        expect_exit=0,
        expect_cause=None,
    ),
    dict(
        id="daemonset",
        title="DaemonSet on every node",
        kind="workload",
        manifest="""
apiVersion: apps/v1
kind: DaemonSet
metadata: {name: agent}
spec:
  selector: {matchLabels: {app: agent}}
  template:
    metadata: {labels: {app: agent}}
    spec:
      tolerations: [{operator: Exists}]
      containers: [{name: app, image: nginx:1.27}]
""",
        resource="daemonset/agent",
        timeout=120,
        expect_exit=0,
        expect_cause=None,
    ),
    dict(
        id="custom-resource",
        title="cert-manager Certificate that names an Issuer that does not exist",
        kind="custom resource",
        requires_crd="certificates.cert-manager.io",
        manifest="""
apiVersion: cert-manager.io/v1
kind: Certificate
metadata: {name: site}
spec:
  secretName: site-tls
  dnsNames: [example.test]
  issuerRef: {name: missing-issuer, kind: Issuer}
""",
        resource="certificate/site",
        timeout=45,
        expect_exit=2,
        expect_cause="condition-false",
    ),
    dict(
        id="endpoints-present",
        title="Healthy Deployment behind a Service, with --endpoints",
        kind="endpoints",
        manifest=deployment("web", replicas=2)
        + """---
apiVersion: v1
kind: Service
metadata: {name: web}
spec:
  selector: {app: web}
  ports: [{port: 80}]
""",
        resource="deployment/web",
        args=["--endpoints"],
        timeout=120,
        expect_exit=0,
        expect_cause=None,
    ),
    dict(
        id="llm-sim-healthy",
        title="Simulated LLM server that completes at once",
        kind="llm",
        manifest=sim_llm(),
        resource="deployment/llm",
        args=LLM + ["svc/llm:8000"],
        timeout=120,
        expect_exit=0,
        expect_cause=None,
        expect_max_gap=15,
    ),
    dict(
        id="llm-sim-warmup",
        title="Pod is Ready at once, /v1/models works, completions fail for the first 45 seconds",
        kind="llm",
        manifest=sim_llm(warmup=45),
        resource="deployment/llm",
        args=LLM + ["svc/llm:8000"],
        timeout=180,
        expect_exit=0,
        expect_cause=None,
        expect_min_gap=20,
    ),
    dict(
        id="llm-sim-stuck",
        title="Pod is Ready, models are listed, completions never work",
        kind="llm",
        manifest=sim_llm(mode="stuck"),
        resource="deployment/llm",
        args=LLM + ["svc/llm:8000"],
        timeout=60,
        expect_exit=2,
        expect_cause="llm-loading",
        expect_rung="models",
    ),
    dict(
        id="llm-sim-no-model",
        title="Pod is Ready, the server lists no model",
        kind="llm",
        manifest=sim_llm(mode="nomodel"),
        resource="deployment/llm",
        args=LLM + ["svc/llm:8000"],
        timeout=45,
        expect_exit=2,
        expect_cause="llm-model-missing",
        expect_rung="connect",
    ),
    dict(
        id="llm-sim-auth-missing",
        title="Server needs an API key and none is given, with --fail-fast",
        kind="llm",
        manifest=sim_llm(key="test-key"),
        resource="deployment/llm",
        args=LLM + ["svc/llm:8000", "--fail-fast"],
        timeout=90,
        expect_exit=1,
        expect_cause="llm-auth",
    ),
    dict(
        id="llm-sim-auth-ok",
        title="Server needs an API key and it is given through --api-key-env",
        kind="llm",
        manifest=sim_llm(key="test-key"),
        resource="deployment/llm",
        env={"KWAIT_E2E_KEY": "test-key"},
        args=LLM + ["svc/llm:8000", "--api-key-env", "KWAIT_E2E_KEY"],
        timeout=90,
        expect_exit=0,
        expect_cause=None,
    ),
    dict(
        id="llm-ollama-real",
        title="Real Ollama server on CPU (smollm2:135m), model pulled while the Pod becomes Ready",
        kind="llm",
        heavy=True,
        manifest=OLLAMA,
        resource="deployment/llm",
        args=LLM + ["svc/llm:11434", "--llm-model", "smollm2:135m", "--llm-timeout", "180"],
        timeout=900,
        expect_exit=0,
        expect_cause=None,
    ),
    dict(
        id="file-two-resources",
        title="Manifest file with a healthy Deployment and one that cannot pull its image, with --file",
        kind="multi-resource",
        manifest=deployment("web", replicas=1) + "---" + deployment("api", image="nginx:does-not-exist"),
        file=True,
        resource="",
        timeout=60,
        expect_exit=2,
        expect_cause="image-pull",
        expect_resources={"web": "ready", "api": "timeout"},
    ),
    dict(
        id="file-missing-resource",
        title="Manifest file names a Deployment that does not exist, with --file",
        kind="multi-resource",
        manifest=deployment("web", replicas=1),
        file_manifest=deployment("web", replicas=1) + "---" + deployment("ghost", replicas=1),
        file=True,
        resource="",
        timeout=60,
        expect_exit=3,
        expect_cause=None,
        expect_resources={"web": "ready", "ghost": "error"},
    ),
    dict(
        id="not-found",
        title="Resource does not exist",
        kind="error",
        manifest="",
        resource="deployment/nope",
        timeout=10,
        expect_exit=3,
        expect_cause=None,
    ),
    dict(
        id="kubectl-missing",
        title="kubectl is not on the PATH",
        kind="error",
        manifest="",
        resource="deployment/web",
        timeout=10,
        expect_exit=3,
        expect_cause=None,
        env={"PATH": ""},
    ),
]


def workload(kind, name, revision, strategy):
    extra = "  serviceName: " + name + "\n" if kind == "StatefulSet" else ""
    return f"""
apiVersion: apps/v1
kind: {kind}
metadata: {{name: {name}}}
spec:
{extra}{"  replicas: 3" + chr(10) if kind == "StatefulSet" else ""}  updateStrategy: {strategy}
  selector: {{matchLabels: {{app: {name}}}}}
  template:
    metadata: {{labels: {{app: {name}}}}}
    spec:
      tolerations: [{{operator: Exists}}]
      containers:
      - name: app
        image: {NGINX}
        env: [{{name: REVISION, value: "{revision}"}}]
        readinessProbe: {{httpGet: {{path: /, port: 80}}, periodSeconds: 2}}
"""


# The rollout rules for a StatefulSet partition and a DaemonSet with OnDelete depend on the status fields the
# controllers write while pods are replaced, so they are checked on a real cluster. Expectations, written before any
# run: with partition 1 only the pods with ordinal 1 and 2 move to the new revision, updatedReplicas ends at 2, and
# kwait must end ready (exit 0). A DaemonSet with OnDelete keeps its old pods after a template change, so
# updatedNumberScheduled stays below desiredNumberScheduled, and kwait must still end ready (exit 0, it timed out
# before the OnDelete rule). A ConfigMap has no readiness rule, so a single-resource wait must end at once with exit 3.
SCENARIOS += [
    dict(
        id="statefulset-partition",
        title="StatefulSet with partition 1 after a template change",
        kind="rollout",
        manifest=workload("StatefulSet", "web", 1, "{type: RollingUpdate, rollingUpdate: {partition: 1}}"),
        manifest_late=workload("StatefulSet", "web", 2, "{type: RollingUpdate, rollingUpdate: {partition: 1}}"),
        settle=30,
        resource="statefulset/web",
        timeout=180,
        expect_exit=0,
        expect_cause=None,
    ),
    dict(
        id="daemonset-ondelete",
        title="DaemonSet with OnDelete after a template change",
        kind="rollout",
        manifest=workload("DaemonSet", "agent", 1, "{type: OnDelete}"),
        manifest_late=workload("DaemonSet", "agent", 2, "{type: OnDelete}"),
        settle=20,
        resource="daemonset/agent",
        timeout=90,
        expect_exit=0,
        expect_cause=None,
    ),
    dict(
        id="configmap-no-rule",
        title="ConfigMap, a kind with no readiness rule",
        kind="error",
        manifest="""
apiVersion: v1
kind: ConfigMap
metadata: {name: settings}
data: {a: b}
""",
        resource="configmap/settings",
        timeout=60,
        expect_exit=3,
        expect_cause=None,
    ),
]

# Native sidecars participate in readiness even though they are init containers.
for probe in ("readiness", "startup"):
    SCENARIOS.append(
        dict(
            id=f"sidecar-{probe}-probe",
            title=f"Native sidecar running with a failing {probe} probe",
            kind="container",
            manifest=f"""
apiVersion: v1
kind: Pod
metadata: {{name: sidecar-probe}}
spec:
  initContainers:
  - name: sidecar
    image: busybox:1.36
    restartPolicy: Always
    command: ["sh", "-c", "sleep 3600"]
    {probe}Probe:
      exec: {{command: ["false"]}}
      periodSeconds: 2
      failureThreshold: 1000
  containers:
  - name: app
    image: busybox:1.36
    command: ["sh", "-c", "sleep 3600"]
""",
            resource="pod/sidecar-probe",
            timeout=25,
            expect_exit=2,
            expect_cause="probe-failing",
            settle=8,
        )
    )
