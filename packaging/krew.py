"""Build the krew plugin archives and the krew manifest for kwait.

Usage:
  python packaging/krew.py archives --version 0.2.0 --pyz dist/kwait.pyz --license LICENSE --out dist
  python packaging/krew.py manifest --version 0.2.0 --dist dist --base-uri URL [--no-windows] > wait-explain.yaml

The plugin is named wait-explain, so krew links the launcher as kubectl-wait_explain.
Both archives hold the launcher, the unchanged kwait.pyz and the LICENSE. The standard library is enough.
"""

import argparse
import gzip
import hashlib
import io
import os
import sys
import tarfile
import time
import zipfile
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

WINDOWS_LAUNCHER = """@echo off\r
rem Runs kwait.pyz with the Python launcher, or with python when py is missing.\r
where py >nul 2>nul && (py -3 "%~dp0kwait.pyz" %* & exit /b %errorlevel%)\r
python "%~dp0kwait.pyz" %*\r
"""


def archive_names(version):
    return f"{NAME}-{version}-unix.tar.gz", f"{NAME}-{version}-windows.zip"


def build_archives(version, pyz, license_file, out):
    epoch = int(os.environ.get("SOURCE_DATE_EPOCH", "315532800"))
    out.mkdir(parents=True, exist_ok=True)
    unix_name, windows_name = archive_names(version)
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

    windows_files = [
        (LAUNCHER + ".cmd", WINDOWS_LAUNCHER.encode()),
        (PYZ, pyz_bytes),
        ("LICENSE", license_bytes),
    ]
    stamp = max(epoch, 315532800)
    date_time = time.gmtime(stamp)[:6]
    with zipfile.ZipFile(out / windows_name, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in windows_files:
            info = zipfile.ZipInfo(name, date_time)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            archive.writestr(info, data)
    return unix_name, windows_name


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def manifest(version, dist, base_uri, windows=True):
    unix_name, windows_name = archive_names(version)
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
        "    Requires Python 3.10 or newer on the PATH (python3 on Linux and macOS, py or python on Windows)",
        "    and kubectl.",
        "  platforms:",
        "  - selector:",
        "      matchExpressions:",
        "      - {key: os, operator: In, values: [darwin, linux]}",
        f"    uri: {base}/{unix_name}",
        f"    sha256: {sha256(Path(dist) / unix_name)}",
        f"    bin: {LAUNCHER}",
    ]
    if windows:
        lines += [
            "  - selector:",
            "      matchLabels:",
            "        os: windows",
            f"    uri: {base}/{windows_name}",
            f"    sha256: {sha256(Path(dist) / windows_name)}",
            f"    bin: {LAUNCHER}.cmd",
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
    man.add_argument("--no-windows", action="store_true")
    args = parser.parse_args(argv)
    if args.command == "archives":
        for name in build_archives(args.version, args.pyz, args.license, Path(args.out)):
            print(name)
    else:
        sys.stdout.write(manifest(args.version, args.dist, args.base_uri, not args.no_windows))


if __name__ == "__main__":
    main()
