"""The wait loop. Time and output are injectable so tests run without sleeping."""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Callable, Optional

from .diagnose import Cause, diagnose, endpoint_problems
from .kube import Kube, KubectlError
from .llm import LlmConfig, LlmReport, PortForward, api_base
from .llm import probe as llm_probe_default
from .sanitize import clean
from .status import (
    BUILTIN_GROUPS,
    ENDPOINT_KINDS,
    FAILED,
    PROGRESSING,
    READY,
    WORKLOAD_KINDS,
    api_group,
    builtin_without_rule,
    evaluate,
    judgeable,
    single_resource_rule,
)

EXIT_READY, EXIT_FAILED, EXIT_TIMEOUT, EXIT_ERROR = 0, 1, 2, 3
POLL_FAILURES = 3  # failed polls in a row, after the resource was seen, that end the wait with exit 3

# Causes that will not fix themselves. Used only with --fail-fast.
TERMINAL_CODES = {
    "llm-auth",
    "image-pull",
    "config-error",
    "quota-exceeded",
    "webhook-denied",
    "policy-denied",
    "pod-security",
    "oom-killed",
    "resource-unobtainable",
}


@dataclass
class Result:
    outcome: str  # ready, failed, timeout, error
    exit_code: int
    kind: str = ""
    name: str = ""
    namespace: str = ""
    summary: str = ""
    elapsed: float = 0.0
    causes: list = field(default_factory=list)
    llm: Optional[LlmReport] = None
    context: str = ""

    def as_dict(self) -> dict:
        data = {
            "outcome": self.outcome,
            "exit_code": self.exit_code,
            "kind": self.kind,
            "name": self.name,
            "namespace": self.namespace,
            "context": clean(self.context),
            "summary": clean(self.summary),
            "elapsed_seconds": round(self.elapsed, 1),
            "causes": [c.as_dict() for c in self.causes],
        }
        if self.llm is not None:
            data["llm"] = self.llm.as_dict()
        return data


def format_causes(causes: list, limit: int = 3) -> str:
    if not causes:
        return "No known cause found. Run kubectl describe on the resource and its pods for more detail."
    lines = []
    for i, cause in enumerate(causes[:limit]):
        label = "Most likely cause" if i == 0 else f"Also possible ({i + 1})"
        pods = f" [{len(cause.pods)} pod{'s' if len(cause.pods) != 1 else ''}]" if cause.pods else ""
        lines.append(f"{label}: {cause.title}{pods}")
        lines.append(f"  Evidence: {cause.evidence}")
    if len(causes) > limit:
        lines.append(f"  ({len(causes) - limit} more cause(s) not shown, use --json to list all)")
    return "\n".join(lines)


# From best to worst. A failure is a verdict, a timeout is not, and a resource that could not be read at all
# (not found, kubectl error) outranks both because the check itself did not run.
SEVERITY = {"ready": 0, "timeout": 1, "failed": 2, "error": 3}


@dataclass
class Target:
    kind: str
    name: str
    namespace: str
    spec: str  # what to pass to kubectl get
    missing: bool = False


@dataclass
class MultiResult:
    outcome: str = "error"
    exit_code: int = EXIT_ERROR
    summary: str = ""
    elapsed: float = 0.0
    context: str = ""
    results: list = field(default_factory=list)  # one Result per resource, in manifest order
    skipped: list = field(default_factory=list)  # kind/name of objects kwait cannot judge

    def as_dict(self) -> dict:
        return {
            "outcome": self.outcome,
            "exit_code": self.exit_code,
            "context": clean(self.context),
            "summary": clean(self.summary),
            "elapsed_seconds": round(self.elapsed, 1),
            "resources": [r.as_dict() for r in self.results],
            "skipped": [clean(s) for s in self.skipped],
        }


def kubectl_spec(obj: dict) -> str:
    """The kind/name text for kubectl get. Custom resources carry version and group, so the kind is not ambiguous."""
    kind = str(obj.get("kind", ""))
    name = str((obj.get("metadata") or {}).get("name", ""))
    group = api_group(obj)
    if group and group not in BUILTIN_GROUPS:
        return f"{kind}.{str(obj['apiVersion']).rpartition('/')[2]}.{group}/{name}"
    return f"{kind}/{name}"


# Built-in kinds that have no namespace. Only used for an object that kubectl reported as not found, because a live
# object that exists tells its own scope: kubectl returns metadata.namespace for every namespaced object.
CLUSTER_KINDS = frozenset(
    {
        "apiservice",
        "certificatesigningrequest",
        "clusterrole",
        "clusterrolebinding",
        "componentstatus",
        "csidriver",
        "csinode",
        "customresourcedefinition",
        "ingressclass",
        "mutatingwebhookconfiguration",
        "namespace",
        "node",
        "persistentvolume",
        "priorityclass",
        "runtimeclass",
        "storageclass",
        "validatingadmissionpolicy",
        "validatingadmissionpolicybinding",
        "validatingwebhookconfiguration",
        "volumeattachment",
    }
)


@dataclass
class Doc:
    """One document of a rendered manifest: the text and what its metadata names."""

    text: str
    kind: str = ""
    name: str = ""
    namespace: str = ""


def _scalar(value: str) -> str:
    value = value.split(" #")[0].strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
        value = value[1:-1]
    return value


def parse_manifest(text: str) -> list:
    """Split a rendered manifest (`helm get manifest`, or a file) into documents and read kind, name and namespace.

    This is a line reader for the shape Helm and kubectl write, with no YAML library: a top-level `kind:` and a
    `metadata:` block whose own children are indented. Anything else leaves the field empty.
    """
    docs, chunk = [], []
    for line in text.splitlines():
        if line.rstrip() == "---" or line.startswith("--- "):
            docs.append(chunk)
            chunk = []
        else:
            chunk.append(line)
    docs.append(chunk)
    out = []
    for lines in docs:
        if not any(ln.strip() and not ln.lstrip().startswith("#") for ln in lines):
            continue
        doc = Doc("\n".join(lines) + "\n")
        in_meta, indent = False, None
        for ln in lines:
            if not ln.strip() or ln.lstrip().startswith("#"):
                continue
            if not ln[0].isspace():
                in_meta = ln.startswith("metadata:")
                indent = None
                if ln.startswith("kind:"):
                    doc.kind = _scalar(ln[5:])
                continue
            if in_meta:
                if indent is None:
                    indent = len(ln) - len(ln.lstrip())
                if len(ln) - len(ln.lstrip()) != indent:
                    continue
                key, _, value = ln.strip().partition(":")
                if key == "name" and not doc.name:
                    doc.name = _scalar(value)
                elif key == "namespace" and not doc.namespace:
                    doc.namespace = _scalar(value)
        out.append(doc)
    return out


def missing_namespace(text: str, docs: list, default: str) -> str:
    """The namespace of an object kubectl reported as not found: the one its manifest names, else `default`.

    A cluster-scoped kind without a namespace gets none. `text` is kubectl's kind/name text.
    """
    kind, _, name = text.partition("/")
    kind = kind.lower().split(".")[0]
    for d in docs:
        dk = d.kind.lower()
        if d.name == name and (dk == kind or dk + "s" == kind or dk + "es" == kind or dk[:-1] + "ies" == kind):
            if d.namespace:
                return d.namespace
            return "" if dk in CLUSTER_KINDS else default
    return default


def split_objects(objects: list, missing: list, namespace: str, docs: Optional[list] = None) -> "tuple[list, list]":
    """Turn the objects of a manifest into wait targets and the list of skipped kinds.

    Each object keeps the namespace it has in the cluster. An object with none is cluster-scoped and gets none.
    `namespace` applies only to objects that kubectl did not find and whose manifest names no namespace.
    """
    targets, skipped = [], []
    for obj in objects:
        meta = obj.get("metadata") if isinstance(obj.get("metadata"), dict) else {}
        label = f"{obj.get('kind', '?')}/{meta.get('name', '?')}"
        if not judgeable(obj):
            skipped.append(label)
            continue
        targets.append(
            Target(
                str(obj.get("kind", "")),
                str(meta.get("name", "")),
                str(meta.get("namespace") or ""),
                kubectl_spec(obj),
            )
        )
    for text in missing:
        kind, _, name = text.partition("/")
        targets.append(Target(kind, name, missing_namespace(text, docs or [], namespace), text, missing=True))
    return targets, skipped


def overall(results: list) -> "tuple[str, int]":
    worst = max(results, key=lambda r: SEVERITY.get(r.outcome, 3))
    return worst.outcome, worst.exit_code


def label_of(r: Result) -> str:
    return f"{r.kind.lower()}/{r.name}"


def wait_many(
    kube: Kube,
    targets: list,
    namespace: str,
    progress: Callable[[str], None] = lambda line: None,
    report: Callable[[str], None] = lambda text: None,
    **options,
) -> list:
    """Wait for every target at the same time, each with the full --timeout. Returns one Result per target."""
    lock = threading.Lock()
    results: list = [None] * len(targets)

    def say(fn: Callable[[str], None], text: str) -> None:
        with lock:
            fn(text)

    def run(i: int, t: Target) -> None:
        if t.missing:
            results[i] = Result("error", EXIT_ERROR, t.kind, t.name, t.namespace, f"{t.spec} not found")
            say(progress, clean(f"[0s] {t.kind.lower()}/{t.name}: not found"))
            return
        label = f"{t.kind.lower()}/{t.name}"
        try:
            res = wait(
                kube.clone() if hasattr(kube, "clone") else kube,
                t.spec,
                t.namespace,
                progress=lambda line: say(progress, line),
                report=lambda text: say(report, f"{label}: {text}"),
                **options,
            )
        except Exception as exc:  # one broken resource must not hide the others
            res = Result("error", EXIT_ERROR, summary=clean(f"unexpected error: {exc}"))
        res.kind, res.name, res.namespace = res.kind or t.kind, res.name or t.name, res.namespace or t.namespace
        results[i] = res

    threads = [threading.Thread(target=run, args=(i, t), daemon=True) for i, t in enumerate(targets)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    return results


def combine(results: list, skipped: list, context: str = "") -> MultiResult:
    """One verdict for several resources: the worst outcome wins the exit code."""
    out = MultiResult(results=results, skipped=skipped, context=context)
    if not results:
        out.summary = "no resource that kwait can wait for was found"
        if skipped:
            out.summary += " (skipped: " + ", ".join(skipped) + ")"
        return out
    out.outcome, out.exit_code = overall(results)
    out.elapsed = max(r.elapsed for r in results)
    bad = [label_of(r) for r in results if r.outcome != "ready"]
    ready = len(results) - len(bad)
    if bad:
        out.summary = f"{ready} of {len(results)} resources ready; not ready: " + ", ".join(bad)
    else:
        out.summary = f"{len(results)} resources ready" if len(results) != 1 else "1 resource ready"
    return out


def format_multi(m: MultiResult) -> str:
    """The closing text for several resources: one line per resource, then the causes of each one that is not ready."""
    lines = []
    if m.outcome == "ready":
        lines.append(f"Ready after {int(m.elapsed)}s: {m.summary}.")
    elif m.outcome == "timeout":
        lines.append(f"Timed out after {int(m.elapsed)}s: {m.summary}.")
    elif m.outcome == "failed":
        lines.append(f"Failed: {m.summary}.")
    else:
        lines.append(f"Could not check every resource: {m.summary}.")
    for r in m.results:
        lines.append(f"  {r.outcome:8} {label_of(r)}  ({r.summary})")
    for r in m.results:
        if r.outcome in ("failed", "timeout"):
            lines.append(f"{label_of(r)}:")
            lines.extend("  " + line for line in format_causes(r.causes).split("\n"))
    return "\n".join(lines)


FLIP_MIN = 2


def flapping_cause(flips: int) -> Cause:
    evidence = f"readiness went from ready to not ready {flips} times during the wait and never stayed ready"
    return Cause("probe-failing", "The readiness probe is failing", evidence, [])


def restart_counts(kube: Kube, obj: dict, namespace: str) -> dict:
    """Map of pod/container to restart count for the pods of this resource."""
    if obj.get("kind") == "Pod":
        pods = [obj]
    else:
        match = ((obj.get("spec") or {}).get("selector") or {}).get("matchLabels") or {}
        if not match:
            return {}
        pods = kube.items("pods", "-l", ",".join(f"{k}={v}" for k, v in sorted(match.items())), namespace=namespace)
    counts = {}
    for p in pods:
        st = p.get("status") or {}
        for cs in (st.get("initContainerStatuses") or []) + (st.get("containerStatuses") or []):
            counts[f"{p['metadata']['name']}/{cs.get('name')}"] = int(cs.get("restartCount") or 0)
    return counts


def wait(
    kube: Kube,
    resource: str,
    namespace: str,
    timeout: float = 300.0,
    interval: float = 2.0,
    stall: float = 30.0,
    endpoints: bool = False,
    fail_fast: bool = False,
    progress: Callable[[str], None] = lambda line: None,
    report: Callable[[str], None] = lambda text: None,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
    settle: float = 10.0,
    llm: Optional[LlmConfig] = None,
    llm_probe: Callable = llm_probe_default,
    forward_factory: Callable = PortForward,
    context: Optional[str] = None,
    progress_timeout: float = 0.0,
) -> Result:
    forward_holder: list = []
    if hasattr(kube, "set_deadline"):
        # No kubectl call may run past the timeout plus a short grace period for the final explanation.
        kube.set_deadline(clock() + timeout + deadline_grace(timeout), clock)
    try:
        return _wait(
            kube,
            resource,
            namespace,
            timeout,
            interval,
            stall,
            endpoints,
            fail_fast,
            progress,
            report,
            clock,
            sleep,
            llm,
            llm_probe,
            forward_factory,
            context,
            forward_holder,
            settle,
            progress_timeout,
        )
    finally:
        if hasattr(kube, "set_deadline"):
            kube.set_deadline(None)
        if forward_holder:
            forward_holder[0].stop()


def deadline_grace(timeout: float) -> float:
    """Seconds after --timeout that kubectl calls may still use to explain the timeout."""
    return min(10.0, max(2.0, timeout * 0.1))


def _wait(
    kube,
    resource,
    namespace,
    timeout,
    interval,
    stall,
    endpoints,
    fail_fast,
    progress,
    report,
    clock,
    sleep,
    llm,
    llm_probe,
    forward_factory,
    context,
    forward_holder,
    settle,
    progress_timeout=0.0,
) -> Result:
    llm_report = LlmReport() if llm else None
    llm_causes: list = []
    start = clock()
    last_key: Optional[str] = None
    last_change = start
    diagnosed_key: Optional[str] = None
    result = Result("error", EXIT_ERROR, namespace=namespace, llm=llm_report)
    obj: dict = {}
    ready_since: Optional[float] = None
    restart_snapshot: dict = {}
    last_causes: list = []  # the most recent non-empty explanation, kept for the final result
    was_ready = False  # whether the resource looked ready on the previous poll
    flips = 0  # times it went from ready to not ready, to explain a resource that never stays ready

    failed_polls = 0  # kubectl get failures in a row since the resource was first seen
    while True:
        elapsed = clock() - start
        try:
            obj = kube.get(resource, namespace=namespace)
            failed_polls = 0
        except KubectlError as exc:
            if exc.deadline and obj:
                result.outcome, result.exit_code = "timeout", EXIT_TIMEOUT
                result.causes = last_causes
                result.elapsed = clock() - start
                return result
            failed_polls += 1
            if obj and failed_polls < POLL_FAILURES:
                # A dropped connection, throttling or a replaced object. Keep the last state and poll again.
                if clock() - start >= timeout:
                    result.outcome, result.exit_code = "timeout", EXIT_TIMEOUT
                    result.causes = last_causes
                    result.elapsed = clock() - start
                    return result
                sleep(max(0.0, min(interval, timeout - (clock() - start))))
                continue
            result.summary = clean(exc)
            result.elapsed = elapsed
            return result
        kind = obj.get("kind", "")
        name = (obj.get("metadata") or {}).get("name", resource)
        result.kind, result.name = kind, name
        st = evaluate(obj)
        if builtin_without_rule(obj):
            # A built-in kind with no rule: judge it where kwait knows what ready means, else do not wait for nothing.
            st = single_resource_rule(obj)
            if st is None:
                result.summary = f"kwait has no readiness rule for {kind or resource}, so there is nothing to wait for"
                result.elapsed = elapsed
                return result
        summary = st.summary
        state = st.state
        pods_ready = state == READY

        if endpoints and kind in ENDPOINT_KINDS and state == READY:
            missing = endpoint_problems(kube, obj, namespace)
            if missing:
                state = PROGRESSING
                summary += ", no ready endpoints for Service " + ", ".join(s for s, _ in missing)

        # A pod that crashes and restarts is "available" for a moment between crashes. Only accept ready after the
        # resource stayed ready, with no new container restarts, for the settle period.
        settle_for = settle
        if kind in WORKLOAD_KINDS:
            settle_for = max(settle, float((obj.get("spec") or {}).get("minReadySeconds") or 0))
        flips += was_ready and state != READY
        was_ready = state == READY
        settling = False
        capped = False
        if (
            state == READY
            and settle_for > 0
            and (kind in WORKLOAD_KINDS or kind == "Pod" and (obj.get("status") or {}).get("phase") == "Running")
        ):
            restarts = restart_counts(kube, obj, namespace)
            restarted = any(restarts.get(k, 0) > v for k, v in restart_snapshot.items())
            if ready_since is None or restarted:
                ready_since, restart_snapshot = clock(), restarts
            else:
                restart_snapshot.update({k: v for k, v in restarts.items() if k not in restart_snapshot})
            # When --timeout is shorter than the settle period, the settle period is cut to --timeout. A resource that
            # was ready from the first poll then ends as ready at the timeout instead of as a timeout.
            if settle_for > timeout:
                settle_for, capped = timeout, True
            if clock() - ready_since < settle_for:
                settling = True
        elif state != READY:
            ready_since, restart_snapshot = None, {}
            if llm_report is not None:  # the resource stopped being ready, so the readiness gap starts over
                llm_report.ready_at = llm_report.completion_at = None

        llm_causes = []
        if llm and state == READY:
            if llm_report.ready_at is None:
                llm_report.ready_at = elapsed
            base = api_base(llm.url) if llm.url else ""
            if llm.service:
                if not forward_holder:
                    forward_holder.append(forward_factory(llm.service, namespace, context))
                    forward_holder[0].start()
                else:
                    forward_holder[0].ensure()
                base = api_base(forward_holder[0].url())
            rung = llm_probe(llm, base)
            llm_report.attempts += 1
            llm_report.base_url = base
            if rung.model:
                llm_report.model = rung.model
            if rung.ok:
                llm_report.reached = "completion"
                if llm_report.completion_at is None:  # keep the first completion; later probes only confirm it
                    llm_report.completion_at = clock() - start
                    llm_report.sample = rung.sample
                summary += f", LLM completion ok ({rung.model})"
            else:
                llm_report.completion_at = None  # a failure after a success starts the count again
                llm_report.reached = {"connect": "none", "models": "connect", "completion": "models"}[rung.stage]
                state = PROGRESSING
                llm_causes = [rung.cause] if rung.cause else []
                summary += f", LLM {rung.stage} failing ({rung.detail})"
                if llm.service and rung.stage == "connect" and forward_holder:
                    forward_holder[0].ensure(force=True)

        if settling and state == READY:
            state = PROGRESSING
            summary += f", checking that it stays ready for {settle_for:g}s"
            if capped:
                summary += " (--timeout is shorter than the settle period)"

        label = f"{kind.lower()}/{name}"
        key = f"{state}|{summary}"
        if key != last_key:
            progress(clean(f"[{int(elapsed)}s] {label}: {summary}"))
            last_key, last_change = key, clock()

        result.summary, result.elapsed = clean(summary), elapsed

        if state == READY:
            result.outcome, result.exit_code = "ready", EXIT_READY
            result.elapsed = clock() - start
            return result

        if state == FAILED:
            result.outcome, result.exit_code = "failed", EXIT_FAILED
            result.causes = diagnose(kube, obj, namespace, endpoints, pods_ready)
            return result

        def causes_now() -> list:
            found = list(llm_causes)
            if not llm_causes or not pods_ready:
                found += diagnose(kube, obj, namespace, endpoints, pods_ready)
            return sorted(found, key=lambda c: (c.rank, -c.weight))

        idle = clock() - last_change
        stalled = idle >= stall and diagnosed_key != key
        if stalled or (fail_fast and diagnosed_key != key and elapsed >= interval):
            causes = causes_now()
            if causes:
                last_causes = causes
            if fail_fast and causes and causes[0].code in TERMINAL_CODES:
                result.outcome, result.exit_code, result.causes = "failed", EXIT_FAILED, causes
                return result
            if stalled:
                diagnosed_key = key
                report(clean(f"No change for {int(idle)}s. " + format_causes(causes)))

        no_progress = progress_timeout > 0 and clock() - last_change >= progress_timeout
        if clock() - start >= timeout or no_progress:
            result.outcome, result.exit_code = "timeout", EXIT_TIMEOUT
            if no_progress and clock() - start < timeout:
                result.summary = clean(
                    f"{summary}, no change for {int(idle)}s, --progress-timeout {progress_timeout:g}"
                )
            # Between restarts a pod can be in a state where no rule matches, or the deadline can cut the last
            # look short. A cause printed during the wait is then still the best explanation.
            hits = getattr(kube, "deadline_hits", 0)
            final = causes_now()
            cut_short = getattr(kube, "deadline_hits", 0) > hits
            result.causes = last_causes if last_causes and (cut_short or not final) else final
            if not result.causes and flips >= FLIP_MIN:
                result.causes = [flapping_cause(flips)]
            result.elapsed = clock() - start
            return result
        sleep(max(0.0, min(interval, timeout - (clock() - start))))
