# End-to-end run on kind

`run.sh` creates a kind cluster, applies five small workloads (healthy, bad image, unschedulable, failing readiness probe, quota exceeded), runs `kwait` against each, and saves the real output and exit codes to `docs/e2e-output.txt`.

It needs Docker, `kind` and `kubectl`. Status: the script has not been run yet. The saved output does not exist until someone runs it, and the README of the project makes no claim based on it.
