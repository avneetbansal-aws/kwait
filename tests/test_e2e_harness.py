"""Import checks for the dynamic scenario set; no cluster needed."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "e2e"))

from dynamic import DYNAMIC  # noqa: E402
from scenarios import SCENARIOS  # noqa: E402

REQUIRED = {"id", "title", "kind", "manifest", "resource", "timeout", "expect_exit", "expect_cause"}


def test_dynamic_scenarios_have_required_keys():
    assert DYNAMIC
    for sc in DYNAMIC:
        assert REQUIRED <= set(sc), sc["id"]
        assert sc["group"] in {"behaviour", "rollout", "scale"}
        assert sc["heavy"] is False


def test_dynamic_ids_unique_and_not_in_default_set():
    ids = [sc["id"] for sc in DYNAMIC]
    assert len(ids) == len(set(ids))
    assert not set(ids) & {sc["id"] for sc in SCENARIOS}


def test_default_scenario_list_includes_native_sidecar_probes():
    assert len(SCENARIOS) == 45
    by_id = {sc["id"]: sc for sc in SCENARIOS}
    for name in ("sidecar-readiness-probe", "sidecar-startup-probe"):
        assert by_id[name]["expect_exit"] == 2
        assert by_id[name]["expect_cause"] == "probe-failing"


def test_file_scenarios_say_which_outcome_each_resource_should_have():
    files = [sc for sc in SCENARIOS if sc.get("file")]
    assert {sc["id"] for sc in files} == {"file-two-resources", "file-missing-resource"}
    for sc in files:
        assert sc["expect_resources"]


def test_pipeline_record_reads_the_cause_from_a_multi_resource_result(tmp_path):
    from pipeline_record import parse

    body = {
        "outcome": "timeout",
        "resources": [
            {"name": "web", "outcome": "ready", "causes": []},
            {"name": "api", "outcome": "timeout", "causes": [{"code": "image-pull", "title": "t", "evidence": "e"}]},
        ],
    }
    gate = tmp_path / "release-upgrade-broken.txt"
    gate.write_text(
        "# title\n# expected: exit 2, first cause image-pull\n# actual:   exit 2, first cause image-pull\n\n"
        "## progress and explanations (stderr)\n## result (stdout)\n" + json.dumps(body),
        encoding="utf-8",
    )
    row = parse(gate)
    assert row["status"] == "match" and row["actual"]["cause_title"] == "t"
