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
3. Approve the `pypi` environment deployment once the gates are met. Zenodo is connected to the repository and archives each published release with a DOI. Add the new DOI to `CITATION.cff` and the README afterwards.

4. After each release, plugins/wait-explain.yaml must point at the new asset URL and sha256 value. The job `update-manifest` in the release workflow tries to open a pull request for this, but the repository setting that lets Actions create pull requests is off, so the job is non-blocking and the manifest is updated by hand. Run `python packaging/krew.py manifest --version X.Y.Z --dist <downloaded assets> --base-uri https://github.com/avneetbansal-aws/kwait/releases/download/vX.Y.Z`, open a pull request with the result, and then start the workflow `krew-install` to test the install through the index.
Version 0.1.4 was uploaded to PyPI once by hand with an API token, from the attested files of its GitHub release, before trusted publishing was set up. PyPI therefore shows no provenance for 0.1.4. Its GitHub release files carry it. Later versions are published by the workflow.

## Release workflow
Pushing a tag that starts with `v` starts `.github/workflows/release.yml`. The workflow checks out the tag, builds the sdist and wheel, runs `twine check --strict`, generates a CycloneDX SBOM (`kwait.cdx.json`) and a `SHA256SUMS` file, and records signed build provenance for the sdist, wheel and SBOM. It then creates the GitHub release as a draft with the notes taken from the matching `CHANGELOG.md` section, uploads all files, and publishes the draft last. Build, attestation and release run as separate jobs so that only the last job can write to the release.

Releases are immutable on this repository: once published, a release and its assets cannot change. This is why the files are attached to the draft before it is published. If a release for the tag already exists, the workflow fails with a message and does not edit it. Do not create releases by hand. A release created by hand is published without assets, and cannot receive them later. The v0.1.3 release has no assets for this reason, because it was published before this workflow existed.

To test the build without a release, start the workflow by hand from the Actions tab or with `gh workflow run release.yml -f tag=vX.Y.Z -f dry_run=true`. A dry run builds and attests the files and keeps them only as the workflow artifact `release-files`. It creates and publishes no release.

If the run started by the tag push failed before anything was published, start the workflow again from main with `gh workflow run release.yml --ref main -f tag=vX.Y.Z -f dry_run=false`. The tag is not moved or recreated. The workflow force-fetches the tag, checks it out and fails if the checked-out commit differs from the commit the tag points at. A run with `dry_run` set to false builds, attests, publishes to PyPI after the `pypi` environment approval, pushes the image and creates the release, the same as a tag push.

After attestation, the workflow publishes to PyPI with trusted publishing and no stored token. The job `publish-pypi` (environment `pypi`) uploads the attested sdist and wheel from the `release-files` artifact and does not rebuild. TestPyPI is not used. The matrix job `install-check` runs after the upload, installs the exact version from PyPI in a clean venv on Python 3.10 and 3.13 and runs `kwait --version` and `kwait --help`. It cannot block the upload or the GitHub release. Only `publish-pypi` holds `id-token: write` besides the attestation job. A dry run skips the publish, install-check and release jobs.

The trusted publisher is registered on the pypi.org project `kwait`: GitHub, owner `avneetbansal-aws`, repository `kwait`, workflow `release.yml`, environment `pypi`. The `pypi` environment requires a reviewer, so the upload waits for the owner approval named in gate 6. Do not keep an account-wide API token once trusted publishing works.

## Verifying a download
Download a file from the release page and check its provenance with the GitHub CLI:

```
gh attestation verify kwait-0.1.4-py3-none-any.whl --repo avneetbansal-aws/kwait
```

The command confirms that the file was built by the release workflow of this repository from the tagged commit. To check file integrity only, run `sha256sum --check SHA256SUMS` in the folder with the downloaded files. The same `gh attestation verify` command works for the sdist and for `kwait.cdx.json`.
## Changes to main
Main is protected: every change, including version bumps, CHANGELOG edits, DOI updates and edits made in the GitHub web editor, goes through a pull request with passing checks (pytest (3.10), pytest (3.12) and lint). Use a squash or rebase merge. Nobody can push directly to main, including the owner. Pushing the tag X.Y.Z is not a push to main, and elease.yml still runs from the pushed tag. Tags that start with  cannot be moved or deleted.
