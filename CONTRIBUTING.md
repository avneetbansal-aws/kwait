# Contributing

Bug reports and new diagnosis cases are welcome. The most useful report is a failing situation that `kwait` explained wrongly or not at all, with the output of `kwait --json` and the relevant `kubectl get -o json` output. Remove names and data you do not want to share first.

## Adding a diagnosis case

Every new cause needs two things. First, a unit test in `tests/test_kwait.py` with an object in `tests/builders.py`. Second, a scenario in `e2e/scenarios.py` that creates the failure on a real cluster, with the expected exit code and first cause written down before the run. A cause without a real-cluster scenario will not be added to the table in the README.

## Rules for the code

Standard library only. Read-only: only `kubectl get`. The test `test_kwait_never_calls_a_mutating_kubectl_verb` enforces this. Explanations should name the cause and show one line of evidence taken from the cluster.

## Running the tests

```
pip install -e ".[test]"
pytest
```

Formatting is checked in CI with ruff 0.17.7. To run the same check locally, install that version and run `ruff format --check src tests e2e && ruff check --select I src tests e2e`.

The real-cluster scenarios need a disposable cluster. See `e2e/README.md`.

## Releases

See `RELEASING.md`.
