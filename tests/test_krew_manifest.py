"""krew.py manifest takes the hash of the archive and refuses it when SHA256SUMS disagrees."""

import hashlib
import importlib.util
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location("krew", Path(__file__).resolve().parents[1] / "packaging" / "krew.py")
krew = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(krew)


def dist(tmp_path, sums_hash=None, sums=True):
    name = krew.archive_name("9.9.9")
    data = b"archive"
    (tmp_path / name).write_bytes(data)
    if sums:
        (tmp_path / "SHA256SUMS").write_text(f"{sums_hash or hashlib.sha256(data).hexdigest()}  {name}\n")
    return tmp_path, hashlib.sha256(data).hexdigest()


def test_manifest_uses_the_hash_that_SHA256SUMS_lists(tmp_path):
    path, digest = dist(tmp_path)
    assert f"sha256: {digest}" in krew.manifest("9.9.9", path, "https://example.invalid/dl")


def test_manifest_refuses_a_hash_that_differs_from_SHA256SUMS(tmp_path):
    path, _ = dist(tmp_path, sums_hash="0" * 64)
    with pytest.raises(SystemExit, match="does not match SHA256SUMS"):
        krew.manifest("9.9.9", path, "https://example.invalid/dl")


def test_manifest_refuses_a_missing_SHA256SUMS(tmp_path):
    path, _ = dist(tmp_path, sums=False)
    with pytest.raises(SystemExit, match="SHA256SUMS is missing"):
        krew.manifest("9.9.9", path, "https://example.invalid/dl")


def test_manifest_refuses_an_archive_that_SHA256SUMS_does_not_list(tmp_path):
    path, _ = dist(tmp_path)
    (path / "SHA256SUMS").write_text("")
    with pytest.raises(SystemExit, match="no entry"):
        krew.manifest("9.9.9", path, "https://example.invalid/dl")
