"""Build results.json for the pipeline gate run from the <id>.txt files written by e2e/pipeline/gate.sh.
Usage: python e2e/pipeline_record.py <dir> <helm version> [comma separated gate ids]
Writes <dir>/results.json in the same schema as e2e/run.py and exits 1 when any gate differs from its expectation.
"""

from __future__ import annotations

import json
import re
import subprocess  # nosec B404 # developer harness that drives kubectl
import sys
from pathlib import Path

ORDER = ["kubectl-healthy", "kubectl-broken", "helm-install", "helm-upgrade-broken", "helm-upgrade-good"]


def parse(path):
    text = path.read_text(encoding="utf-8")
    title = text.splitlines()[0].lstrip("# ").strip()
    exp = re.search(r"^# expected: exit (\d+), first cause (\S+)", text, re.M)
    act = re.search(r"^# actual:   exit (\d+), first cause (\S+)", text, re.M)
    stdout = text.split("## result (stdout)\n", 1)[-1]
    try:
        data = json.loads(stdout)
    except ValueError:
        data = {}
    resources = data.get("resources")
    causes = data.get("causes") or (
        [c for r in resources if r.get("outcome") == data.get("outcome") for c in r.get("causes") or []]
        if resources
        else []
    )
    cause = lambda v: None if v == "none" else v  # noqa: E731
    row = {
        "id": path.stem,
        "title": title,
        "kind": "pipeline",
        "expected": {"exit": int(exp.group(1)), "cause": cause(exp.group(2))},
        "actual": {
            "exit": int(act.group(1)),
            "outcome": data.get("outcome"),
            "cause": cause(act.group(2)),
            "cause_title": causes[0]["title"] if causes else None,
            "evidence": causes[0]["evidence"] if causes else None,
            "summary": data.get("summary"),
            "elapsed_seconds": data.get("elapsed_seconds"),
            "all_causes": [c["code"] for c in causes],
        },
    }
    row["status"] = (
        "match" if row["expected"] == {"exit": row["actual"]["exit"], "cause": row["actual"]["cause"]} else "mismatch"
    )
    return row


def main():
    out = Path(sys.argv[1])
    helm = sys.argv[2] if len(sys.argv) > 2 else "unknown"
    order = sys.argv[3].split(",") if len(sys.argv) > 3 else ORDER
    kv = subprocess.run(["kubectl", "version", "-o", "json"], capture_output=True, text=True)  # nosec B603 B607
    try:
        d = json.loads(kv.stdout)
        versions = {"client": d["clientVersion"]["gitVersion"], "server": d["serverVersion"]["gitVersion"]}
    except Exception:
        versions = {"client": "unknown", "server": "unknown"}
    versions["helm"] = helm
    rows = [parse(out / f"{i}.txt") for i in order if (out / f"{i}.txt").exists()]
    missing = [i for i in order if not (out / f"{i}.txt").exists()]
    (out / "results.json").write_text(json.dumps({"versions": versions, "scenarios": rows}, indent=2), encoding="utf-8")
    bad = [r["id"] for r in rows if r["status"] != "match"] + missing
    print(f"{len(order) - len(bad)} of {len(order)} gates matched the expected result")
    for b in bad:
        print(f"MISMATCH {b}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
