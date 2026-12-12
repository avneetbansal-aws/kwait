"""Thin read-only wrapper around the kubectl command line."""

from __future__ import annotations

import json
import math
import subprocess  # nosec B404 # kubectl is run with argument lists only
import time
from typing import Callable, Optional

from .sanitize import clean

Runner = Callable[[list], "tuple[int, str, str]"]

CALL_LIMIT = 60.0  # seconds one kubectl call may take when no deadline is set


class KubectlError(Exception):
    """kubectl failed or returned something that is not JSON."""

    def __init__(self, message: str, not_found: bool = False, deadline: bool = False):
        super().__init__(message)
        self.not_found = not_found
        self.deadline = deadline


def _subprocess_runner(argv: list, timeout: float = CALL_LIMIT) -> "tuple[int, str, str]":
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)  # nosec B603 # argument list, no shell
    except FileNotFoundError:
        raise KubectlError("kubectl was not found on PATH")
    except subprocess.TimeoutExpired:
        raise KubectlError(f"kubectl did not answer within {timeout:.0f} seconds", deadline=timeout < CALL_LIMIT)
    return proc.returncode, proc.stdout, proc.stderr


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

    def get(self, *args: str, namespace: Optional[str] = None) -> dict:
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
            rc, out, err = _subprocess_runner(argv, limit) if self._own_runner else self.runner(argv)
        except KubectlError as exc:
            if exc.deadline:
                self.deadline_hits += 1
            raise
        if rc != 0:
            text = (err or out).strip()
            raise KubectlError(text or "kubectl failed", not_found="NotFound" in text)
        try:
            data = json.loads(out)
        except ValueError:
            raise KubectlError("kubectl did not return JSON")
        if not isinstance(data, dict):
            raise KubectlError("kubectl did not return a JSON object")
        return data

    def items(self, *args: str, namespace: Optional[str] = None) -> list:
        """Like get, but returns [] when the list cannot be read (for example RBAC)."""
        try:
            items = self.get(*args, namespace=namespace).get("items", [])
        except KubectlError:
            return []
        return [item for item in items if isinstance(item, dict)] if isinstance(items, list) else []
