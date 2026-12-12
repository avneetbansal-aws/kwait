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
2. Push the tag `vX.Y.Z`. The release workflow creates and publishes the GitHub release. Do not create releases by hand.
3. Approve the `pypi` environment deployment once the gates are met, then connect the Zenodo record for the DOI.

## Release workflow
Pushing a tag that starts with `v` starts `.github/workflows/release.yml`. The workflow checks out the tag, builds the sdist and wheel, runs `twine check --strict`, generates a CycloneDX SBOM (`kwait.cdx.json`) and a `SHA256SUMS` file, and records signed build provenance for the sdist, wheel and SBOM. It then creates the GitHub release as a draft with the notes taken from the matching `CHANGELOG.md` section, uploads all files, and publishes the draft last. Build, attestation and release run as separate jobs so that only the last job can write to the release.

Releases are immutable on this repository: once published, a release and its assets cannot change. This is why the files are attached to the draft before it is published. If a release for the tag already exists, the workflow fails with a message and does not edit it. Do not create releases by hand. A release created by hand is published without assets, and cannot receive them later. The v0.1.3 release has no assets for this reason, because it was published before this workflow existed.

To test the build without a release, start the workflow by hand from the Actions tab or with `gh workflow run release.yml -f tag=vX.Y.Z -f dry_run=true`. A dry run builds and attests the files and keeps them only as the workflow artifact `release-files`. It creates and publishes no release.

After attestation, the workflow publishes to PyPI with trusted publishing and no stored token. The job `publish-testpypi` (environment `testpypi`) uploads the attested sdist and wheel to TestPyPI. The matrix job `verify-testpypi` installs the exact version in a clean venv on Python 3.10 and 3.13 and runs `kwait --version` and `kwait --help`. Then `publish-pypi` (environment `pypi`) uploads the same files to PyPI and `verify-pypi` repeats the install check. Both publish jobs use the files from the `release-files` artifact and do not rebuild. Only these two jobs hold `id-token: write` besides the attestation job. A dry run skips every publish job.

Before the first release, register the workflow as a trusted publisher on test.pypi.org and pypi.org (a pending publisher, because the project does not exist yet). Use owner `avneetbansal-aws`, repository `kwait`, workflow `release.yml` and the environment name `testpypi` or `pypi`. The `pypi` environment requires a reviewer, so the upload waits for the owner approval named in gate 6.
## Verifying a download
Download a file from the release page and check its provenance with the GitHub CLI:

```
gh attestation verify kwait-0.1.3-py3-none-any.whl --repo avneetbansal-aws/kwait
```

The command confirms that the file was built by the release workflow of this repository from the tagged commit. To check file integrity only, run `sha256sum --check SHA256SUMS` in the folder with the downloaded files. The same `gh attestation verify` command works for the sdist and for `kwait.cdx.json`.