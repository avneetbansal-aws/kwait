"""The kubectl context is the first line of output and a field of the JSON result."""

import json

from builders import NS, Cluster, deployment

from kwait import cli
from kwait.kube import Kube


def test_first_output_line_names_the_current_context(capsys):
    cluster = Cluster(deployment())
    cluster.context = "arn:aws:eks:eu-west-1:111122223333:cluster/test"
    cli.main(["deployment/web", "-n", NS, "--settle", "0"], kube=cluster.kube())
    out = capsys.readouterr().out.splitlines()
    assert out[0] == "Context: arn:aws:eks:eu-west-1:111122223333:cluster/test"


def test_explicit_context_is_printed_without_asking_kubectl(capsys):
    cluster = Cluster(deployment())
    cli.main(["deployment/web", "-n", NS, "--settle", "0", "--context", "prod"], kube=cluster.kube())
    assert capsys.readouterr().out.splitlines()[0] == "Context: prod"
    assert all(a[1:3] != ["config", "current-context"] for a in cluster.argvs)


def test_json_keeps_stdout_a_single_document_and_puts_context_first_on_stderr(capsys):
    cluster = Cluster(deployment())
    cli.main(["deployment/web", "-n", NS, "--settle", "0", "--json"], kube=cluster.kube())
    captured = capsys.readouterr()
    assert json.loads(captured.out)["context"] == "kind-test"
    assert captured.err.splitlines()[0] == "Context: kind-test"


def test_unreadable_context_is_reported_as_unknown(capsys):
    def runner(argv):
        return (
            (1, "", "error: current-context is not set") if argv[1] == "config" else Cluster(deployment()).runner(argv)
        )

    cli.main(["deployment/web", "-n", NS, "--settle", "0", "--json"], kube=Kube(runner=runner))
    captured = capsys.readouterr()
    assert json.loads(captured.out)["context"] == "" and captured.err.splitlines()[0] == "Context: unknown"


def test_context_is_read_with_a_read_only_command():
    cluster = Cluster(deployment())
    assert cluster.kube().current_context() == "kind-test"
