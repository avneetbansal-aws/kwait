"""Command line entry point."""

from __future__ import annotations

import argparse
import json
import math
import os
import signal
import sys
import tempfile
from typing import Optional
from urllib.parse import urlparse

from . import __version__
from . import kube as kube_module
from .kube import Kube, KubectlError
from .llm import LlmConfig, sends_key_in_clear
from .preflight import preflight
from .sanitize import clean
from .summary import append as write_summary
from .waiter import (
    EXIT_ERROR,
    MultiResult,
    combine,
    format_causes,
    format_multi,
    parse_manifest,
    split_objects,
    wait,
    wait_many,
)

EPILOG = """exit codes:
  0  ready
  1  failed (the resource reported a failure, or --fail-fast found a cause that will not clear)
  2  timed out (--timeout passed, or --progress-timeout seconds went by with no change)
  3  could not run (resource not found, kubectl missing, bad arguments)
  130  interrupted with Ctrl-C
  141  the reader of standard output closed the pipe
  143  terminated by SIGTERM

With --file or --helm, kwait waits for every resource at once and the worst outcome sets the exit code:
3 (could not check), then 1 (failed), then 2 (timed out), then 0 (all ready).
"""


class _Parser(argparse.ArgumentParser):
    """Usage errors exit 3, the code for "could not run", so a typo in CI is not read as a timeout (exit 2)."""

    def error(self, message: str):
        self.print_usage(sys.stderr)
        self.exit(EXIT_ERROR, f"{self.prog}: error: {message}\n")


def build_parser() -> argparse.ArgumentParser:
    p = _Parser(
        prog="kwait",
        description="Wait until a Kubernetes resource is ready. When it is not, say why.",
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("resource", nargs="*", help="kind/name or kind name, for example deploy/web")
    p.add_argument(
        "-f",
        "--file",
        help="wait for every resource in a manifest file, or - for a manifest on stdin (read with kubectl get -f). "
        "Kinds kwait cannot judge are listed and skipped",
    )
    p.add_argument(
        "--helm",
        metavar="RELEASE",
        help="wait for every resource of a Helm release in --namespace (read with helm get manifest)",
    )
    p.add_argument("-n", "--namespace", default=None, help="namespace (default: default)")
    p.add_argument("--context", help="kubectl context (default: current context)")
    p.add_argument("--timeout", type=float, default=300, help="seconds to wait (default: 300)")
    p.add_argument(
        "--progress-timeout",
        type=float,
        default=0,
        metavar="SECONDS",
        help="stop with exit 2 when the observed state has not changed for this many seconds, whatever --timeout allows (default: 0, off)",
    )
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
    named += [("--file", None if args.file == "-" else args.file), ("--helm", args.helm)]
    for label, value in named:
        if value and value.startswith("-"):
            return f"{label} value {value!r} starts with a dash"
    return None


NUMBERS = [
    ("--timeout", "timeout", True),
    ("--progress-timeout", "progress_timeout", True),
    ("--interval", "interval", False),
    ("--stall", "stall", True),
    ("--settle", "settle", True),
    ("--llm-timeout", "llm_timeout", False),
]


def bad_number(args: argparse.Namespace) -> Optional[str]:
    """Name the first numeric option that is nan, infinite, negative, or zero where zero makes no sense."""
    for flag, attr, zero_ok in NUMBERS:
        value = getattr(args, attr)
        if not math.isfinite(value) or value < 0 or (value == 0 and not zero_ok):
            need = "0 or more" if zero_ok else "more than 0"
            return f"{flag} must be a number of seconds, {need} (got {value!r})"
    return None


def wait_for_manifest(args: argparse.Namespace, kube: Kube, say, context: str) -> MultiResult:
    """Read the resources from --file or --helm, wait for all of them, and combine the results."""
    tmps: list = []

    def save(text: str) -> str:
        # stdin can be read once and get_file may call kubectl twice, so the text is kept in a temporary file
        handle, name = tempfile.mkstemp(suffix=".yaml", prefix="kwait-helm-" if args.helm else "kwait-stdin-")
        tmps.append(name)
        with os.fdopen(handle, "w", encoding="utf-8") as f:
            f.write(text)
        return name

    docs: list = []
    try:
        path, text = args.file, ""
        if args.helm:
            text = kube.helm_manifest(args.helm, args.namespace)
        elif args.file == "-":
            text = sys.stdin.read()
        else:
            try:
                with open(args.file, encoding="utf-8") as f:
                    text = f.read()
            except (OSError, ValueError):
                text = ""
        docs = parse_manifest(text)
        if args.helm:
            # The release namespace finds the release. Each object has its own namespace from its manifest, and kubectl
            # refuses -n when an object names another one. So the objects that name a namespace are read without -n,
            # and -n goes only with the objects that name none (kubectl ignores it for cluster-scoped objects).
            named = [d for d in docs if d.namespace]
            unnamed = [d for d in docs if not d.namespace]
            groups = []
            for members, ns in ((named, None), (unnamed, args.namespace)):
                if members:
                    groups.append((save("---\n".join(d.text for d in members)), ns))
            if not groups:
                groups = [(save(text), args.namespace)]
            objects, missing = [], []
            for group_path, ns in groups:
                found, gone = kube.get_file(group_path, ns)
                objects += found
                missing += gone
        else:
            if args.file == "-":
                path = save(text)
            # Without -n, kubectl reads each object in the namespace its manifest names. With -n it requires them all in it.
            objects, missing = kube.get_file(path, args.namespace_given)
    except KubectlError as exc:
        return MultiResult(summary=clean(exc), context=context)
    finally:
        for name in tmps:
            os.unlink(name)
    targets, skipped = split_objects(objects, missing, args.namespace, docs)
    if skipped:
        say("Skipped, kwait has no readiness rule for: " + ", ".join(skipped))
    if not targets:
        return combine([], skipped, context)
    results = wait_many(
        kube,
        targets,
        args.namespace,
        timeout=args.timeout,
        interval=args.interval,
        stall=args.stall,
        progress_timeout=args.progress_timeout,
        endpoints=args.endpoints,
        fail_fast=args.fail_fast,
        settle=args.settle,
        progress=say,
        report=say,
        context=args.context,
    )
    return combine(results, skipped, context)


def _safe_streams() -> None:
    """Printing cluster text must not raise on a console or pipe that cannot encode it (for example cp1252)."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")  # type: ignore[union-attr]
        except (AttributeError, ValueError, OSError):
            pass


def main(argv: Optional[list] = None, kube: Optional[Kube] = None) -> int:
    _safe_streams()
    parser = build_parser()
    args = parser.parse_args(argv)
    problem = dash_value(args)
    if problem:
        print(f"kwait: {problem}. Values passed to kubectl must not start with -", file=sys.stderr)
        return EXIT_ERROR
    problem = bad_number(args)
    if problem:
        print(f"kwait: {problem}", file=sys.stderr)
        return EXIT_ERROR
    args.namespace_given = args.namespace
    args.namespace = args.namespace or "default"
    many = bool(args.file or args.helm)
    if not many and not args.resource:
        parser.error("the following arguments are required: resource, or --file, or --helm")
    if many and (args.resource or (args.file and args.helm) or args.llm_url or args.llm_service):
        print(
            "kwait: --file and --helm cannot be combined with a resource, with each other, or with the --llm options",
            file=sys.stderr,
        )
        return EXIT_ERROR
    if len(args.resource) > 2:
        print("kwait: give one resource, for example deploy/web", file=sys.stderr)
        return EXIT_ERROR
    resource = ""
    if args.resource:
        resource = args.resource[0] if len(args.resource) == 1 else f"{args.resource[0]}/{args.resource[1]}"
    if args.llm_url and urlparse(args.llm_url).scheme not in ("http", "https"):
        print("kwait: --llm-url must start with http:// or https://", file=sys.stderr)
        return EXIT_ERROR
    if args.llm_url and args.llm_service:
        print("kwait: use either --llm-url or --llm-service, not both", file=sys.stderr)
        return EXIT_ERROR
    llm = None
    if args.llm_url or args.llm_service:
        key = ""
        if args.api_key_env:
            key = os.environ.get(args.api_key_env, "")
            kube_module.HIDDEN_ENV.add(args.api_key_env)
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

    if many:
        multi = wait_for_manifest(args, kube, say, context or "")
        if args.json:
            print(json.dumps(multi.as_dict(), indent=2))
        elif not multi.results:
            print(clean(f"kwait: {multi.summary}"), file=sys.stderr)
        else:
            say(format_multi(multi))
        return multi.exit_code

    result = wait(
        kube,
        resource,
        args.namespace,
        timeout=args.timeout,
        interval=args.interval,
        stall=args.stall,
        progress_timeout=args.progress_timeout,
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


def terminate(signum, frame) -> None:
    """SIGTERM ends the run like an exit, so the finally blocks stop kubectl port-forward and remove temp files."""
    raise SystemExit(143)


def run() -> None:
    signal.signal(signal.SIGTERM, terminate)
    try:
        code = main()
        sys.stdout.flush()
    except KeyboardInterrupt:
        print("kwait: interrupted", file=sys.stderr)
        code = 130
    except BrokenPipeError:
        # The reader of stdout (head, grep -m1) went away. Point stdout at devnull so the exit flush stays quiet.
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        code = 141
    sys.exit(code)
