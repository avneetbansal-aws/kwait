"""Command line handling and process handling: --file namespaces and stdin, poll retries, option checks, signals."""

import io
import json
import os
import signal
import subprocess
import sys
import textwrap
import time

import pytest
from builders import FakeClock, deployment

from kwait import cli
from kwait.kube import Kube
from kwait.waiter import EXIT_ERROR, EXIT_READY, EXIT_TIMEOUT, wait

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(os.path.dirname(HERE), "src")
FAST = ["--timeout", "5", "--interval", "1", "--settle", "0"]
posix_only = pytest.mark.skipif(sys.platform == "win32", reason="needs POSIX signals and pipes")


def ready_deploy(name, ns):
    return {
        "apiVersion": "apps/v1",
        "kind": "Deployment",
        "metadata": {"name": name, "namespace": ns, "generation": 1},
        "spec": {"replicas": 1},
        "status": {
            "observedGeneration": 1,
            "replicas": 1,
            "updatedReplicas": 1,
            "availableReplicas": 1,
            "readyReplicas": 1,
        },
    }


def manifest_runner(files, targets):
    """Fake kubectl for --file. `files` maps a path to the live objects `kubectl get -f PATH` returns. A call that
    passes -n with objects that name another namespace gets the error text of kubectl (RequireNamespace)."""
    seen = []

    def run(argv):
        if argv[1:3] == ["config", "current-context"]:
            return 0, "kind-test\n", ""
        seen.append(argv)
        if "-f" in argv:
            items = files[argv[argv.index("-f") + 1]]
            if "-n" in argv:
                ns = argv[argv.index("-n") + 1]
                for o in items:
                    other = o["metadata"].get("namespace")
                    if other and other != ns:
                        return (
                            1,
                            "",
                            f'error: the namespace from the provided object "{other}" does not match the namespace "{ns}".',
                        )
            body = items[0] if len(items) == 1 else {"apiVersion": "v1", "kind": "List", "items": items}
            return 0, json.dumps(body), ""
        spec = argv[argv.index("get") + 1]
        ns = argv[argv.index("-n") + 1] if "-n" in argv else ""
        obj = targets.get((spec, ns))
        if obj is None:
            return 1, "", "Error from server (NotFound): not found"
        return 0, json.dumps(obj), ""

    run.seen = seen
    return run


# ---- #24 --file with a namespace in the manifest
def test_file_naming_a_namespace_is_read_without_the_default_namespace():
    objs = [ready_deploy("web", "prod")]
    run = manifest_runner({"app.yaml": objs}, {("Deployment/web", "prod"): objs[0]})
    assert cli.main(["--file", "app.yaml", *FAST], kube=Kube(runner=run)) == 0
    assert "-n" not in [a for argv in run.seen if "-f" in argv for a in argv]


def test_file_in_several_namespaces_is_read_without_the_default_namespace():
    objs = [ready_deploy("api", "team-a"), ready_deploy("worker", "team-b")]
    run = manifest_runner(
        {"o.yaml": objs}, {("Deployment/api", "team-a"): objs[0], ("Deployment/worker", "team-b"): objs[1]}
    )
    assert cli.main(["--file", "o.yaml", *FAST], kube=Kube(runner=run)) == 0


def test_file_with_explicit_namespace_still_passes_it():
    objs = [ready_deploy("web", "prod")]
    run = manifest_runner({"app.yaml": objs}, {("Deployment/web", "prod"): objs[0]})
    assert cli.main(["--file", "app.yaml", "-n", "prod", *FAST], kube=Kube(runner=run)) == 0
    assert ["-n", "prod"] == [a for argv in run.seen if "-f" in argv for a in argv if a in ("-n", "prod")]


# ---- #30 --file - reads the manifest from stdin
def test_file_dash_reads_stdin_once_and_passes_a_temporary_file(monkeypatch):
    objs = [ready_deploy("web", "prod")]
    paths, texts = [], []

    def run(argv):
        if argv[1:3] == ["config", "current-context"]:
            return 0, "kind-test\n", ""
        if "-f" in argv:
            path = argv[argv.index("-f") + 1]
            paths.append(path)
            with open(path, encoding="utf-8") as f:
                texts.append(f.read())
            return 0, json.dumps(objs[0]), ""
        return 0, json.dumps(objs[0]), ""

    monkeypatch.setattr(sys, "stdin", io.StringIO("kind: Deployment\n"))
    assert cli.main(["--file", "-", *FAST], kube=Kube(runner=run)) == 0
    assert texts == ["kind: Deployment\n"] and paths[0] != "-"
    assert not os.path.exists(paths[0])


def test_file_dash_with_a_missing_object_uses_the_same_saved_text(monkeypatch):
    web = ready_deploy("web", "prod")
    texts = []

    def run(argv):
        if argv[1:3] == ["config", "current-context"]:
            return 0, "kind-test\n", ""
        if "-f" in argv:
            with open(argv[argv.index("-f") + 1], encoding="utf-8") as f:
                texts.append(f.read())
            if "--ignore-not-found" in argv:
                return 0, json.dumps(web), ""
            return 1, "", 'Error from server (NotFound): deployments.apps "gone" not found'
        return 0, json.dumps(web), ""

    monkeypatch.setattr(sys, "stdin", io.StringIO("two documents\n"))
    assert cli.main(["--file", "-", *FAST], kube=Kube(runner=run)) == EXIT_ERROR
    assert texts == ["two documents\n", "two documents\n"]


def test_dash_is_allowed_only_for_file():
    parsed = cli.build_parser().parse_args(["--file", "-"])
    assert cli.dash_value(parsed) is None
    other = cli.build_parser().parse_args(["deploy/web", "--namespace=-"])
    assert "namespace" in cli.dash_value(other)
    helm = cli.build_parser().parse_args(["--helm=-"])
    assert "--helm" in cli.dash_value(helm)


# ---- #13 a failed poll after the resource was seen is retried
def scripted(*answers):
    """A runner whose answers for deployment/web come from `answers`: an object, or an error text. The last repeats."""
    state = {"n": 0}

    def run(argv):
        if argv[1:3] == ["config", "current-context"]:
            return 0, "kind-test\n", ""
        args = argv[argv.index("get") + 1 :]
        if args[0] != "deployment/web":
            return 0, json.dumps({"items": []}), ""
        answer = answers[min(state["n"], len(answers) - 1)]
        state["n"] += 1
        if isinstance(answer, str):
            return 1, "", answer
        return 0, json.dumps(answer), ""

    run.state = state
    return run


def poll(run, timeout=60):
    clock = FakeClock()
    return wait(
        Kube(runner=run),
        "deployment/web",
        "demo",
        timeout=timeout,
        interval=2,
        settle=0,
        clock=clock,
        sleep=clock.sleep,
    )


def test_one_failed_poll_after_the_resource_was_seen_is_retried():
    busy = deployment(available=0, updated=1)
    result = poll(scripted(busy, "Unable to connect to the server: EOF", deployment()))
    assert result.outcome == "ready" and result.exit_code == EXIT_READY


def test_not_found_after_the_resource_was_seen_is_retried():
    busy = deployment(available=0, updated=1)
    missing = 'Error from server (NotFound): deployments.apps "web" not found'
    assert poll(scripted(busy, missing, deployment())).exit_code == EXIT_READY


def test_three_failed_polls_in_a_row_end_with_exit_3():
    busy = deployment(available=0, updated=1)
    run = scripted(busy, "Unable to connect to the server: EOF")
    result = poll(run)
    assert result.outcome == "error" and result.exit_code == EXIT_ERROR
    assert "Unable to connect" in result.summary and run.state["n"] == 4


def test_failures_that_are_not_in_a_row_do_not_add_up():
    busy = deployment(available=0, updated=1)
    err = "Unable to connect to the server: EOF"
    assert poll(scripted(busy, err, busy, err, busy, err, deployment())).exit_code == EXIT_READY


def test_retries_stop_at_the_timeout():
    busy = deployment(available=0, updated=1)
    result = poll(scripted(busy, "Unable to connect to the server: EOF"), timeout=3)
    assert result.exit_code == EXIT_TIMEOUT


def test_not_found_at_the_start_still_ends_at_once():
    run = scripted('Error from server (NotFound): deployments.apps "web" not found')
    result = poll(run)
    assert result.exit_code == EXIT_ERROR and run.state["n"] == 1


# ---- #15 numeric options
@pytest.mark.parametrize(
    "flag", ["--timeout", "--interval", "--stall", "--settle", "--progress-timeout", "--llm-timeout"]
)
@pytest.mark.parametrize("value", ["nan", "inf", "-1"])
def test_bad_number_exits_3_and_names_the_option(capsys, flag, value):
    code = cli.main(["deploy/web", f"{flag}={value}"], kube=Kube(runner=scripted(deployment())))
    err = capsys.readouterr().err
    assert code == EXIT_ERROR and flag in err


@pytest.mark.parametrize("flag", ["--interval", "--llm-timeout"])
def test_zero_is_refused_where_it_cannot_work(capsys, flag):
    assert cli.main(["deploy/web", f"{flag}=0"], kube=Kube(runner=scripted(deployment()))) == EXIT_ERROR
    assert flag in capsys.readouterr().err


@pytest.mark.parametrize("flag", ["--stall", "--settle", "--progress-timeout"])
def test_zero_is_allowed_where_it_turns_a_check_off(flag):
    assert cli.main(["deployment/web", "--settle", "0", f"{flag}=0"], kube=Kube(runner=scripted(deployment()))) == 0


# ---- #26, #27, #25 in run()
def test_run_turns_ctrl_c_into_one_line_and_exit_130(monkeypatch, capsys):
    def interrupted():
        raise KeyboardInterrupt

    monkeypatch.setattr(cli, "main", interrupted)
    monkeypatch.setattr(signal, "signal", lambda *a: None)
    with pytest.raises(SystemExit) as exc:
        cli.run()
    assert exc.value.code == 130
    assert capsys.readouterr().err == "kwait: interrupted\n"


def test_run_installs_a_sigterm_handler_that_exits_143(monkeypatch):
    installed = {}
    monkeypatch.setattr(signal, "signal", lambda num, handler: installed.setdefault(num, handler))
    monkeypatch.setattr(cli, "main", lambda: 0)
    with pytest.raises(SystemExit):
        cli.run()
    with pytest.raises(SystemExit) as exc:
        installed[signal.SIGTERM](signal.SIGTERM, None)
    assert exc.value.code == 143


DRIVER = textwrap.dedent(
    """
    import functools, os, sys
    sys.path[:0] = [{src!r}, {tests!r}]
    from builders import Cluster, deployment
    from kwait import cli, waiter
    from kwait.llm import Rung

    marker = {marker!r}

    class Forward:
        def __init__(self, *a):
            pass
        def start(self):
            open(marker, "w").write("started")
        def ensure(self, *a, **k):
            pass
        def url(self):
            return "http://127.0.0.1:1"
        def stop(self):
            open(marker, "w").write("stopped")

    def probe(llm, base):
        return Rung("connect", False, detail="not yet")

    cli.Kube = lambda context=None: Cluster(deployment()).kube()
    cli.wait = functools.partial(waiter.wait, forward_factory=Forward, llm_probe=probe)
    sys.argv = ["kwait", "deploy/web", "--settle", "0", "--interval", "0.2", "--timeout", "60", "--llm-service", "svc/web:80"]
    cli.run()
    """
)


def start_driver(tmp_path):
    marker = tmp_path / "forward"
    code = DRIVER.format(src=SRC, tests=HERE, marker=str(marker))
    proc = subprocess.Popen(
        [sys.executable, "-c", code],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env={**os.environ, "PYTHONPATH": SRC},
    )
    for _ in range(100):
        if marker.exists() or proc.poll() is not None:
            break
        time.sleep(0.1)
    assert marker.read_text() == "started", proc.communicate()
    return proc, marker


@posix_only
def test_sigterm_stops_the_port_forward_and_exits_143(tmp_path):
    proc, marker = start_driver(tmp_path)
    proc.send_signal(signal.SIGTERM)
    _, err = proc.communicate(timeout=30)
    assert proc.returncode == 143 and "Traceback" not in err
    assert marker.read_text() == "stopped"


@posix_only
def test_sigint_prints_one_line_stops_the_port_forward_and_exits_130(tmp_path):
    proc, marker = start_driver(tmp_path)
    proc.send_signal(signal.SIGINT)
    _, err = proc.communicate(timeout=30)
    assert proc.returncode == 130 and "Traceback" not in err and "kwait: interrupted" in err
    assert marker.read_text() == "stopped"


@posix_only
def test_a_reader_that_closes_early_gives_exit_141_and_no_traceback():
    code = textwrap.dedent(
        f"""
        import sys
        sys.path.insert(0, {SRC!r})
        from kwait import cli
        def noisy():
            for i in range(100000):
                print("line", i, flush=True)
            return 0
        cli.main = noisy
        cli.run()
        """
    )
    proc = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    assert proc.stdout.readline().startswith("line")
    proc.stdout.close()
    err = proc.stderr.read()
    proc.wait(timeout=30)
    assert proc.returncode == 141 and "Traceback" not in err and err == ""
