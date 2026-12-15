"""#45: --helm reads each object in the namespace its own manifest names, and --file reports the same real namespaces."""

import json

from builders import deployment

from kwait import cli
from kwait.kube import Kube
from kwait.waiter import EXIT_ERROR, parse_manifest

FAST = ["--timeout", "5", "--interval", "1", "--settle", "0", "--json"]

CHART = """---
# Source: chart/templates/ns.yaml
apiVersion: v1
kind: Namespace
metadata:
  name: other
---
apiVersion: cert-manager.io/v1
kind: ClusterIssuer
metadata:
  name: issuer
---
apiVersion: apps/v1
kind: Deployment
metadata:
  name: web
  labels:
    app: web
spec:
  replicas: 1
---
apiVersion: apps/v1
kind: Deployment
metadata:
  name: api
  namespace: other
spec:
  replicas: 1
---
apiVersion: apps/v1
kind: Deployment
metadata:
  name: worker
  namespace: "third"
spec:
  replicas: 1
"""


def live(kind, name, ns):
    if kind == "ClusterIssuer":  # cluster-scoped, and kwait can judge it because its status has a Ready condition
        return {
            "apiVersion": "cert-manager.io/v1",
            "kind": "ClusterIssuer",
            "metadata": {"name": name},
            "status": {"conditions": [{"type": "Ready", "status": "True"}]},
        }
    if kind == "Namespace":  # cluster-scoped and has no rule in a manifest, so kwait skips it
        return {"apiVersion": "v1", "kind": "Namespace", "metadata": {"name": name}, "status": {"phase": "Active"}}
    obj = deployment(name)
    obj["metadata"]["namespace"] = ns
    return obj


class Chart:
    """A fake helm and kubectl. `get -f` fails like kubectl when -n differs from the namespace an object names, and
    puts an object that names none in the -n namespace, or in `default` without -n."""

    def __init__(self, manifest=CHART, absent=()):
        self.manifest, self.absent = manifest, set(absent)
        self.helm, self.gets, self.get_f, self.seen = [], [], [], {}

    def runner(self, argv):
        if argv[1:3] == ["config", "current-context"]:
            return 0, "kind-test\n", ""
        if argv[0] == "helm":
            self.helm.append(argv)
            return 0, self.manifest, ""
        n = argv[argv.index("-n") + 1] if "-n" in argv else ""
        if "-f" in argv:
            text = open(argv[argv.index("-f") + 1], encoding="utf-8").read()
            self.get_f.append((n, [d.name for d in parse_manifest(text)]))
            items, errors = [], ""
            for d in parse_manifest(text):
                if d.namespace and n and d.namespace != n:
                    return (
                        1,
                        "",
                        f'error: the namespace from the provided object "{d.namespace}" does not match the namespace "{n}".',
                    )
                if d.name in self.absent:
                    errors += f'Error from server (NotFound): {d.kind.lower()}s "{d.name}" not found\n'
                    continue
                self.seen[d.name] = live(d.kind, d.name, d.namespace or n or "default")
                items.append(self.seen[d.name])
            if errors and "--ignore-not-found" not in argv:
                return 1, "", errors
            return 0, json.dumps({"apiVersion": "v1", "kind": "List", "items": items}), ""
        self.gets.append((argv[argv.index("get") + 1], n))
        obj = self.seen.get(argv[argv.index("get") + 1].partition("/")[2])
        if obj is None or n != obj["metadata"].get("namespace", ""):
            return 1, "", "Error from server (NotFound): not found"
        return 0, json.dumps(obj), ""


def run(capsys, chart, *args):
    code = cli.main([*args, *FAST], kube=Kube(runner=chart.runner))
    return code, capsys.readouterr().out


def test_parse_manifest_reads_kind_name_and_namespace():
    docs = parse_manifest(CHART)
    assert [(d.kind, d.name, d.namespace) for d in docs] == [
        ("Namespace", "other", ""),
        ("ClusterIssuer", "issuer", ""),
        ("Deployment", "web", ""),
        ("Deployment", "api", "other"),
        ("Deployment", "worker", "third"),
    ]


def test_parse_manifest_ignores_namespace_in_nested_blocks():
    text = "kind: Deployment\nmetadata:\n  name: a\nspec:\n  template:\n    metadata:\n      namespace: x\n"
    assert parse_manifest(text)[0].namespace == ""


def test_helm_with_objects_in_two_namespaces_and_one_without(capsys):
    chart = Chart()
    code, out = run(capsys, chart, "--helm", "app", "-n", "rel")
    data = json.loads(out)
    assert code == 0, out
    assert {r["name"]: r["namespace"] for r in data["resources"]} == {
        "issuer": "",  # cluster-scoped
        "web": "rel",
        "api": "other",
        "worker": "third",
    }
    # -n goes only with the objects that name no namespace; the helm command keeps the release namespace
    assert sorted(chart.get_f, key=lambda c: c[0]) == [("", ["api", "worker"]), ("rel", ["other", "issuer", "web"])]
    assert chart.helm[0][:5] == ["helm", "get", "manifest", "app", "--namespace"] and chart.helm[0][5] == "rel"
    assert ("Deployment/web", "rel") in chart.gets and ("Deployment/api", "other") in chart.gets
    assert ("ClusterIssuer.v1.cert-manager.io/issuer", "") in chart.gets


def test_helm_progress_lines_name_the_real_namespace(capsys):
    chart = Chart()
    cli.main(["--helm", "app", "-n", "rel", *FAST], kube=Kube(runner=chart.runner))
    err = capsys.readouterr().err
    assert "deployment/api" in err and "deployment/worker" in err


def test_helm_without_namespace_flag_uses_default_for_the_release(capsys):
    chart = Chart()
    code, out = run(capsys, chart, "--helm", "app")
    assert code == 0
    assert chart.helm[0][5] == "default"
    assert {r["name"]: r["namespace"] for r in json.loads(out)["resources"]}["web"] == "default"


def test_helm_object_that_is_not_found_keeps_the_namespace_its_manifest_names(capsys):
    chart = Chart(absent={"api", "other"})
    code, out = run(capsys, chart, "--helm", "app", "-n", "rel")
    by = {r["name"]: r for r in json.loads(out)["resources"]}
    assert code == EXIT_ERROR
    assert by["api"]["namespace"] == "other" and by["api"]["outcome"] == "error"
    assert by["other"]["namespace"] == "" and by["other"]["outcome"] == "error"  # a Namespace object has no namespace


def test_helm_with_every_object_in_one_namespace_reads_with_that_namespace(capsys):
    manifest = CHART.replace(
        "kind: Deployment\nmetadata:\n  name: web", "kind: Deployment\nmetadata:\n  name: web\n  namespace: rel"
    )
    chart = Chart(manifest)
    code, _ = run(capsys, chart, "--helm", "app", "-n", "rel")
    assert code == 0


def test_file_reports_the_namespace_of_each_object_and_none_for_cluster_scoped(capsys, tmp_path):
    path = tmp_path / "app.yaml"
    path.write_text(CHART, encoding="utf-8")
    chart = Chart()
    code, out = run(capsys, chart, "--file", str(path))
    by = {r["name"]: r["namespace"] for r in json.loads(out)["resources"]}
    assert code == 0
    assert by == {"issuer": "", "api": "other", "worker": "third", "web": "default"}
