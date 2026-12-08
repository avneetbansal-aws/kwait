"""Thin read-only wrapper around the kubectl command line."""

from __future__ import annotations

import json
import subprocess
from typing import Callable, Optional

Runner = Callable[[list], "tuple[int, str, str]"]


class KubectlError(Exception):
    """kubectl failed or returned something that is not JSON."""

    def __init__(self, message: str, not_found: bool = False):
        super().__init__(message)
        self.not_found = not_found


def _subprocess_runner(argv: list) -> "tuple[int, str, str]":
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=60)
    except FileNotFoundError:
        raise KubectlError("kubectl was not found on PATH")
    except subprocess.TimeoutExpired:
        raise KubectlError("kubectl did not answer within 60 seconds")
    return proc.returncode, proc.stdout, proc.stderr


class Kube:
    """Runs `kubectl get ... -o json`. Nothing here changes the cluster."""

    def __init__(self, context: Optional[str] = None, runner: Optional[Runner] = None):
        self.context = context
        self.runner = runner or _subprocess_runner

    def get(self, *args: str, namespace: Optional[str] = None) -> dict:
        argv = ["kubectl"]
        if self.context:
            argv += ["--context", self.context]
        if namespace:
            argv += ["-n", namespace]
        argv += ["get", *args, "-o", "json"]
        rc, out, err = self.runner(argv)
        if rc != 0:
            text = (err or out).strip()
            raise KubectlError(text or "kubectl failed", not_found="NotFound" in text)
        try:
            return json.loads(out)
        except ValueError:
            raise KubectlError("kubectl did not return JSON")

    def items(self, *args: str, namespace: Optional[str] = None) -> list:
        """Like get, but returns [] when the list cannot be read (for example RBAC)."""
        try:
            return self.get(*args, namespace=namespace).get("items", [])
        except KubectlError:
            return []
