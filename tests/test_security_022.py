"""Security fixes for 0.2.2: cluster text as kubectl option, workflow commands, hidden characters, key in child env, usage exit code."""

import pytest

from kwait import cli
from kwait import kube as kube_module
from kwait.kube import Kube, KubectlError, check_args, child_env
from kwait.sanitize import clean


@pytest.mark.parametrize("claim", ["--server=http://127.0.0.1:1", "--kubeconfig=/tmp/x", "-A", "--as=admin"])
def test_a_cluster_name_that_looks_like_an_option_is_not_passed_to_kubectl(claim):
    calls = []
    kube = Kube(runner=lambda argv: calls.append(argv) or (0, "{}", ""))
    with pytest.raises(KubectlError, match="must not start with a dash"):
        kube.get("pvc", claim, namespace="demo") if claim != "-A" else kube.get("pvc", "-x")
    assert calls == []


def test_the_options_kwait_uses_still_pass():
    check_args(("pods", "-A"))
    check_args(("pods", "-l", "app=web"))
    check_args(("events", "-A", "--field-selector", "involvedObject.name=web"))
    check_args(("-f", "-"))
    check_args(("nodes", "-l", "-odd=x"))  # the value of a value option is not a positional


@pytest.mark.parametrize(
    "text",
    ["::error::boom", "ok\n::add-mask::secret", "ok\n  ::stop-commands::x", "ok\n##[group]x", "::set-output name=a::b"],
)
def test_a_line_that_is_a_workflow_command_is_neutralised(text):
    out = clean(text)
    assert not any(line.lstrip().startswith(("::", "##[")) for line in out.splitlines())
    assert out.replace(" ", "") == text.replace(" ", "")


def test_text_that_only_looks_similar_is_unchanged():
    assert clean("see ::error:: later") == "see ::error:: later"
    assert clean("::1 refused\nport ##5") == "::1 refused\nport ##5"


@pytest.mark.parametrize(
    "char", ["\U000e0041", "\u00ad", "\u034f", "\u115f", "\u1160", "\u180e", "\u3164", "\uffa0", "\ufe0f"]
)
def test_more_invisible_characters_are_removed(char):
    assert clean(f"a{char}b") == "ab"


def test_the_key_variable_is_not_passed_to_child_processes(monkeypatch):
    monkeypatch.setenv("KWAIT_TEST_KEY", "secret-value")
    monkeypatch.setattr(kube_module, "HIDDEN_ENV", {"KWAIT_TEST_KEY"})
    env = child_env()
    assert "KWAIT_TEST_KEY" not in env and "PATH" in {k.upper() for k in env}
    seen = {}
    monkeypatch.setattr(
        kube_module.subprocess,
        "run",
        lambda argv, **kw: seen.update(kw) or type("P", (), {"returncode": 0, "stdout": "", "stderr": ""})(),
    )
    kube_module._subprocess_runner(["kubectl", "version"])
    assert "KWAIT_TEST_KEY" not in seen["env"]


def test_without_a_key_variable_the_environment_is_inherited(monkeypatch):
    monkeypatch.setattr(kube_module, "HIDDEN_ENV", set())
    assert child_env() is None


def test_main_hides_the_key_variable_from_children(monkeypatch):
    monkeypatch.setattr(kube_module, "HIDDEN_ENV", set())
    monkeypatch.setenv("KWAIT_TEST_KEY", "a-long-secret-value")
    cli.main(
        ["deploy/web", "--llm-url", "https://127.0.0.1:1", "--api-key-env", "KWAIT_TEST_KEY", "--timeout", "1"],
        kube=Kube(runner=lambda a: (1, "", "boom")),
    )
    assert "KWAIT_TEST_KEY" in kube_module.HIDDEN_ENV


@pytest.mark.parametrize("argv", [["--no-such-flag"], [], ["deploy/web", "--timeout"]])
def test_usage_errors_exit_3_not_2(argv, capsys):
    with pytest.raises(SystemExit) as exc:
        cli.main(argv)
    assert exc.value.code == 3
    assert "usage" in capsys.readouterr().err.lower()


def test_version_still_exits_0(capsys):
    with pytest.raises(SystemExit) as exc:
        cli.main(["--version"])
    assert exc.value.code == 0
