"""Render docs/e2e/*/results.json into a Markdown table and put it into docs/TESTING.md between markers."""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
START, END = "<!-- scenarios:start -->", "<!-- scenarios:end -->"
DYN_START, DYN_END = "<!-- dynamic:start -->", "<!-- dynamic:end -->"


def cell_expected(exp):
    return f"{exp['exit']}, {exp['cause'] or '-'}"


def cell_actual(row):
    if row["status"] == "skipped":
        return "skipped"
    act = row["actual"]
    text = f"{act['exit']}, {act['cause'] or '-'}"
    runs = row.get("runs", 1)
    if row["status"] == "match":
        return "match" if runs == 1 else f"match ({runs} of {runs} runs)"
    return f"**MISMATCH** {text}" + (f" ({row['runs_matched']} of {runs} runs matched)" if runs > 1 else "")


def dynamic_rows():
    rows = []
    for res in sorted((ROOT / "docs" / "e2e").glob("dynamic-*/results.json")):
        data = json.loads(res.read_text(encoding="utf-8"))
        for row in data["scenarios"]:
            metrics = row.get("metrics") or {}
            wall = metrics.get("wall_seconds", row["actual"].get("elapsed_seconds"))
            peak = metrics.get("peak_rss_mb")
            link = f"[{row['title']}](e2e/{res.parent.name}/{row['id']}.txt)"
            rows.append(
                f"| {link} | {cell_expected(row['expected'])} | {cell_actual(row)} | "
                f"{'' if wall is None else wall} | {metrics.get('kubectl_calls', '')} | "
                f"{'' if peak is None else f'{peak} MB'} |"
            )
    return rows


def render_dynamic(readme):
    if DYN_START not in readme:
        return readme
    rows = dynamic_rows()
    block = "\n".join(
        [
            DYN_START,
            "| Scenario | Expected (exit code, first cause) | Actual | Wall seconds | kubectl calls | Peak memory |",
            "| --- | --- | --- | --- | --- | --- |",
            *rows,
            DYN_END,
        ]
    )
    head, rest = readme.split(DYN_START, 1)
    _, tail = rest.split(DYN_END, 1)
    return head + block + tail


def main():
    runs = []
    for res in sorted((ROOT / "docs" / "e2e").glob("k8s-*/results.json")):
        runs.append((res.parent.name, json.loads(res.read_text(encoding="utf-8"))))
    runs.sort(key=lambda r: [int(x) for x in r[1]["versions"]["server"].lstrip("v").split(".")])
    heads = [r[1]["versions"]["server"] for r in runs]
    lines = [
        "| Scenario | Expected (exit code, first cause) | " + " | ".join(f"Actual on {h}" for h in heads) + " |",
        "| --- | --- | " + " | ".join("---" for _ in heads) + " |",
    ]
    base = max((r[1]["scenarios"] for r in runs), key=len)
    by_ids = [{row["id"]: row for row in r[1]["scenarios"]} for r in runs]
    for i, row in enumerate(base):
        link = f"[{row['title']}](e2e/{runs[len(runs) // 2][0]}/{row['id']}.txt)"
        cells = [cell_actual(by_id[row["id"]]) if row["id"] in by_id else "not run" for by_id in by_ids]
        lines.append(f"| {link} | {cell_expected(row['expected'])} | " + " | ".join(cells) + " |")
    matched = [sum(1 for r in run["scenarios"] if r["status"] == "match") for _, run in runs]
    skipped = [sum(1 for r in run["scenarios"] if r["status"] == "skipped") for _, run in runs]
    summary = ", ".join(
        f"{m} of {len(run['scenarios']) - s} run on {h}" + (f" ({s} heavy skipped)" if s else "")
        for m, s, h, (_, run) in zip(matched, skipped, heads, runs)
    )
    kubectl = runs[0][1]["versions"]["client"]
    block = "\n".join(
        [START, f"Scenarios that matched the expected result: {summary}. kubectl client {kubectl}.", "", *lines, END]
    )
    readme = (ROOT / "docs" / "TESTING.md").read_text(encoding="utf-8")
    head, rest = readme.split(START, 1)
    _, tail = rest.split(END, 1)
    (ROOT / "docs" / "TESTING.md").write_text(render_dynamic(head + block + tail), encoding="utf-8")
    print(summary)


if __name__ == "__main__":
    main()
