"""Import checks for the dynamic scenario set; no cluster needed."""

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
        assert sc["group"] in {"behaviour", "scale"}
        assert sc["heavy"] is False


def test_dynamic_ids_unique_and_not_in_default_set():
    ids = [sc["id"] for sc in DYNAMIC]
    assert len(ids) == len(set(ids))
    assert not set(ids) & {sc["id"] for sc in SCENARIOS}


def test_default_scenario_list_unchanged():
    assert len(SCENARIOS) == 35
