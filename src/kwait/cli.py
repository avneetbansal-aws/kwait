"""Command line entry point."""

from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Optional

from . import __version__
from .kube import Kube
from .llm import LlmConfig, sends_key_in_clear
from .preflight import preflight
from .sanitize import clean
from .summary import append as write_summary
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
    p.add_argument(
        "--settle",
        type=float,
        default=10,
        help="seconds the resource must stay ready with no container restarts before kwait reports ready, at least minReadySeconds (default: 10, 0 turns it off)",
    )
    p.add_argument("--endpoints", action="store_true", help="also require ready Service endpoints")
    p.add_argument("--fail-fast", action="store_true", help="stop at once on causes that do not clear by themselves")
    p.add_argument(
        "--preflight",
        action="store_true",
        help="do not wait: check whether the pods can be placed, given the extended resources they request "
        "(for example nvidia.com/gpu), the nodes and the Karpenter NodePools",
    )
    p.add_argument("--json", action="store_true", help="print one JSON result on stdout; progress goes to stderr")
    g = p.add_argument_group(
        "LLM readiness",
        "After the resource is ready, also wait until an OpenAI-compatible server returns a real completion.",
    )
    g.add_argument(
        "--llm-url",
        help="base URL of the server, with or without /v1 (for example an ingress or load balancer address)",
    )
    g.add_argument("--llm-service", help="Service to reach with kubectl port-forward, as svc/NAME:PORT")
    g.add_argument("--llm-model", default="", help="model name to request (default: the first model the server lists)")
    g.add_argument("--api-key-env", help="name of the environment variable that holds the API key")
    g.add_argument(
        "--llm-api",
        choices=["chat", "completions"],
        default="chat",
        help="which completion API to call (default: chat)",
    )
    g.add_argument("--llm-timeout", type=float, default=60, help="seconds allowed for one completion (default: 60)")
    p.add_argument("--version", action="version", version=f"kwait {__version__}")
    return p


def dash_value(args: argparse.Namespace) -> Optional[str]:
    """Name the first resource, namespace, context or service value that starts with a dash.

    argparse rejects most of these, but `--namespace=-x` gets through. A value with a leading dash would be read by
    kubectl as an option, so it is refused here instead of relying on the parser.
    """
    named = [("resource", v) for v in args.resource]
    named += [("namespace", args.namespace), ("context", args.context), ("--llm-service", args.llm_service)]
    for label, value in named:
        if value and value.startswith("-"):
            return f"{label} value {value!r} starts with a dash"
    return None


def main(argv: Optional[list] = None, kube: Optional[Kube] = None) -> int:
    args = build_parser().parse_args(argv)
    problem = dash_value(args)
    if problem:
        print(f"kwait: {problem}. Values passed to kubectl must not start with -", file=sys.stderr)
        return EXIT_ERROR
    if len(args.resource) > 2:
        print("kwait: give one resource, for example deploy/web", file=sys.stderr)
        return EXIT_ERROR
    resource = args.resource[0] if len(args.resource) == 1 else f"{args.resource[0]}/{args.resource[1]}"
    if args.llm_url and args.llm_service:
        print("kwait: use either --llm-url or --llm-service, not both", file=sys.stderr)
        return EXIT_ERROR
    llm = None
    if args.llm_url or args.llm_service:
        key = ""
        if args.api_key_env:
            key = os.environ.get(args.api_key_env, "")
            if not key:
                print(f"kwait: environment variable {args.api_key_env} is not set", file=sys.stderr)
                return EXIT_ERROR
        if args.llm_url and sends_key_in_clear(args.llm_url, key):
            print(
                "kwait: refusing to send the API key over plain http to a host that is not on this machine. "
                "Use an https URL, or reach the server with --llm-service.",
                file=sys.stderr,
            )
            return EXIT_ERROR
        llm = LlmConfig(
            url=args.llm_url or "",
            service=args.llm_service or "",
            model=args.llm_model,
            api_key=key,
            api=args.llm_api,
            timeout=args.llm_timeout,
        )
    if args.preflight and llm:
        print(
            "kwait: --preflight does not wait, so it cannot be combined with --llm-url or --llm-service",
            file=sys.stderr,
        )
        return EXIT_ERROR
    kube = kube or Kube(context=args.context)
    out = sys.stderr if args.json else sys.stdout

    def say(text: str) -> None:
        print(clean(text), file=out, flush=True)

    context = args.context or kube.current_context()
    say(f"Context: {context or 'unknown'}")
    if args.preflight:
        result = preflight(kube, resource, args.namespace)
        result.context = context
        if args.json:
            print(json.dumps(result.as_dict(), indent=2))
        elif result.outcome == "error":
            print(clean(f"kwait: {result.summary}"), file=sys.stderr)
        elif result.outcome == "placeable":
            say(f"{result.kind.lower()}/{result.name}: {result.summary}")
        else:
            say(f"Failed: {result.kind.lower()}/{result.name} ({result.summary})")
            say(format_causes(result.causes))
        return result.exit_code

    result = wait(
        kube,
        resource,
        args.namespace,
        timeout=args.timeout,
        interval=args.interval,
        stall=args.stall,
        endpoints=args.endpoints,
        fail_fast=args.fail_fast,
        settle=args.settle,
        progress=say,
        report=say,
        llm=llm,
        context=args.context,
    )

    result.context = context
    write_summary(result, llm.api_key if llm else "")
    if args.json:
        print(json.dumps(result.as_dict(), indent=2))
    elif result.outcome == "ready":
        say(f"Ready after {int(result.elapsed)}s.")
        if result.llm and result.llm.completion_at is not None and result.llm.ready_at is not None:
            gap = result.llm.completion_at - result.llm.ready_at
            say(
                f"Kubernetes reported ready at {int(result.llm.ready_at)}s. The first real completion came at {int(result.llm.completion_at)}s ({gap:.0f}s later)."
            )
    elif result.outcome == "error":
        print(clean(f"kwait: {result.summary}"), file=sys.stderr)
    else:
        headline = "Failed" if result.outcome == "failed" else f"Timed out after {int(result.elapsed)}s"
        say(f"{headline}: {result.kind.lower()}/{result.name} ({result.summary})")
        say(format_causes(result.causes))
    return result.exit_code


def run() -> None:
    sys.exit(main())
