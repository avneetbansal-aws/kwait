"""Waiting for several resources: --file with a manifest and --helm with a release."""

import json
import os

import pytest
from builders import NS, Cluster, custom_resource, deployment, waiting_pod

from kwait import cli
from kwait.kube import Kube, KubectlError
from kwait.waiter import SEVERITY

FAST = ["-n", NS, "--settle", "0", "--interval", "0.05", "--timeout", "0.4"]


def job(name="migrate", complete=True, failed=False):
    conds = []
    if complete:
        conds.append({"type": "Complete", "status": "True"})
    if failed:
        conds.append({"type": "Failed", "status": "True", "reason": "BackoffLimitExceeded"})
    return {
        "apiVersion": "batch/v1",
        "kind": "Job",
        "metadata": {"name": name, "namespace": NS},
        "spec": {"completions": 1},
        "status": {"conditions": conds},
    }


def plain(kind, name, api="v1"):
    return {"apiVersion": api, "kind": kind, "metadata": {"name": name, "namespace": NS}}


def broken(name="api"):
    return deployment(name, available=0, updated=3)


class Multi(Cluster):
    """A fake kubectl and helm for several resources.

    `objects` maps "kind/name" to the object kubectl returns for that name. `file_objects` is what `get -f` returns
    for a manifest, `file_missing` the kind/name pairs it reports as NotFound.
    """

    def __init__(self, objects, file_objects=None, file_missing=(), manifest="", pods=(), **kw):
        super().__init__(None, pods=pods, **kw)
        self.objects = objects
        self.file_objects = list(objects.values()) if file_objects is None else file_objects
        self.file_missing = list(file_missing)
        self.manifest = manifest
        self.helm_calls = []
        self.manifest_files = []

    def runner(self, argv):
        if argv[0] == "helm":
            self.helm_calls.append(argv)
            if argv[3] == "ghost":
                return 1, "", "Error: release: not found"
            return 0, self.manifest, ""
        if "-f" in argv:
            self.argvs.append(argv)
            path = argv[argv.index("-f") + 1]
            if os.path.exists(path):
                with open(path, encoding="utf-8") as f:
                    self.manifest_files.append(f.read())
            if not self.file_objects and not self.file_missing:
                return 1, "", "error: no objects passed to get"
            err = "".join(
                f'Error from server (NotFound): {m.split("/")[0]}s "{m.split("/")[1]}" not found\n'
                for m in self.file_missing
            )
            body = {"apiVersion": "v1", "kind": "List", "items": self.file_objects}
            if "--ignore-not-found" in argv:
                return 0, json.dumps(body), ""
            if err:  # kubectl prints none of the existing objects when one is missing
                return 1, "", err
            return (1 if err else 0), json.dumps(body), err
        first = argv[argv.index("get") + 1] if "get" in argv else ""
        if "/" in first and first.split("/")[0].lower() != "missing":
            self.argvs.append(argv)
            obj = self.objects.get(first)
            if obj is None:
                return 1, "", f'Error from server (NotFound): "{first}" not found'
            return 0, json.dumps(obj), ""
        return super().runner(argv)


def run_cli(capsys, cluster, *args):
    context = args[args.index("--context") + 1] if "--context" in args else None
    code = cli.main(list(args), kube=Kube(context=context, runner=cluster.runner))
    out = capsys.readouterr()
    return code, out.out, out.err


def test_all_ready_exits_zero_and_json_lists_every_resource(capsys):
    cluster = Multi({"Deployment/web": deployment("web"), "Job/migrate": job()})
    code, out, err = run_cli(capsys, cluster, "--file", "app.yaml", *FAST, "--json")
    data = json.loads(out)
    assert code == 0
    assert data["outcome"] == "ready" and data["exit_code"] == 0
    assert [r["name"] for r in data["resources"]] == ["web", "migrate"]
    assert all(r["outcome"] == "ready" for r in data["resources"])
    assert data["skipped"] == []
    assert data["summary"] == "2 resources ready"
    assert "deployment/web" in err and "job/migrate" in err  # one progress line per resource, on stderr


def test_one_failing_resource_sets_exit_one_and_prints_its_cause(capsys):
    pods = [waiting_pod("api-1", "ImagePullBackOff", "not found", image="api:nope")]
    cluster = Multi({"Deployment/web": deployment("web"), "Deployment/api": broken()}, pods=pods)
    code, out, err = run_cli(capsys, cluster, "--file", "app.yaml", *FAST, "--fail-fast")
    assert code == 1
    assert "Failed: 1 of 2 resources ready; not ready: deployment/api." in out
    assert "ready    deployment/web" in out
    assert "failed   deployment/api" in out
    assert "deployment/api:\n  Most likely cause: " in out
    assert "api:nope" in out


def test_timeout_for_one_resource_sets_exit_two(capsys):
    pods = [waiting_pod("api-1", "ImagePullBackOff", "not found", image="api:nope")]
    cluster = Multi({"Deployment/web": deployment("web"), "Deployment/api": broken()}, pods=pods)
    code, out, _ = run_cli(capsys, cluster, "--file", "app.yaml", *FAST, "--json")
    data = json.loads(out)
    assert code == 2 and data["outcome"] == "timeout"
    by = {r["name"]: r for r in data["resources"]}
    assert by["web"]["outcome"] == "ready" and by["web"]["exit_code"] == 0
    assert by["api"]["outcome"] == "timeout"
    assert by["api"]["causes"][0]["code"] == "image-pull"


def test_failed_outranks_timeout(capsys):
    cluster = Multi({"Deployment/slow": broken("slow"), "Job/migrate": job(complete=False, failed=True)})
    code, out, _ = run_cli(capsys, cluster, "--file", "app.yaml", *FAST, "--json")
    data = json.loads(out)
    assert code == 1 and data["outcome"] == "failed"
    assert {r["name"]: r["outcome"] for r in data["resources"]} == {"slow": "timeout", "migrate": "failed"}


def test_severity_order_is_ready_timeout_failed_error():
    assert SEVERITY["ready"] < SEVERITY["timeout"] < SEVERITY["failed"] < SEVERITY["error"]


def test_resource_that_does_not_exist_yet_is_an_error_and_the_others_still_finish(capsys):
    cluster = Multi({"Deployment/web": deployment("web")}, file_missing=["Deployment/later"])
    code, out, _ = run_cli(capsys, cluster, "--file", "app.yaml", *FAST, "--json")
    data = json.loads(out)
    assert code == 3 and data["outcome"] == "error"
    by = {r["name"]: r for r in data["resources"]}
    assert by["web"]["outcome"] == "ready"
    assert by["later"]["outcome"] == "error" and "not found" in by["later"]["summary"]


def test_empty_file_exits_three_with_a_message(capsys):
    cluster = Multi({})
    code, out, err = run_cli(capsys, cluster, "--file", "empty.yaml", *FAST)
    assert code == 3
    assert "no resource that kwait can wait for was found" in err


def test_empty_file_json_has_an_empty_resources_list(capsys):
    code, out, _ = run_cli(capsys, Multi({}), "--file", "empty.yaml", *FAST, "--json")
    data = json.loads(out)
    assert code == 3 and data["outcome"] == "error" and data["resources"] == []


def test_kinds_without_a_readiness_rule_are_listed_and_skipped(capsys):
    objs = {
        "Deployment/web": deployment("web"),
        "Service/web": plain("Service", "web"),
        "ConfigMap/cfg": plain("ConfigMap", "cfg"),
        "CronJob/nightly": plain("CronJob", "nightly", "batch/v1"),
    }
    cluster = Multi(objs)
    code, out, err = run_cli(capsys, cluster, "--file", "app.yaml", *FAST, "--json")
    data = json.loads(out)
    assert code == 0
    assert data["skipped"] == ["Service/web", "ConfigMap/cfg", "CronJob/nightly"]
    assert [r["name"] for r in data["resources"]] == ["web"]
    assert "Skipped, kwait has no readiness rule for: Service/web, ConfigMap/cfg, CronJob/nightly" in err


def test_a_file_with_only_skipped_kinds_exits_three(capsys):
    cluster = Multi({"Service/web": plain("Service", "web")})
    code, _, err = run_cli(capsys, cluster, "--file", "app.yaml", *FAST)
    assert code == 3 and "skipped: Service/web" in err


def test_custom_resource_is_judged_and_asked_for_by_version_and_group(capsys):
    cluster = Multi({"Database.v1.example.io/db": custom_resource("True")})
    code, out, _ = run_cli(capsys, cluster, "--file", "app.yaml", *FAST, "--json")
    assert code == 0 and json.loads(out)["resources"][0]["summary"] == "Ready=True"
    assert any("Database.v1.example.io/db" in argv for argv in cluster.argvs)


def test_custom_resource_that_is_not_ready_times_out(capsys):
    cr = custom_resource("False", reason="IssuerMissing")
    code, out, _ = run_cli(capsys, Multi({"Database.v1.example.io/db": cr}), "--file", "a.yaml", *FAST, "--json")
    assert code == 2 and json.loads(out)["resources"][0]["outcome"] == "timeout"


def monitor(status):
    obj = plain("ServiceMonitor", "web", "monitoring.coreos.com/v1")
    if status is not None:
        obj["status"] = status
    return obj


@pytest.mark.parametrize(
    "status", [None, {}, {"conditions": []}, {"conditions": [{"type": "Reconciled", "status": "True"}]}]
)
def test_custom_resource_without_a_ready_or_available_condition_is_skipped(capsys, status):
    cluster = Multi(
        {"Deployment/web": deployment("web"), "ServiceMonitor.v1.monitoring.coreos.com/web": monitor(status)}
    )
    code, out, err = run_cli(capsys, cluster, "--file", "app.yaml", *FAST, "--json")
    data = json.loads(out)
    assert code == 0
    assert data["skipped"] == ["ServiceMonitor/web"]
    assert [r["name"] for r in data["resources"]] == ["web"]
    assert "ServiceMonitor/web" in err


def test_text_output_has_one_line_per_resource_and_the_overall_line(capsys):
    cluster = Multi({"Deployment/web": deployment("web"), "Job/migrate": job()})
    code, out, _ = run_cli(capsys, cluster, "--file", "app.yaml", *FAST)
    lines = out.splitlines()
    assert code == 0
    assert lines[0] == "Context: kind-test"
    assert any(line.startswith("Ready after ") and line.endswith(": 2 resources ready.") for line in lines)
    assert sum("deployment/web" in line and line.startswith("  ready") for line in lines) == 1
    assert sum("job/migrate" in line and line.startswith("  ready") for line in lines) == 1


def test_single_resource_json_shape_is_unchanged(capsys):
    code, out, _ = run_cli(capsys, Cluster(deployment()), "deployment/web", "-n", NS, "--settle", "0", "--json")
    data = json.loads(out)
    assert code == 0
    assert "resources" not in data and data["kind"] == "Deployment" and data["name"] == "web"


def test_file_uses_only_kubectl_get_with_namespace_and_context(capsys):
    cluster = Multi({"Deployment/web": deployment("web")})
    run_cli(capsys, cluster, "--file", "app.yaml", *FAST, "--context", "prod")
    assert cluster.argvs
    for argv in cluster.argvs:
        assert argv[:3] == ["kubectl", "--context", "prod"]
        assert "-n" in argv and "get" in argv
        assert not {"apply", "delete", "patch", "edit", "scale", "create"} & set(argv)
    first = cluster.argvs[0]
    assert first[first.index("get") + 1 :][:2] == ["-f", "app.yaml"]


def test_helm_release_reads_the_manifest_and_waits_for_its_workloads(capsys):
    manifest = "kind: Deployment\nmetadata: {name: web}\n"
    cluster = Multi({"Deployment/web": deployment("web"), "Service/web": plain("Service", "web")}, manifest=manifest)
    code, out, _ = run_cli(capsys, cluster, "--helm", "web", *FAST, "--context", "prod", "--json")
    data = json.loads(out)
    assert code == 0 and data["skipped"] == ["Service/web"]
    assert cluster.helm_calls == [["helm", "get", "manifest", "web", "--namespace", NS, "--kube-context", "prod"]]
    assert cluster.manifest_files == [manifest]
    used = cluster.argvs[0][cluster.argvs[0].index("-f") + 1]
    assert not os.path.exists(used)  # the temporary copy of the manifest is removed


def test_helm_release_with_a_failing_workload(capsys):
    pods = [waiting_pod("api-1", "ImagePullBackOff", "not found", image="api:nope")]
    cluster = Multi({"Deployment/api": broken()}, manifest="kind: Deployment\n", pods=pods)
    code, out, _ = run_cli(capsys, cluster, "--helm", "web", *FAST, "--json")
    data = json.loads(out)
    assert code == 2
    assert data["resources"][0]["causes"][0]["code"] == "image-pull"


def test_helm_release_that_does_not_exist_exits_three(capsys):
    code, out, err = run_cli(capsys, Multi({}), "--helm", "ghost", *FAST)
    assert code == 3 and "not found" in err


def test_helm_without_helm_installed_is_a_clear_error(capsys):
    def runner(argv):
        raise KubectlError(f"{argv[0]} was not found on PATH")

    code = cli.main(["--helm", "web", *FAST], kube=Kube(runner=runner))
    assert code == 3 and "helm was not found on PATH" in capsys.readouterr().err


@pytest.mark.parametrize(
    "argv",
    [
        ["deployment/web", "--file", "a.yaml"],
        ["--file", "a.yaml", "--helm", "web"],
        ["--file", "a.yaml", "--llm-url", "http://127.0.0.1:8000"],
        ["--helm", "web", "--llm-service", "svc/llm:8000"],
    ],
)
def test_file_and_helm_cannot_be_combined_with_other_targets(capsys, argv):
    code = cli.main(argv, kube=Multi({}).kube())
    assert code == 3 and "cannot be combined" in capsys.readouterr().err


def test_a_target_is_still_required():
    with pytest.raises(SystemExit) as exc:
        cli.main(["-n", NS])
    assert exc.value.code == 3


@pytest.mark.parametrize("argv", [["--file=-x"], ["--helm=-x"]])
def test_values_that_start_with_a_dash_are_refused(capsys, argv):
    assert cli.main(argv, kube=Multi({}).kube()) == 3
    assert "starts with a dash" in capsys.readouterr().err


def test_get_file_parses_a_single_object_and_not_found_lines():
    def runner(argv):
        if "--ignore-not-found" in argv:
            return 0, json.dumps(deployment("web")), ""
        return 1, "", 'Error from server (NotFound): deployments.apps "gone" not found\n'

    objects, missing = Kube(runner=runner).get_file("a.yaml", NS)
    assert [o["metadata"]["name"] for o in objects] == ["web"]
    assert missing == ["deployments.apps/gone"]


def test_get_file_keeps_objects_kubectl_does_print_next_to_a_not_found_error():
    def runner(argv):
        assert "--ignore-not-found" not in argv
        return 1, json.dumps(deployment("web")), 'Error from server (NotFound): deployments.apps "gone" not found\n'

    objects, missing = Kube(runner=runner).get_file("a.yaml", NS)
    assert [o["metadata"]["name"] for o in objects] == ["web"] and missing == ["deployments.apps/gone"]


def test_get_file_raises_on_other_errors():
    def runner(argv):
        return 1, "", 'error: resource mapping not found for name: "x" from "a.yaml": no matches for kind "Foo"'

    with pytest.raises(KubectlError, match="no matches for kind"):
        Kube(runner=runner).get_file("a.yaml", NS)
