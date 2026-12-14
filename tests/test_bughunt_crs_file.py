"""Bug hunt 2, areas 4 and 5: common custom resources and --file input.

Each test starts with the behaviour the API reference or the project documents. Tests named *_holds pass on main and
record a suspicion that was checked and not reproduced. All other tests are expected to fail on main until the defect
is fixed.

Objects are hand-written to the real API shapes: metav1.Condition (observedGeneration per condition), cert-manager
v1 Certificate, Crossplane managed resource (Ready and Synced), Flux v2 Kustomization and HelmRelease, Argo Rollouts
v1alpha1 Rollout (status.observedGeneration is a string, status.phase is set by the controller).
"""
import json

from builders import Cluster
from kwait.cli import main
from kwait.diagnose import diagnose
from kwait.kube import Kube
from kwait.status import FAILED, PROGRESSING, READY, evaluate, judgeable
from kwait.waiter import split_objects


def cond(ctype, status, reason, message="", observed=None):
    c = {"type": ctype, "status": status, "reason": reason, "message": message, "lastTransitionTime": "2026-12-07T10:00:00Z"}
    if observed is not None:
        c["observedGeneration"] = observed
    return c


def cr(api_version, kind, name, generation, conditions, status_extra=None, spec=None, ns="demo"):
    meta = {"name": name, "generation": generation}
    if ns:
        meta["namespace"] = ns
    status = {"conditions": conditions}
    status.update(status_extra or {})
    return {"apiVersion": api_version, "kind": kind, "metadata": meta, "spec": spec or {}, "status": status}


def cause_codes(obj):
    return [c.code for c in diagnose(Cluster(obj).kube(), obj, "demo")]


# ---- area 4: cert-manager

def test_area4_certificate_condition_older_than_generation_is_not_ready():
    """metav1.Condition.observedGeneration: a condition whose observedGeneration is below metadata.generation is out of
    date with respect to the current spec. cert-manager sets it on every Certificate condition.
    https://github.com/kubernetes/apimachinery/blob/master/pkg/apis/meta/v1/types.go
    https://cert-manager.io/docs/reference/api-docs/#cert-manager.io/v1.CertificateCondition
    A Certificate has no top-level status.observedGeneration, so the condition is the only generation signal.
    """
    cert = cr(
        "cert-manager.io/v1",
        "Certificate",
        "web-tls",
        3,
        [cond("Ready", "True", "Ready", "Certificate is up to date and has not expired", observed=2)],
        {"notAfter": "2027-03-01T00:00:00Z"},
        {"secretName": "web-tls", "dnsNames": ["web.example.com", "new.example.com"], "issuerRef": {"name": "ca"}},
    )
    assert evaluate(cert).state == PROGRESSING, "Ready=True was set for generation 2, the spec is at generation 3"


# ---- area 4: Crossplane

def crossplane(ready, synced):
    return cr(
        "ec2.aws.upbound.io/v1beta1",
        "VPC",
        "my-vpc",
        2,
        [ready, synced],
        {"observedGeneration": 2, "atProvider": {"id": "vpc-0123"}},
        {"forProvider": {"region": "us-west-1", "cidrBlock": "10.0.0.0/16"}},
        ns="",
    )


def test_area4_crossplane_ready_but_not_synced_is_not_ready():
    """Crossplane managed resource: Synced=False with reason ReconcileError means Crossplane could not reconcile the
    resource. Ready stays True from the earlier success, so the last spec change was not applied.
    https://docs.crossplane.io/latest/managed-resources/managed-resources/#conditions
    """
    vpc = crossplane(
        cond("Ready", "True", "Available"),
        cond("Synced", "False", "ReconcileError", "cannot update: UnauthorizedOperation: not allowed to modify the VPC"),
    )
    assert evaluate(vpc).state != READY


def test_area4_crossplane_reconcile_error_message_is_reported():
    """The ReconcileError message is on the Synced condition. The Ready condition only says Creating, so a cause that
    quotes only Ready hides the reason the resource does not get created.
    https://docs.crossplane.io/latest/managed-resources/managed-resources/#conditions
    """
    vpc = crossplane(
        cond("Ready", "False", "Creating"),
        cond("Synced", "False", "ReconcileError", "cannot create: UnauthorizedOperation: not allowed to create a VPC"),
    )
    text = " ".join(c.title + " " + c.evidence for c in diagnose(Cluster(vpc).kube(), vpc, "demo"))
    assert "UnauthorizedOperation" in text, f"the Synced error is not in the causes: {text!r}"


# ---- area 4: Flux

def flux_kustomization(generation, observed, conditions, suspend=False):
    return cr(
        "kustomize.toolkit.fluxcd.io/v1",
        "Kustomization",
        "apps",
        generation,
        conditions,
        {"observedGeneration": observed, "lastAppliedRevision": "main@sha1:abc"},
        {"interval": "10m", "path": "./apps", "prune": True, "sourceRef": {"kind": "GitRepository", "name": "repo"}, "suspend": suspend},
        ns="flux-system",
    )


def test_area4_flux_stalled_from_an_older_generation_is_not_a_failure():
    """kstatus checks status.observedGeneration against metadata.generation before it reads conditions: when they differ
    the controller has not seen the new spec, so the status is InProgress. A Stalled condition left from the previous
    generation says nothing about the new spec.
    https://github.com/kubernetes-sigs/cli-utils/blob/master/pkg/kstatus/README.md
    https://fluxcd.io/flux/components/kustomize/kustomizations/#kustomization-status
    """
    ks = flux_kustomization(
        4,
        3,
        [
            cond("Ready", "False", "BuildFailed", "kustomize build failed", observed=3),
            cond("Stalled", "True", "BuildFailed", "kustomize build failed", observed=3),
        ],
    )
    assert evaluate(ks).state == PROGRESSING, "the user pushed a fix (generation 4), the controller has not seen it"


def test_area4_flux_suspended_kustomization_is_explained():
    """spec.suspend true stops reconciliation, so the new generation is never observed. kwait waits to the timeout with
    no cause.
    https://fluxcd.io/flux/components/kustomize/kustomizations/#suspend
    """
    ks = flux_kustomization(4, 3, [cond("Ready", "True", "ReconciliationSucceeded", observed=3)], suspend=True)
    assert evaluate(ks).state == PROGRESSING
    codes = cause_codes(ks)
    assert codes, "no cause reported for a suspended Kustomization whose new spec is never reconciled"


def test_area4_flux_helmrelease_ready_holds():
    hr = cr(
        "helm.toolkit.fluxcd.io/v2",
        "HelmRelease",
        "podinfo",
        2,
        [cond("Ready", "True", "UpgradeSucceeded", observed=2), cond("Released", "True", "UpgradeSucceeded", observed=2)],
        {"observedGeneration": 2},
    )
    assert evaluate(hr).state == READY


def test_area4_flux_helmrelease_retries_exceeded_fails_holds():
    hr = cr(
        "helm.toolkit.fluxcd.io/v2",
        "HelmRelease",
        "podinfo",
        2,
        [cond("Ready", "False", "RetriesExceeded", observed=2), cond("Stalled", "True", "RetriesExceeded", observed=2)],
        {"observedGeneration": 2},
    )
    assert evaluate(hr).state == FAILED


# ---- area 4: Argo Rollouts

def rollout(generation, observed, phase, conditions):
    """status.observedGeneration is a string in the Rollout API. status.phase is the controller's verdict and is only
    valid when observedGeneration equals metadata.generation.
    https://github.com/argoproj/argo-rollouts/blob/master/pkg/apis/rollouts/v1alpha1/types.go
    """
    return cr(
        "argoproj.io/v1alpha1",
        "Rollout",
        "web",
        generation,
        conditions,
        {"observedGeneration": observed, "phase": phase, "replicas": 3, "availableReplicas": 3, "readyReplicas": 3},
        {"replicas": 3, "strategy": {"canary": {"steps": [{"setWeight": 20}, {"pause": {}}]}}},
    )


def test_area4_rollout_paused_at_a_canary_step_is_not_ready():
    """Phase Paused: "not yet healthy and will not make progress until unpaused". The Available condition stays True
    because the stable ReplicaSet serves traffic.
    https://github.com/argoproj/argo-rollouts/blob/master/pkg/apis/rollouts/v1alpha1/types.go (RolloutPhasePaused)
    """
    ro = rollout(
        3,
        "3",
        "Paused",
        [cond("Available", "True", "AvailableReason"), cond("Paused", "True", "CanaryPauseStep"), cond("Progressing", "True", "RolloutPaused")],
    )
    assert evaluate(ro).state == PROGRESSING


def test_area4_rollout_degraded_is_a_failure():
    """Phase Degraded: pod unavailability or misconfiguration. The Progressing condition has reason
    ProgressDeadlineExceeded. Available can still be True.
    https://github.com/argoproj/argo-rollouts/blob/master/pkg/apis/rollouts/v1alpha1/types.go (RolloutPhaseDegraded)
    """
    ro = rollout(
        3,
        "3",
        "Degraded",
        [cond("Available", "True", "AvailableReason"), cond("Progressing", "False", "ProgressDeadlineExceeded", "ReplicaSet web-7d9 has timed out progressing")],
    )
    assert evaluate(ro).state == FAILED


def test_area4_rollout_string_observed_generation_older_than_generation_is_not_ready():
    """status.observedGeneration of a Rollout is a string. "2" against metadata.generation 3 means the controller has
    not seen the new spec. A numeric-only comparison ignores it.
    https://github.com/argoproj/argo-rollouts/blob/master/pkg/apis/rollouts/v1alpha1/types.go (ObservedGeneration)
    """
    ro = rollout(3, "2", "Healthy", [cond("Available", "True", "AvailableReason")])
    assert evaluate(ro).state == PROGRESSING


# ---- area 4: other API groups that reuse a built-in kind name

def test_area4_volcano_job_is_not_judged_by_the_batch_job_rule():
    """A resource is identified by group and kind. batch.volcano.sh Job is not batch/v1 Job and has no Complete
    condition: it reports status.state.phase. kwait already adds the group to the kubectl argument for it, but
    evaluate() picks the batch/v1 rule from the kind alone, so a completed Volcano Job stays progressing to the timeout.
    https://kubernetes.io/docs/reference/using-api/api-concepts/#resource-uris
    https://volcano.sh/en/docs/vcjob/
    """
    vj = {
        "apiVersion": "batch.volcano.sh/v1alpha1",
        "kind": "Job",
        "metadata": {"name": "train", "namespace": "demo", "generation": 1},
        "spec": {"minAvailable": 1, "schedulerName": "volcano", "tasks": [{"name": "worker", "replicas": 1}]},
        "status": {"state": {"phase": "Completed"}, "succeeded": 1, "minAvailable": 1},
    }
    assert not judgeable(vj) or evaluate(vj).state == READY


# ---- area 5: --file

def manifest_runner(files, targets=None):
    """Fake kubectl for --file. files maps a path to the list of live objects `kubectl get -f PATH -o json` returns.
    The argv of every call is kept in .argvs. A call that passes -n with a file whose objects name another namespace
    gets the error real kubectl gives: builder.RequireNamespace in k8s.io/cli-runtime/pkg/resource/builder.go.
    """
    targets = targets or {}
    seen = []

    def run(argv):
        if argv[1:3] == ["config", "current-context"]:
            return 0, "kind-test\n", ""
        seen.append(argv)
        if "-f" in argv:
            path = argv[argv.index("-f") + 1]
            items = files[path]
            if "-n" in argv:
                ns = argv[argv.index("-n") + 1]
                for o in items:
                    other = (o.get("metadata") or {}).get("namespace")
                    if other and other != ns:
                        return (
                            1,
                            "",
                            f'error: the namespace from the provided object "{other}" does not match the namespace "{ns}". '
                            f"You must pass '--namespace={other}' to perform this operation.",
                        )
            body = items[0] if len(items) == 1 else {"apiVersion": "v1", "kind": "List", "items": items}
            return 0, json.dumps(body), ""
        spec = argv[argv.index("get") + 1]
        ns = argv[argv.index("-n") + 1] if "-n" in argv else ""
        obj = targets.get((spec, ns))
        if obj is None:
            return 1, "", "Error from server (NotFound): not found"
        return 0, json.dumps(obj), ""

    run.argvs = seen
    return run


def ready_deploy(name, ns):
    return {
        "apiVersion": "apps/v1",
        "kind": "Deployment",
        "metadata": {"name": name, "namespace": ns, "generation": 1},
        "spec": {"replicas": 1},
        "status": {"observedGeneration": 1, "replicas": 1, "updatedReplicas": 1, "availableReplicas": 1, "readyReplicas": 1},
    }


FAST = ["--timeout", "5", "--interval", "1", "--settle", "0"]


def test_area5_file_with_another_namespace_is_read_without_the_default_namespace():
    """`kubectl get -f FILE -n NS` with an explicit -n requires every namespaced object in the file to be in NS
    (RequireNamespace in cli-runtime visitor.go). kwait has -n default as its default and always passes it, so a
    manifest or kustomize output that names its own namespace fails with exit 3 unless the user repeats that namespace
    with -n. Without -n, kubectl reads each object in its own namespace.
    https://github.com/kubernetes/cli-runtime/blob/master/pkg/resource/visitor.go
    https://github.com/kubernetes/kubectl/blob/master/pkg/cmd/get/get.go (FilenameParam(o.ExplicitNamespace, ...))
    """
    objs = [ready_deploy("web", "prod")]
    run = manifest_runner({"app.yaml": objs}, {("Deployment/web", "prod"): objs[0]})
    code = main(["--file", "app.yaml", *FAST], kube=Kube(runner=run))
    assert code == 0, "kwait --file on a manifest in namespace prod exits with the namespace mismatch error"


def test_area5_kustomize_output_in_several_namespaces_is_read_without_the_default_namespace():
    objs = [ready_deploy("api", "team-a"), ready_deploy("worker", "team-b")]
    run = manifest_runner(
        {"out.yaml": objs},
        {("Deployment/api", "team-a"): objs[0], ("Deployment/worker", "team-b"): objs[1]},
    )
    code = main(["--file", "out.yaml", *FAST], kube=Kube(runner=run))
    assert code == 0


def test_area5_file_with_matching_explicit_namespace_holds():
    objs = [ready_deploy("web", "prod")]
    run = manifest_runner({"app.yaml": objs}, {("Deployment/web", "prod"): objs[0]})
    assert main(["--file", "app.yaml", "-n", "prod", *FAST], kube=Kube(runner=run)) == 0


def test_area5_each_object_is_read_in_its_own_namespace_holds():
    objs = [ready_deploy("web", "team-a"), ready_deploy("web", "team-b")]
    targets, skipped = split_objects(objs, [], "default")
    assert [(t.spec, t.namespace) for t in targets] == [("Deployment/web", "team-a"), ("Deployment/web", "team-b")]
    assert skipped == []


def test_area5_v1_list_and_single_object_are_both_read_holds():
    obj = ready_deploy("web", "demo")
    listing = {"apiVersion": "v1", "kind": "List", "items": [obj, ready_deploy("db", "demo")]}
    kube_list = Kube(runner=lambda argv: (0, json.dumps(listing), ""))
    kube_one = Kube(runner=lambda argv: (0, json.dumps(obj), ""))
    assert [o["metadata"]["name"] for o in kube_list.get_file("f.yaml", "demo")[0]] == ["web", "db"]
    assert [o["metadata"]["name"] for o in kube_one.get_file("f.yaml", "demo")[0]] == ["web"]


def test_area5_cluster_scoped_custom_resource_is_waited_for_holds():
    """A cluster-scoped resource has no metadata.namespace. kwait passes the default namespace to kubectl, which
    ignores it for a cluster-scoped kind, and the object is judged by its Ready condition."""
    issuer = cr("cert-manager.io/v1", "ClusterIssuer", "ca", 1, [cond("Ready", "True", "KeyPairVerified", observed=1)], ns="")
    targets, skipped = split_objects([issuer], [], "default")
    assert [t.spec for t in targets] == ["ClusterIssuer.v1.cert-manager.io/ca"]
    assert skipped == []
