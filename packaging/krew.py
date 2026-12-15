"""Build the krew plugin archives and the krew manifest for kwait.

Usage:
  python packaging/krew.py archives --version 0.2.0 --pyz dist/kwait.pyz --license LICENSE --out dist
  python packaging/krew.py manifest --version 0.2.0 --dist dist --base-uri URL > wait-explain.yaml

The plugin is named wait-explain, so krew links the launcher as kubectl-wait_explain.
Linux and macOS only: krew accepts only .exe entry points on Windows, and a .cmd launcher fails there.
The archive holds the launcher, the unchanged kwait.pyz and the LICENSE. The standard library is enough.
"""

import argparse
import gzip
import hashlib
import io
import os
import sys
import tarfile
from pathlib import Path

NAME = "wait-explain"
LAUNCHER = "kubectl-wait-explain"
PYZ = "kwait.pyz"

UNIX_LAUNCHER = """#!/bin/sh
# Krew links this file, so follow symbolic links to find kwait.pyz next to the real file.
self=$0
while [ -L "$self" ]; do
  target=$(readlink "$self")
  case $target in
    /*) self=$target ;;
    *) self=$(dirname "$self")/$target ;;
  esac
done
exec python3 "$(dirname "$self")/kwait.pyz" "$@"
"""


def archive_name(version):
    return f"{NAME}-{version}-unix.tar.gz"


def build_archives(version, pyz, license_file, out):
    epoch = int(os.environ.get("SOURCE_DATE_EPOCH", "315532800"))
    out.mkdir(parents=True, exist_ok=True)
    unix_name = archive_name(version)
    pyz_bytes = Path(pyz).read_bytes()
    license_bytes = Path(license_file).read_bytes()

    unix_files = [
        (LAUNCHER, UNIX_LAUNCHER.encode(), 0o755),
        (PYZ, pyz_bytes, 0o755),
        ("LICENSE", license_bytes, 0o644),
    ]
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w", format=tarfile.PAX_FORMAT) as tar:
        for name, data, mode in unix_files:
            info = tarfile.TarInfo(name)
            info.size, info.mode, info.mtime = len(data), mode, epoch
            info.uid = info.gid = 0
            info.uname = info.gname = ""
            tar.addfile(info, io.BytesIO(data))
    with open(out / unix_name, "wb") as handle:
        with gzip.GzipFile(filename="", mode="wb", fileobj=handle, mtime=0) as gz:
            gz.write(raw.getvalue())

    return unix_name


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def listed_sha256(dist, name):
    """The hash that SHA256SUMS in dist lists for name. Stops when the file or the entry is missing."""
    sums = Path(dist) / "SHA256SUMS"
    if not sums.is_file():
        raise SystemExit(f"krew.py: {sums} is missing, so the hash of {name} cannot be checked")
    for line in sums.read_text(encoding="utf-8").splitlines():
        parts = line.split(maxsplit=1)
        if len(parts) == 2 and parts[1].lstrip("*") == name:
            return parts[0]
    raise SystemExit(f"krew.py: SHA256SUMS has no entry for {name}")
def manifest(version, dist, base_uri):
    unix_name = archive_name(version)
    digest = sha256(Path(dist) / unix_name)
    if digest != listed_sha256(dist, unix_name):
        raise SystemExit(f"krew.py: the hash of {unix_name} does not match SHA256SUMS")
    base = base_uri.rstrip("/")
    lines = [
        "apiVersion: krew.googlecontainertools.github.com/v1alpha2",
        "kind: Plugin",
        "metadata:",
        f"  name: {NAME}",
        "spec:",
        f"  version: v{version}",
        "  homepage: https://github.com/avneetbansal-aws/kwait",
        "  shortDescription: Wait for a resource and explain why it is not ready",
        "  description: |",
        "    kwait waits until a Kubernetes resource is ready and, when it is not, reports the",
        "    cause found in the cluster: scheduling, image pulls, probes, quota and more.",
        "    It only reads from the cluster. Run kubectl wait-explain --help for the options.",
        "  caveats: |",
        "    Requires Python 3.10 or newer as python3 on the PATH, and kubectl.",
        "  platforms:",
        "  - selector:",
        "      matchExpressions:",
        "      - {key: os, operator: In, values: [darwin, linux]}",
        f"    uri: {base}/{unix_name}",
        f"    sha256: {digest}",
        f"    bin: {LAUNCHER}",
    ]
    return "\n".join(lines) + "\n"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    arch = sub.add_parser("archives")
    arch.add_argument("--version", required=True)
    arch.add_argument("--pyz", required=True)
    arch.add_argument("--license", required=True)
    arch.add_argument("--out", required=True)
    man = sub.add_parser("manifest")
    man.add_argument("--version", required=True)
    man.add_argument("--dist", required=True)
    man.add_argument("--base-uri", required=True)
    args = parser.parse_args(argv)
    if args.command == "archives":
        print(build_archives(args.version, args.pyz, args.license, Path(args.out)))
    else:
        sys.stdout.write(manifest(args.version, args.dist, args.base_uri))


if __name__ == "__main__":
    main()
