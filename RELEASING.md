# Releasing

A release goes to GitHub first. Publishing outside GitHub (PyPI, a Zenodo record, a package manager, a blog post) happens only after every gate below is met.

## Gates before anything outside GitHub

1. The unit tests pass in CI on every supported Python version.
2. The real-cluster scenarios pass on kind for every Kubernetes version in the workflow matrix, and the recorded results are committed under `docs/e2e/`.
3. The same scenarios (without the disruptive ones) were run once on a managed cluster, EKS, and the recorded results are committed under `docs/e2e/`. Mismatches are fixed or listed in the README.
4. The README table, the CHANGELOG and `CITATION.cff` name the same version.
5. Every number in the README or in a post comes from a recorded run.
6. The owner has approved the publication.

## Steps

1. Update `CHANGELOG.md`, `CITATION.cff` and `src/kwait/__init__.py`.
2. Tag `vX.Y.Z` and create the GitHub release.
3. After the gates: publish to PyPI with trusted publishing, then connect the Zenodo record for the DOI.
