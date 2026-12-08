# Real-cluster scenarios

`scenarios.py` lists each scenario with its expected exit code and expected first cause, written before any run. `run.py` creates a namespace per scenario on the cluster in the current kubectl context, runs `kwait`, compares the result with the expectation and records the output under `docs/e2e/`. `render.py` turns the recorded results into the table in the main README.

The workflow `.github/workflows/e2e.yml` runs this on kind for three Kubernetes versions. To run it yourself, use a disposable cluster, because the taint scenario taints every node while it runs.

`python e2e/run.py --out docs/e2e/mine`
