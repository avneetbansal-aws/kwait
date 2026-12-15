"""Thin read-only wrapper around the kubectl command line."""

from __future__ import annotations

import json
import math
import os
import re
import subprocess  # nosec B404 # kubectl is run with argument lists only
import time
from typing import Callable, Optional

from .sanitize import clean

Runner = Callable[[list], "tuple[int, str, str]"]

NOT_FOUND = re.compile(r'^Error from server \(NotFound\): (\S+) "([^"]+)" not found', re.M)

CALL_LIMIT = 60.0  # seconds one kubectl call may take when no deadline is set
HIDDEN_ENV: set = set()  # names of environment variables that child processes must not inherit (the API key)
# Options kwait itself passes to `kubectl get`. A value that follows one of the value options may start with a dash.
_FLAGS = {"-A", "--ignore-not-found"}
_VALUE_FLAGS = {"-l", "-f", "--field-selector"}


def child_env() -> Optional[dict]:
    """The environment for kubectl, helm and port-forward: the inherited one without the hidden variables."""
    if not HIDDEN_ENV:
        return None
    return {k: v for k, v in os.environ.items() if k not in HIDDEN_ENV}


def check_args(args: tuple) -> None:
    """Refuse a positional value that starts with a dash, so cluster text cannot turn into a kubectl option."""
    follows_option = False
    for arg in args:
        if follows_option:
            follows_option = False
        elif arg in _VALUE_FLAGS:
            follows_option = True
        elif arg.startswith("-") and arg not in _FLAGS:
            raise KubectlError(f"refusing to pass {clean(arg)!r} to kubectl: a name must not start with a dash")


class KubectlError(Exception):
    """kubectl failed or returned something that is not JSON."""

    def __init__(self, message: str, not_found: bool = False, deadline: bool = False):
        super().__init__(message)
        self.not_found = not_found
        self.deadline = deadline


def _subprocess_runner(argv: list, timeout: float = CALL_LIMIT) -> "tuple[int, str, str]":
    try:
        proc = subprocess.run(  # nosec B603 # argument list, no shell
            argv, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, env=child_env()
        )
    except FileNotFoundError:
        raise KubectlError(f"{argv[0]} was not found on PATH")
    except subprocess.TimeoutExpired:
        raise KubectlError(f"kubectl did not answer within {timeout:.0f} seconds", deadline=timeout < CALL_LIMIT)
    return proc.returncode, proc.stdout or "", proc.stderr or ""


class Kube:
    """Runs `kubectl get ... -o json`. Nothing here changes the cluster.

    With a deadline set, every call is limited to the time left: kubectl gets --request-timeout, the process is
    stopped when the time is up, and no call starts after the deadline.
    """

    def __init__(self, context: Optional[str] = None, runner: Optional[Runner] = None):
        self.context = context
        self.runner = runner or _subprocess_runner
        self._own_runner = runner is None
        self.deadline: Optional[tuple] = None  # (clock, time at which calls stop)
        self.deadline_hits = 0  # calls stopped or refused because of the deadline

    def set_deadline(self, at: Optional[float], clock: Callable[[], float] = time.monotonic) -> None:
        self.deadline = None if at is None else (clock, at)

    def current_context(self) -> str:
        """The context kubectl will use: --context when given, else `kubectl config current-context`. Read only."""
        if self.context:
            return self.context
        argv = ["kubectl", "config", "current-context"]
        try:
            rc, out, _ = _subprocess_runner(argv, 10.0) if self._own_runner else self.runner(argv)
        except KubectlError:
            return ""
        return clean(out).strip() if rc == 0 else ""

    def clone(self) -> "Kube":
        """A new Kube with the same context and runner, so each wait can keep its own deadline."""
        return Kube(context=self.context, runner=None if self._own_runner else self.runner)

    def _run(self, args: tuple, namespace: Optional[str]) -> "tuple[int, str, str]":
        check_args(args)
        argv = ["kubectl"]
        if self.context:
            argv += ["--context", self.context]
        if namespace:
            argv += ["-n", namespace]
        limit = CALL_LIMIT
        if self.deadline:
            clock, at = self.deadline
            left = at - clock()
            if left <= 0:
                self.deadline_hits += 1
                raise KubectlError("the --timeout deadline has passed", deadline=True)
            limit = min(CALL_LIMIT, left)
            argv.append(f"--request-timeout={max(1, math.ceil(limit))}s")
        argv += ["get", *args, "-o", "json"]
        try:
            return _subprocess_runner(argv, limit) if self._own_runner else self.runner(argv)
        except KubectlError as exc:
            if exc.deadline:
                self.deadline_hits += 1
            raise

    def get(self, *args: str, namespace: Optional[str] = None) -> dict:
        rc, out, err = self._run(args, namespace)
        if rc != 0:
            text = (err or out).strip()
            raise KubectlError(text or "kubectl failed", not_found="NotFound" in text)
        try:
            data = json.loads(out)
        except (ValueError, TypeError):
            raise KubectlError("kubectl did not return JSON")
        if not isinstance(data, dict):
            raise KubectlError("kubectl did not return a JSON object")
        return data

    def get_file(self, path: str, namespace: Optional[str] = None) -> "tuple[list, list]":
        """Read the live objects named in a manifest with `kubectl get -f PATH -o json`.

        Returns (objects, missing). `missing` holds kind/name text for objects the manifest names that the cluster
        does not have. An empty manifest gives ([], []). Any other kubectl error is raised.
        """
        rc, out, err = self._run(("-f", path), namespace)
        err = err or ""
        if rc != 0 and "no objects passed to get" in err:
            return [], []
        try:
            data = json.loads(out) if out.strip() else None
        except ValueError:
            data = None
        found: list = []
        if isinstance(data, dict):
            items = data.get("items") if data.get("kind") == "List" else [data]
            found = [i for i in items if isinstance(i, dict)] if isinstance(items, list) else []
        missing = [f"{kind}/{name}" for kind, name in NOT_FOUND.findall(err)]
        if rc != 0:
            other = [line for line in err.splitlines() if line.strip() and not NOT_FOUND.match(line)]
            if other or not (found or missing):
                raise KubectlError("\n".join(other) or out.strip() or "kubectl failed")
            if missing and not found:
                # Seen on kind v1.30 to v1.37: when one object is missing, kubectl prints none of the others. Read the
                # objects that exist with --ignore-not-found, which leaves the missing ones out without an error.
                return self.get_file_existing(path, namespace), missing
        return found, missing

    def get_file_existing(self, path: str, namespace: Optional[str] = None) -> list:
        rc, out, err = self._run(("-f", path, "--ignore-not-found"), namespace)
        if rc != 0:
            raise KubectlError((err or out).strip() or "kubectl failed")
        try:
            data = json.loads(out) if out.strip() else None
        except ValueError:
            raise KubectlError("kubectl did not return JSON")
        if not isinstance(data, dict):
            return []
        items = data.get("items") if data.get("kind") == "List" else [data]
        return [i for i in items if isinstance(i, dict)] if isinstance(items, list) else []

    def helm_manifest(self, release: str, namespace: str) -> str:
        """The manifest of an installed release, from `helm get manifest`. Read only."""
        argv = ["helm", "get", "manifest", release, "--namespace", namespace]
        if self.context:
            argv += ["--kube-context", self.context]
        rc, out, err = _subprocess_runner(argv, CALL_LIMIT) if self._own_runner else self.runner(argv)
        if rc != 0:
            raise KubectlError((err or out).strip() or "helm failed", not_found="not found" in (err or ""))
        return out

    def items(self, *args: str, namespace: Optional[str] = None) -> list:
        """Like get, but returns [] when the list cannot be read (for example RBAC)."""
        try:
            items = self.get(*args, namespace=namespace).get("items", [])
        except KubectlError:
            return []
        return [item for item in items if isinstance(item, dict)] if isinstance(items, list) else []
