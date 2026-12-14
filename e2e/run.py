"""Run every scenario against the cluster in the current kubectl context and record real results.

Usage: python e2e/run.py --out docs/e2e/k8s-v1.32 [--only id1,id2]
Needs kubectl and a disposable cluster. Each scenario uses its own namespace and cleans up.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess  # nosec B404 # developer harness that drives kubectl
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from scenarios import SCENARIOS as DEFAULT_SCENARIOS  # noqa: E402

SHIM = """#!/bin/sh
printf '%s\\n' "$*" >> "$KW_SHIM_LOG"
exec "$KW_REAL_KUBECTL" "$@"
"""
RSS_WRAPPER = (
    "import resource, subprocess, sys\n"
    "p = subprocess.run(sys.argv[1:])\n"
    "sys.stderr.write('KWAIT_MAXRSS_KB=%d\\n' % resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss)\n"
    "sys.exit(p.returncode)\n"
)


def sh(cmd, input_text=None, env=None):
    return subprocess.run(cmd, shell=isinstance(cmd, str), input=input_text, capture_output=True, text=True, env=env)  # nosec B602 B603 # commands are fixed scenario text and generated namespaces; developer-only harness


def kubectl_versions():
    out = sh("kubectl version -o json").stdout
    try:
        data = json.loads(out)
        return {"client": data["clientVersion"]["gitVersion"], "server": data["serverVersion"]["gitVersion"]}
    except Exception:
        return {"client": "unknown", "server": "unknown"}


def limited_kubeconfig(ns, rules):
    """Create a ServiceAccount that can only do `rules` in `ns` and return the path of a kubeconfig that uses it."""
    objs = [
        {"apiVersion": "v1", "kind": "ServiceAccount", "metadata": {"name": "viewer", "namespace": ns}},
        {
            "apiVersion": "rbac.authorization.k8s.io/v1",
            "kind": "Role",
            "metadata": {"name": "viewer", "namespace": ns},
            "rules": rules,
        },
        {
            "apiVersion": "rbac.authorization.k8s.io/v1",
            "kind": "RoleBinding",
            "metadata": {"name": "viewer", "namespace": ns},
            "roleRef": {"apiGroup": "rbac.authorization.k8s.io", "kind": "Role", "name": "viewer"},
            "subjects": [{"kind": "ServiceAccount", "name": "viewer", "namespace": ns}],
        },
    ]
    sh(f"kubectl -n {ns} apply -f -", input_text=json.dumps({"apiVersion": "v1", "kind": "List", "items": objs}))
    token = sh(f"kubectl -n {ns} create token viewer --duration=30m").stdout.strip()
    cfg = json.loads(sh("kubectl config view --raw --minify -o json").stdout)
    cluster = cfg["clusters"][0]["cluster"]
    conf = {
        "apiVersion": "v1",
        "kind": "Config",
        "current-context": "limited",
        "clusters": [{"name": "c", "cluster": cluster}],
        "users": [{"name": "u", "user": {"token": token}}],
        "contexts": [{"name": "limited", "context": {"cluster": "c", "user": "u"}}],
    }
    handle, path = tempfile.mkstemp(suffix=".kubeconfig")
    with os.fdopen(handle, "w") as f:
        json.dump(conf, f)
    time.sleep(3)
    return path


def top_causes(data):
    """Causes of a result. With several resources, those of the resources that have the overall outcome."""
    if "resources" in data:
        worst = [r for r in data["resources"] if r.get("outcome") == data.get("outcome")]
        return [c for r in worst for c in r.get("causes") or []]
    return data.get("causes") or []


def crd_present(name):
    return sh(f"kubectl get crd {name}").returncode == 0


def run_scenario(sc, out_dir, attempt=1):
    # Each repeat gets its own namespace, because deleting the previous one finishes in the background.
    ns = "kw-" + sc["id"] + ("" if attempt == 1 else f"-r{attempt}")
    steps = []
    files = []
    try:
        if sc["manifest"]:
            sh(f"kubectl create namespace {ns}")
            for _ in range(20):
                if sh(f"kubectl -n {ns} get serviceaccount default").returncode == 0:
                    break
                time.sleep(1)
            for cmd in sc.get("pre", []):
                steps.append(sh(cmd.replace("{ns}", ns)))
            applied = sh(f"kubectl -n {ns} apply -f -", input_text=sc["manifest"].replace("{ns}", ns))
            if applied.returncode != 0:
                return {"error": "apply failed: " + applied.stderr.strip()}
            time.sleep(sc.get("settle", 0))
            if sc.get("manifest_late"):
                late = sh(f"kubectl -n {ns} apply -f -", input_text=sc["manifest_late"].replace("{ns}", ns))
                if late.returncode != 0:
                    return {"error": "apply failed: " + late.stderr.strip()}
        env = dict(os.environ)
        env.update(sc.get("env", {}))
        if sc.get("rbac_rules"):
            env["KUBECONFIG"] = limited_kubeconfig(ns, sc["rbac_rules"])
        target = [sc["resource"]]
        if sc.get("file"):
            handle, file_path = tempfile.mkstemp(suffix=".yaml", prefix="kwait-e2e-")
            with os.fdopen(handle, "w", encoding="utf-8") as f:
                f.write(sc.get("file_manifest", sc["manifest"]).replace("{ns}", ns))
            files.append(file_path)
            target = ["--file", file_path]
        cmd = [
            sys.executable,
            "-m",
            "kwait",
            *target,
            "-n",
            ns,
            "--json",
            "--timeout",
            str(sc["timeout"]),
            "--interval",
            "2",
            "--stall",
            "10",
            *sc.get("args", []),
        ]
        shim_dir = shim_log = None
        if sc.get("metrics"):
            shim_dir = Path(tempfile.mkdtemp(prefix="kwait-shim-"))
            shim_log = shim_dir / "calls.log"
            shim_log.touch()
            shim = shim_dir / "kubectl"
            shim.write_text(SHIM, encoding="utf-8")
            shim.chmod(0o755)
            env["KW_SHIM_LOG"] = str(shim_log)
            env["KW_REAL_KUBECTL"] = shutil.which("kubectl") or "kubectl"
            env["PATH"] = str(shim_dir) + os.pathsep + env.get("PATH", "")
            cmd = [sys.executable, "-c", RSS_WRAPPER, *cmd]
        started = time.time()
        proc = subprocess.run(cmd, capture_output=True, text=True, env=env)  # nosec B603 # argument list, no shell
        wall = time.time() - started
        stderr = proc.stderr
        metrics = None
        if shim_log is not None:
            lines = [line for line in stderr.splitlines(keepends=True) if line.startswith("KWAIT_MAXRSS_KB=")]
            rss_kb = int(lines[-1].split("=", 1)[1]) if lines else 0
            stderr = "".join(
                line for line in stderr.splitlines(keepends=True) if not line.startswith("KWAIT_MAXRSS_KB=")
            )
            calls = [line.split() for line in shim_log.read_text(encoding="utf-8").splitlines() if line.strip()]
            gets = [c for c in calls if "get" in c]
            not_running = sh(f"kubectl -n {ns} get pods --field-selector=status.phase!=Running -o name").stdout
            metrics = {
                "wall_seconds": round(wall, 1),
                "kubectl_calls": len(calls),
                "kubectl_get_calls": len(gets),
                "peak_rss_mb": round(rss_kb / 1024, 1),
                "pods_not_running": len([x for x in not_running.splitlines() if x.strip()]),
            }
            shutil.rmtree(shim_dir, ignore_errors=True)
        try:
            data = json.loads(proc.stdout)
        except ValueError:
            data = {}
        return {
            "exit": proc.returncode,
            "wall_seconds": round(wall, 1),
            "stdout": proc.stdout,
            "stderr": stderr,
            "data": data,
            "metrics": metrics,
        }
    finally:
        for file_path in files:
            os.unlink(file_path)
        for cmd in sc.get("post", []):
            sh(cmd.replace("{ns}", ns))
        sh(f"kubectl delete namespace {ns} --wait=false --ignore-not-found")


def judge(sc, res):
    if "error" in res:
        return False, res["error"]
    causes = top_causes(res["data"])
    top = causes[0]["code"] if causes else None
    ok = res["exit"] == sc["expect_exit"] and top == sc["expect_cause"]
    codes = [c["code"] for c in causes]
    llm = res["data"].get("llm") or {}
    gap = llm.get("gap_seconds")
    if "expect_min_gap" in sc and (gap is None or gap < sc["expect_min_gap"]):
        ok = False
    if "expect_max_gap" in sc and (gap is None or gap > sc["expect_max_gap"]):
        ok = False
    if "expect_rung" in sc and llm.get("highest_rung_passed") != sc["expect_rung"]:
        ok = False
    if any(code not in codes for code in sc.get("expect_also", [])):
        ok = False
    if "expect_resources" in sc:
        got = {r["name"]: r["outcome"] for r in res["data"].get("resources") or []}
        if got != sc["expect_resources"]:
            ok = False
    return ok, ""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--only", default="")
    ap.add_argument("--set", choices=["default", "dynamic"], default="default", help="scenario set to run")
    ap.add_argument("--group", default="", help="run only scenarios whose group field matches")
    ap.add_argument("--heavy", action="store_true", help="also run scenarios that download large images or models")
    ap.add_argument(
        "--allow-disruptive",
        action="store_true",
        help="also run scenarios that change cluster-wide state, such as tainting every node",
    )
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    only = set(filter(None, args.only.split(",")))
    if args.set == "dynamic":
        from dynamic import DYNAMIC  # noqa: E402

        scenarios = DYNAMIC
    else:
        scenarios = DEFAULT_SCENARIOS
    if args.group:
        scenarios = [sc for sc in scenarios if sc.get("group") == args.group]
    versions = kubectl_versions()
    print(f"kubectl {versions['client']}, cluster {versions['server']}", flush=True)
    rows = []
    for sc in scenarios:
        if only and sc["id"] not in only:
            continue
        if sc.get("disruptive") and not args.allow_disruptive:
            rows.append(
                {
                    "id": sc["id"],
                    "title": sc["title"],
                    "kind": sc["kind"],
                    "status": "skipped",
                    "expected": {"exit": sc["expect_exit"], "cause": sc["expect_cause"]},
                    "note": "disruptive, needs --allow-disruptive",
                }
            )
            print(f"SKIP {sc['id']} (disruptive)", flush=True)
            continue
        if sc.get("heavy") and not args.heavy:
            rows.append(
                {
                    "id": sc["id"],
                    "title": sc["title"],
                    "kind": sc["kind"],
                    "status": "skipped",
                    "expected": {"exit": sc["expect_exit"], "cause": sc["expect_cause"]},
                    "note": "heavy, needs --heavy",
                }
            )
            print(f"SKIP {sc['id']} (heavy)", flush=True)
            continue
        if sc.get("requires_crd") and not crd_present(sc["requires_crd"]):
            rows.append(
                {
                    "id": sc["id"],
                    "title": sc["title"],
                    "kind": sc["kind"],
                    "status": "skipped",
                    "expected": {"exit": sc["expect_exit"], "cause": sc["expect_cause"]},
                    "note": f"CRD {sc['requires_crd']} not installed",
                }
            )
            print(f"SKIP {sc['id']}", flush=True)
            continue
        repeat = int(sc.get("repeat", 1))
        runs = []
        for attempt in range(1, repeat + 1):
            res = run_scenario(sc, out, attempt)
            ok, err = judge(sc, res)
            runs.append((res, ok, err))
            causes = top_causes(res.get("data") or {})
            suffix = "" if attempt == 1 else f"-run{attempt}"
            (out / f"{sc['id']}{suffix}.txt").write_text(
                f"# {sc['title']}" + (f" (run {attempt} of {repeat})" if repeat > 1 else "") + "\n"
                f"# expected: exit {sc['expect_exit']}, first cause {sc['expect_cause']}\n"
                f"# actual:   exit {res.get('exit')}, first cause {causes[0]['code'] if causes else None}\n"
                + (f"# metrics:  {json.dumps(res['metrics'])}\n" if res.get("metrics") else "")
                + (f"# cluster:  {sc['cluster_note']}\n" if sc.get("cluster_note") else "")
                + "\n"
                f"## progress and explanations (stderr)\n{res.get('stderr', '')}\n## result (stdout)\n{res.get('stdout', '')}\n{err}\n",
                encoding="utf-8",
            )
        failed = [r for r in runs if not r[1]]
        res, ok, err = failed[0] if failed else runs[-1]
        causes = top_causes(res.get("data") or {})
        row = {
            "id": sc["id"],
            "title": sc["title"],
            "kind": sc["kind"],
            "expected": {"exit": sc["expect_exit"], "cause": sc["expect_cause"]},
            "actual": {
                "exit": res.get("exit"),
                "outcome": (res.get("data") or {}).get("outcome"),
                "cause": causes[0]["code"] if causes else None,
                "cause_title": causes[0]["title"] if causes else None,
                "evidence": causes[0]["evidence"] if causes else None,
                "summary": (res.get("data") or {}).get("summary"),
                "elapsed_seconds": (res.get("data") or {}).get("elapsed_seconds"),
                "all_causes": [c["code"] for c in causes],
                "llm": (res.get("data") or {}).get("llm"),
            },
            "metrics": res.get("metrics"),
            "cluster_note": sc.get("cluster_note"),
            "runs": repeat,
            "runs_matched": repeat - len(failed),
            "status": "match" if not failed else "mismatch",
            "note": err,
        }
        rows.append(row)
        print(
            f"{row['status'].upper():9} {sc['id']}: exit {row['actual']['exit']} cause {row['actual']['cause']}"
            + (f" ({repeat - len(failed)} of {repeat} runs matched)" if repeat > 1 else ""),
            flush=True,
        )
    (out / "results.json").write_text(json.dumps({"versions": versions, "scenarios": rows}, indent=2), encoding="utf-8")
    bad = [r for r in rows if r["status"] == "mismatch"]
    print(f"{len(rows) - len(bad)} of {len(rows)} scenarios matched the expected result", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
