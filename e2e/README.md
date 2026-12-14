# Real-cluster scenarios

`scenarios.py` lists each scenario with its expected exit code and expected first cause, written before any run. `run.py` creates a namespace per scenario on the cluster in the current kubectl context, runs `kwait`, compares the result with the expectation and records the output under `docs/e2e/`. `render.py` turns the recorded results into the table in the main README.

The workflow `.github/workflows/e2e.yml` runs this on kind for eight Kubernetes versions. To run it yourself, use a disposable cluster, because the taint scenario taints every node while it runs.

`python e2e/run.py --out docs/e2e/mine`

Install kwait into the same Python that runs `e2e/run.py`, for example `python -m pip install -e .` from the repository root. The runner starts kwait as `python -m kwait` with that Python. If kwait is installed elsewhere, every scenario fails with "No module named kwait".

Some scenarios are skipped on purpose. The taint scenario taints every node, so it runs only with `--allow-disruptive`. The real Ollama scenario downloads a large image and a model, so it runs only with `--heavy`. The custom resource scenario needs cert-manager and is skipped when the cluster has no `certificates.cert-manager.io` CRD. The GitHub Actions workflow installs cert-manager first. The crash-loop, oom-killed and init-crash scenarios run three times, because the defect they test depended on timing.
## Dynamic tests

`dynamic.py` holds a second scenario set with the same fields as `scenarios.py`: kwait after `kubectl apply` and `helm` (pipeline), crashes after the settle period and flapping readiness (behaviour), a slow but healthy rollout (rollout) and 300 pods (scale). It is kept out of the default list because `render.py` compares the k8s-* runs by position. Select it with `python e2e/run.py --set dynamic` and narrow it with `--group behaviour`, `--group rollout` or `--group scale`. The pipeline group is workflow-only and has no `--group` option. It runs in the workflow through `e2e/pipeline/gate.sh`, which records the result with `e2e/pipeline_record.py`.

The workflow `.github/workflows/dynamic.yml` runs on manual dispatch only, on one kind version (v1.34.11), with separate jobs for pipeline, behaviour, rollout and scale. The scale job uses `e2e/kind-scale.yaml`, which adds four worker nodes. Results go to `docs/e2e/dynamic-<group>-v1.34.11/`, and `render.py` puts them into the block between the dynamic markers in the main README.