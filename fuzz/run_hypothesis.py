"""Run the Hypothesis tests for a fixed time and report executions and failures. Usage: run_hypothesis.py SECONDS TEST..."""

from __future__ import annotations

import sys
import time
import traceback
from pathlib import Path

root = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(root / "tests"), str(root / "fuzz"), str(root / "src")]
import targets  # noqa: E402
import test_fuzz  # noqa: E402
from hypothesis import settings  # noqa: E402

settings.register_profile("burst", parent=settings.get_profile("ci"), max_examples=1000, database=None)
settings.load_profile("burst")


def leaves(exc):
    if isinstance(exc, BaseExceptionGroup):
        for sub in exc.exceptions:
            yield from leaves(sub)
    else:
        yield exc


def main() -> int:
    budget = float(sys.argv[1])
    names = sys.argv[2:]
    failures = {}
    start = time.monotonic()
    rounds = 0
    while time.monotonic() - start < budget:
        for name in names:
            try:
                getattr(test_fuzz, name)()
            except BaseException as exc:  # noqa: BLE001 - report every failure kind
                for leaf in leaves(exc):
                    frames = [f for f in traceback.extract_tb(leaf.__traceback__) if "site-packages" not in f.filename]
                    where = f"{frames[-1].filename.split(chr(92))[-1]}:{frames[-1].lineno}" if frames else "?"
                    failures.setdefault((name, type(leaf).__name__, str(leaf)[:100], where), 0)
                    failures[(name, type(leaf).__name__, str(leaf)[:100], where)] += 1
        rounds += 1
    print(f"seconds={time.monotonic() - start:.0f} rounds={rounds} executions={targets.CALLS}")
    for key, count in failures.items():
        print("FAIL", count, key)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
