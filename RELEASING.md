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

## Release workflow
Publishing a GitHub release starts `.github/workflows/release.yml`. The workflow can also be started by hand with the tag as input, which is how artifacts are attached to a release that already exists. It checks out the tag, builds the sdist and wheel, runs `twine check --strict`, generates a CycloneDX SBOM (`kwait.cdx.json`) and a `SHA256SUMS` file, records signed build provenance for the sdist, wheel and SBOM, and uploads all of these to the release. Build, attestation and upload run as separate jobs so that only the upload job can write to the release. The workflow does not publish to PyPI. A trusted-publishing job can be added later at the marked place in the workflow.

## Verifying a download
Download a file from the release page and check its provenance with the GitHub CLI:

```
gh attestation verify kwait-0.1.3-py3-none-any.whl --repo avneetbansal-aws/kwait
```

The command confirms that the file was built by the release workflow of this repository from the tagged commit. To check file integrity only, run `sha256sum --check SHA256SUMS` in the folder with the downloaded files. The same `gh attestation verify` command works for the sdist and for `kwait.cdx.json`.