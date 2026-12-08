"""Command line entry point."""

from __future__ import annotations

import argparse
import json
import sys
from typing import Optional

from . import __version__
from .kube import Kube
from .waiter import EXIT_ERROR, format_causes, wait

EPILOG = """exit codes:
  0  ready
  1  failed (the resource reported a failure, or --fail-fast found a cause that will not clear)
  2  timed out
  3  could not run (resource not found, kubectl missing, bad arguments)
"""


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="kwait",
        description="Wait until a Kubernetes resource is ready. When it is not, say why.",
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("resource", nargs="+", help="kind/name or kind name, for example deploy/web")
    p.add_argument("-n", "--namespace", default="default", help="namespace (default: default)")
    p.add_argument("--context", help="kubectl context (default: current context)")
    p.add_argument("--timeout", type=float, default=300, help="seconds to wait (default: 300)")
    p.add_argument("--interval", type=float, default=2, help="seconds between checks (default: 2)")
    p.add_argument("--stall", type=float, default=30, help="seconds without change before explaining (default: 30)")
    p.add_argument("--endpoints", action="store_true", help="also require ready Service endpoints")
    p.add_argument("--fail-fast", action="store_true", help="stop at once on causes that do not clear by themselves")
    p.add_argument("--json", action="store_true", help="print one JSON result on stdout; progress goes to stderr")
    p.add_argument("--version", action="version", version=f"kwait {__version__}")
    return p


def main(argv: Optional[list] = None, kube: Optional[Kube] = None) -> int:
    args = build_parser().parse_args(argv)
    if len(args.resource) > 2:
        print("kwait: give one resource, for example deploy/web", file=sys.stderr)
        return EXIT_ERROR
    resource = args.resource[0] if len(args.resource) == 1 else f"{args.resource[0]}/{args.resource[1]}"
    kube = kube or Kube(context=args.context)
    out = sys.stderr if args.json else sys.stdout

    def say(text: str) -> None:
        print(text, file=out, flush=True)

    result = wait(
        kube, resource, args.namespace,
        timeout=args.timeout, interval=args.interval, stall=args.stall,
        endpoints=args.endpoints, fail_fast=args.fail_fast,
        progress=say, report=say,
    )

    if args.json:
        print(json.dumps(result.as_dict(), indent=2))
    elif result.outcome == "ready":
        say(f"Ready after {int(result.elapsed)}s.")
    elif result.outcome == "error":
        print(f"kwait: {result.summary}", file=sys.stderr)
    else:
        headline = "Failed" if result.outcome == "failed" else f"Timed out after {int(result.elapsed)}s"
        say(f"{headline}: {result.kind.lower()}/{result.name} ({result.summary})")
        say(format_causes(result.causes))
    return result.exit_code


def run() -> None:
    sys.exit(main())
