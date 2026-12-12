"""Values that start with a dash are refused by kwait itself, not only by argparse."""

import pytest
from builders import Cluster, deployment

from kwait import cli


def parsed(*argv):
    return cli.build_parser().parse_args(list(argv))


@pytest.mark.parametrize(
    "argv",
    [
        ["deploy/web", "--namespace=-A"],
        ["deploy/web", "--context=--as=admin"],
        ["deploy/web", "--llm-service=-x/y:80"],
    ],
)
def test_dash_value_is_found_below_argparse(argv):
    # argparse accepts the `=` form, so only kwait's own check stops these.
    assert cli.dash_value(parsed(*argv)) is not None


def test_resource_with_leading_dash_is_found():
    args = parsed("deploy/web")
    args.resource = ["--all-namespaces"]
    assert "resource" in cli.dash_value(args)


def test_clean_values_pass():
    assert cli.dash_value(parsed("deploy/web", "-n", "demo", "--context", "kind-test")) is None


@pytest.mark.parametrize("flag", ["--namespace=-A", "--context=--as=admin"])
def test_main_exits_3_with_a_message_and_runs_nothing(capsys, flag):
    cluster = Cluster(deployment())
    code = cli.main(["deployment/web", flag], kube=cluster.kube())
    err = capsys.readouterr().err
    assert code == 3 and "starts with a dash" in err
    assert cluster.calls == 0
