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


SCENARIOS = [
    dict(id="healthy", title="Healthy Deployment, 2 replicas", kind="baseline",
         manifest=deployment("web", replicas=2), resource="deployment/web", timeout=120,
         expect_exit=0, expect_cause=None),
    dict(id="slow-start", title="Readiness probe passes after an 8 second delay", kind="baseline",
         manifest=deployment("web", replicas=2, extra_container="""        readinessProbe: {httpGet: {path: /, port: 80}, initialDelaySeconds: 8, periodSeconds: 2}
"""), resource="deployment/web", timeout=120, expect_exit=0, expect_cause=None),
    dict(id="bad-image", title="Image tag does not exist", kind="pod",
         manifest=deployment("web", image="nginx:does-not-exist"), resource="deployment/web", timeout=45,
         expect_exit=2, expect_cause="image-pull"),
    dict(id="bad-image-fail-fast", title="Image tag does not exist, with --fail-fast", kind="pod",
         manifest=deployment("web", image="nginx:does-not-exist"), resource="deployment/web", timeout=120,
         args=["--fail-fast"], expect_exit=1, expect_cause="image-pull"),
    dict(id="crash-loop", title="Container exits with code 1", kind="pod",
         manifest=deployment("web", image="busybox:1.36", command="""        command: ["sh", "-c", "echo boom; exit 1"]
"""), resource="deployment/web", timeout=90, expect_exit=2, expect_cause="crash-loop"),
    dict(id="oom-killed", title="Container allocates 200 MiB with a 40 MiB limit", kind="pod",
         manifest=deployment("web", image="python:3.12-alpine", command="""        command: ["python", "-c", "x = bytearray(200*1024*1024); import time; time.sleep(600)"]
""", extra_container="""        resources: {limits: {memory: 40Mi}}
"""), resource="deployment/web", timeout=90, expect_exit=2, expect_cause="oom-killed"),
    dict(id="missing-secret", title="Environment variable reads a Secret that does not exist", kind="pod",
         manifest=deployment("web", extra_container="""        env:
        - name: DB_PASSWORD
          valueFrom: {secretKeyRef: {name: db-pass, key: password}}
"""), resource="deployment/web", timeout=45, expect_exit=2, expect_cause="config-error"),
    dict(id="failing-probe", title="Readiness probe path returns 404", kind="pod",
         manifest=deployment("web", extra_container="""        readinessProbe: {httpGet: {path: /nope, port: 80}, periodSeconds: 3}
"""), resource="deployment/web", timeout=60, expect_exit=2, expect_cause="probe-failing"),
    dict(id="cpu-too-big", title="Pod requests 1000 CPUs", kind="scheduling",
         manifest=deployment("web", extra_container="""        resources: {requests: {cpu: "1000"}}
"""), resource="deployment/web", timeout=45, expect_exit=2, expect_cause="insufficient-resources"),
    dict(id="taint", title="Every node has a taint the pod does not tolerate", kind="scheduling",
         pre=["kubectl taint nodes --all kwait-test=true:NoSchedule --overwrite"],
         post=["kubectl taint nodes --all kwait-test-"],
         manifest=deployment("web"), resource="deployment/web", timeout=45, expect_exit=2, expect_cause="taints", disruptive=True),
    dict(id="node-selector", title="Node selector matches no node", kind="scheduling",
         manifest=deployment("web", extra_pod="""      nodeSelector: {disktype: ssd}
"""), resource="deployment/web", timeout=45, expect_exit=2, expect_cause="affinity"),
    dict(id="unbound-pvc", title="PersistentVolumeClaim names a storage class that does not exist", kind="scheduling",
         manifest="""
apiVersion: v1
kind: PersistentVolumeClaim
metadata: {name: data}
spec:
  accessModes: [ReadWriteOnce]
  storageClassName: does-not-exist
  resources: {requests: {storage: 1Gi}}
""" + "---" + deployment("web", extra_container="""        volumeMounts: [{name: data, mountPath: /data}]
""", extra_pod="""      volumes: [{name: data, persistentVolumeClaim: {claimName: data}}]
"""), resource="deployment/web", timeout=45, expect_exit=2, expect_cause="pvc-unbound"),
    dict(id="quota", title="ResourceQuota allows 1 pod, Deployment wants 3", kind="admission",
         manifest="""
apiVersion: v1
kind: ResourceQuota
metadata: {name: tiny}
spec: {hard: {pods: "1"}}
""" + "---" + deployment("web", replicas=3), resource="deployment/web", timeout=60,
         expect_exit=2, expect_cause="quota-exceeded"),
    dict(id="pod-security", title="Privileged pod in a namespace that enforces the restricted profile", kind="admission",
         pre=["kubectl label ns {ns} pod-security.kubernetes.io/enforce=restricted"],
         manifest=deployment("web", extra_container="""        securityContext: {privileged: true}
"""), resource="deployment/web", timeout=60, expect_exit=2, expect_cause="pod-security"),
    dict(id="admission-policy", title="ValidatingAdmissionPolicy denies every pod in the namespace", kind="admission",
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
""", manifest_late=deployment("web"), post=["kubectl delete validatingadmissionpolicybinding,validatingadmissionpolicy kwait-deny-{ns} --ignore-not-found"],
         resource="deployment/web", timeout=60, expect_exit=2, expect_cause="policy-denied", settle=15),
    dict(id="bad-rollout", title="Healthy Deployment, then an update to an image that does not exist", kind="pod",
         manifest=deployment("web", replicas=2), settle=30,
         manifest_late=deployment("web", replicas=2, image="nginx:does-not-exist"),
         resource="deployment/web", timeout=60, expect_exit=2, expect_cause="image-pull"),
    dict(id="init-crash", title="Init container exits with code 1", kind="pod",
         manifest=deployment("web", extra_pod="""      initContainers:
      - {name: setup, image: "busybox:1.36", command: ["sh", "-c", "echo init failed; exit 1"]}
"""), resource="deployment/web", timeout=90, expect_exit=2, expect_cause="crash-loop"),
    dict(id="two-faults", title="Two containers: one cannot pull its image, the other crashes", kind="pod",
         manifest=deployment("web", image="busybox:1.36", command="""        command: ["sh", "-c", "exit 1"]
""", extra_container="""      - name: sidecar
        image: nginx:does-not-exist
"""), resource="deployment/web", timeout=90, expect_exit=2, expect_cause="image-pull", expect_also=["crash-loop"]),
    dict(id="rbac-no-events", title="Read-only identity that cannot read events, bad image", kind="rbac",
         manifest=deployment("web", image="nginx:does-not-exist"),
         rbac_rules=[{"apiGroups": ["apps"], "resources": ["deployments", "replicasets"], "verbs": ["get", "list"]},
                     {"apiGroups": [""], "resources": ["pods", "services"], "verbs": ["get", "list"]},
                     {"apiGroups": ["discovery.k8s.io"], "resources": ["endpointslices"], "verbs": ["get", "list"]}],
         resource="deployment/web", timeout=45, expect_exit=2, expect_cause="image-pull"),
    dict(id="rbac-no-pods", title="Read-only identity that cannot read pods, bad image", kind="rbac",
         manifest=deployment("web", image="nginx:does-not-exist"),
         rbac_rules=[{"apiGroups": ["apps"], "resources": ["deployments"], "verbs": ["get"]}],
         resource="deployment/web", timeout=30, expect_exit=2, expect_cause=None),    dict(id="job-success", title="Job that exits 0", kind="workload", manifest=job("task", "echo ok"),
         resource="job/task", timeout=90, expect_exit=0, expect_cause=None),
    dict(id="job-failure", title="Job that exits 1 with backoffLimit 0", kind="workload",
         manifest=job("task", "echo bad; exit 1"), resource="job/task", timeout=90, expect_exit=1, expect_cause="job-failed"),
    dict(id="statefulset", title="StatefulSet, 2 replicas", kind="workload", manifest="""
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
""", resource="statefulset/db", timeout=120, expect_exit=0, expect_cause=None),
    dict(id="daemonset", title="DaemonSet on every node", kind="workload", manifest="""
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
""", resource="daemonset/agent", timeout=120, expect_exit=0, expect_cause=None),
    dict(id="custom-resource", title="cert-manager Certificate that names an Issuer that does not exist", kind="custom resource",
         requires_crd="certificates.cert-manager.io", manifest="""
apiVersion: cert-manager.io/v1
kind: Certificate
metadata: {name: site}
spec:
  secretName: site-tls
  dnsNames: [example.test]
  issuerRef: {name: missing-issuer, kind: Issuer}
""", resource="certificate/site", timeout=45, expect_exit=2, expect_cause="condition-false"),
    dict(id="endpoints-present", title="Healthy Deployment behind a Service, with --endpoints", kind="endpoints",
         manifest=deployment("web", replicas=2) + """---
apiVersion: v1
kind: Service
metadata: {name: web}
spec:
  selector: {app: web}
  ports: [{port: 80}]
""", resource="deployment/web", args=["--endpoints"], timeout=120, expect_exit=0, expect_cause=None),
    dict(id="not-found", title="Resource does not exist", kind="error", manifest="",
         resource="deployment/nope", timeout=10, expect_exit=3, expect_cause=None),
    dict(id="kubectl-missing", title="kubectl is not on the PATH", kind="error", manifest="",
         resource="deployment/web", timeout=10, expect_exit=3, expect_cause=None, env={"PATH": ""}),
]
