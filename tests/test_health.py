"""gateseal status reports five checks and warns about settings that skip them.

The pre-commit that gateseal setup installs needs a download, so a stand-in
answers for it. The clone, its launcher, the Lock and the mise on the PATH are
real files, and mise is a program that prints a version.
"""

import contextlib
import io
import json
import os
import shutil

import pytest
from conftest import MODE_BITS, ON_WINDOWS, SYSTEM_PATH, git_path
from gateseal import health, lock, setup
from gateseal.cli import main
from gateseal.worktree import locate_worktree
from installation import success
from stand_ins import configure, executable, program

PYTHON = "/owned/pre-commit/bin/python"
LAUNCHER = "#!/bin/sh\nexit 0\n"
REFRESH = ["gateseal setup --refresh"]
INSTALL_MISE = ["Install mise 2026.10.19 or later."]


@pytest.fixture
def machine(tmp_path, monkeypatch):
    """A machine where gateseal setup ran; returns the folder of its PATH's mise."""
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    executable(setup.Layout(setup.data_root()).launcher, LAUNCHER)
    monkeypatch.setattr(setup, "require_pre_commit", lambda: PYTHON)
    shims = tmp_path / "shims"
    shims.mkdir()
    if not ON_WINDOWS:
        (shims / "git").symlink_to(shutil.which("git"))
    monkeypatch.setenv("PATH", os.pathsep.join([str(shims), *SYSTEM_PATH]))
    for name in health.AUTO_INSTALL:
        monkeypatch.delenv(name, raising=False)
    return shims


def clone(directory, *capabilities):
    """Return a configured clone that holds the launcher of the machine."""
    root = directory / "clone"
    success(["git", "init", "--quiet", "--initial-branch=main", root], directory)
    configure(locate_worktree(root), capabilities)
    success(["git", "add", "-A"], root)
    executable(git_path(root, "hooks/pre-commit"), LAUNCHER)
    return root


@pytest.fixture
def hygiene(machine, tmp_path):
    return clone(tmp_path, "hygiene")


@pytest.fixture
def secrets(machine, tmp_path):
    program(machine / "mise", 'say("2026.10.19 linux-x64")\n')
    return clone(tmp_path, "hygiene", "secrets")


def gateseal(root, command):
    output = io.StringIO()
    with contextlib.redirect_stdout(output):
        code = main(["--repo", str(root), "--json", command])
    return code, json.loads(output.getvalue())


def check(result, name):
    """Return the severity, status and message of one check."""
    [entry] = [e for e in result["diagnostics"] if e.get("check") == name]
    return entry["severity"], entry["status"], entry["message"]


def warnings(result):
    return [e for e in result["diagnostics"] if e["severity"] == "warning"]


def test_a_set_up_clone_is_healthy(hygiene):
    code, result = gateseal(hygiene, "status")
    assert (code, result["code"]) == (0, "healthy")
    assert result["diagnostics"][0]["message"] == "Every check passed."
    hook = git_path(hygiene, "hooks/pre-commit")
    assert check(result, "lock")[:2] == ("info", "passed")
    assert check(result, "pre-commit") == (
        "info",
        "passed",
        f"The pre-commit of {PYTHON} starts.",
    )
    assert check(result, "launcher") == (
        "info",
        "passed",
        f"{hook} is the commit launcher.",
    )
    assert check(result, "mise") == (
        "info",
        "skipped",
        "No selected tool starts through mise.",
    )
    assert result["next_steps"] == []


def remove(hook):
    hook.unlink()


def replace(hook):
    hook.write_text("#!/bin/sh\nexit 1\n")


def lock_out(hook):
    hook.chmod(0o644)


@pytest.mark.parametrize(
    ("change", "problem"),
    [
        (remove, "is missing, so git commit runs no hook."),
        (replace, "is not the commit launcher that gateseal setup installs."),
        pytest.param(
            lock_out,
            "is not executable, so git commit skips it.",
            marks=MODE_BITS,
        ),
    ],
)
def test_a_launcher_that_git_would_not_run_fails_its_check(hygiene, change, problem):
    hook = git_path(hygiene, "hooks/pre-commit")
    change(hook)
    code, result = gateseal(hygiene, "status")
    assert (code, result["code"]) == (3, "unhealthy")
    assert result["diagnostics"][0]["message"] == "1 of 5 checks failed."
    assert check(result, "launcher") == ("error", "failed", f"{hook} {problem}")
    assert result["next_steps"] == REFRESH


def test_a_clone_is_unhealthy_before_setup_wrote_its_launcher(hygiene):
    setup.Layout(setup.data_root()).launcher.unlink()
    hook = git_path(hygiene, "hooks/pre-commit")
    _, result = gateseal(hygiene, "status")
    assert check(result, "launcher")[2] == (
        f"{hook} is not the commit launcher that gateseal setup installs."
    )


def test_mise_passes_for_a_release_binary(secrets, machine):
    code, result = gateseal(secrets, "status")
    assert (code, result["code"]) == (0, "healthy")
    assert check(result, "mise") == (
        "info",
        "passed",
        # Windows finds the stand-in by a name with its extension.
        f"{shutil.which('mise', path=machine)} is mise 2026.10.19 or later.",
    )


NEED = (
    "A release binary or the policy's Node starts through mise 2026.10.19 or later, and"
)


@pytest.mark.parametrize(
    ("mise", "message"),
    [
        ('say("2026.10.18 linux-x64")\n', f"{NEED} an older one is on PATH."),
        (None, f"{NEED} none is on PATH."),
        (
            'warn("broken")\nsys.exit(1)\n',
            "The mise on PATH did not report its version: broken",
        ),
    ],
    ids=["old", "missing", "broken"],
)
def test_an_old_missing_or_broken_mise_fails_its_check(secrets, machine, mise, message):
    for found in machine.glob("mise*"):
        found.unlink()
    if mise:
        program(machine / "mise", mise)
    code, result = gateseal(secrets, "status")
    assert (code, result["code"]) == (3, "unhealthy")
    assert check(result, "mise") == ("error", "failed", message)
    assert result["next_steps"] == INSTALL_MISE


def test_mise_is_not_checked_while_the_lock_does_not_load(
    secrets, machine, monkeypatch
):
    for found in machine.glob("mise*"):
        found.unlink()
    monkeypatch.setenv("MISE_AUTO_INSTALL", "0")
    (secrets / "gateseal.lock").unlink()
    code, result = gateseal(secrets, "status")
    assert (code, result["code"]) == (3, "unhealthy")
    assert check(result, "lock")[:2] == ("error", "failed")
    assert check(result, "mise") == (
        "info",
        "skipped",
        "The Lock did not load, so its tools are unknown.",
    )
    assert warnings(result) == []


@pytest.mark.parametrize(
    ("values", "named"),
    [
        ({"MISE_AUTO_INSTALL": "0"}, "MISE_AUTO_INSTALL"),
        ({"MISE_EXEC_AUTO_INSTALL": "false"}, "MISE_EXEC_AUTO_INSTALL"),
        ({"MISE_AUTO_INSTALL": "No"}, "MISE_AUTO_INSTALL"),
        ({"MISE_EXEC_AUTO_INSTALL": " FALSE "}, "MISE_EXEC_AUTO_INSTALL"),
        (
            {"MISE_AUTO_INSTALL": "false", "MISE_EXEC_AUTO_INSTALL": "0"},
            "MISE_AUTO_INSTALL and MISE_EXEC_AUTO_INSTALL",
        ),
    ],
)
def test_status_warns_when_mise_would_not_install(secrets, monkeypatch, values, named):
    for name, value in values.items():
        monkeypatch.setenv(name, value)
    code, result = gateseal(secrets, "status")
    assert (code, result["code"]) == (0, "healthy")
    [warning] = warnings(result)
    assert warning["category"] == "mise_auto_install_off"
    assert warning["message"] == (
        f"mise's install at first use is off through {named}, so a hook starts an "
        "executable of the same name from the PATH when mise has not installed "
        "its tool."
    )
    assert result["next_steps"] == [f"Unset {named}."]


def test_status_names_both_effects_for_a_release_binary_and_a_tool_on_node(
    machine, tmp_path, monkeypatch
):
    program(machine / "mise", 'say("2026.10.19 linux-x64")\n')
    root = clone(tmp_path, "hygiene", "secrets", "typescript")
    monkeypatch.setenv("MISE_AUTO_INSTALL", "0")
    [warning] = warnings(gateseal(root, "status")[1])
    assert warning["message"] == (
        "mise's install at first use is off through MISE_AUTO_INSTALL, so a hook "
        "starts an executable of the same name from the PATH when mise has not "
        "installed its tool, and a hook on Node stops when mise has not installed "
        "the pinned Node."
    )


def test_status_does_not_warn_while_mise_installs(secrets, monkeypatch):
    assert warnings(gateseal(secrets, "status")[1]) == []
    monkeypatch.setenv("MISE_AUTO_INSTALL", "1")
    monkeypatch.setenv("MISE_EXEC_AUTO_INSTALL", "true")
    assert warnings(gateseal(secrets, "status")[1]) == []
    monkeypatch.setenv("MISE_AUTO_INSTALL", "yes")
    assert warnings(gateseal(secrets, "status")[1]) == []


def test_status_does_not_warn_without_a_release_binary(hygiene, monkeypatch):
    monkeypatch.setenv("MISE_AUTO_INSTALL", "0")
    code, result = gateseal(hygiene, "status")
    assert (code, warnings(result)) == (0, [])


# The launcher that setup wrote names its hook type in the tests below, as
# pre-commit's does, so a commit launcher in the push launcher's place is found.
COMMIT = "#!/bin/sh\nexec pre-commit hook-impl --hook-type=pre-commit\n"
PUSH = "#!/bin/sh\nexec pre-commit hook-impl --hook-type=pre-push\n"
SLOW = (
    '\n[hooks.slow-tests]\nname = "Run the slow tests"\n'
    'run = "slow-tests.sh"\nstages = ["push", "ci"]\n'
)


@pytest.fixture
def pushing(machine, tmp_path):
    """A clone with a push hook and both launchers; returns it and its push hook."""
    executable(setup.Layout(setup.data_root()).launcher, COMMIT)
    root = clone(tmp_path, "hygiene")
    executable(root / "slow-tests.sh")
    with (root / "gateseal.toml").open("a") as manifest:
        manifest.write(SLOW)
    worktree = locate_worktree(root)
    lock.configure(
        root, worktree.git, worktree.preparation, None, lock.PolicyRequest(), None
    )
    executable(git_path(root, "hooks/pre-commit"), COMMIT)
    return root, executable(git_path(root, "hooks/pre-push"), PUSH)


def test_a_clone_with_a_push_hook_and_its_launcher_is_healthy(pushing):
    root, hook = pushing
    code, result = gateseal(root, "status")
    assert (code, result["code"]) == (0, "healthy")
    assert check(result, "push-launcher") == (
        "info",
        "passed",
        f"{hook} is the push launcher.",
    )


def take_the_commit_launcher(hook):
    hook.write_text(COMMIT)


@pytest.mark.parametrize(
    ("change", "problem"),
    [
        (remove, "is missing, so git push runs no hook."),
        (
            take_the_commit_launcher,
            "is not the push launcher that gateseal setup installs.",
        ),
        pytest.param(
            lock_out,
            "is not executable, so git push skips it.",
            marks=MODE_BITS,
        ),
    ],
)
def test_a_push_launcher_that_git_would_not_run_fails_its_check(
    pushing, change, problem
):
    root, hook = pushing
    change(hook)
    code, result = gateseal(root, "status")
    assert (code, result["code"]) == (3, "unhealthy")
    assert result["diagnostics"][0]["message"] == "1 of 5 checks failed."
    assert check(result, "launcher")[1] == "passed"
    assert check(result, "push-launcher") == ("error", "failed", f"{hook} {problem}")
    assert result["next_steps"] == REFRESH


def test_a_push_launcher_is_unknown_before_setup_wrote_its_launcher(pushing):
    root, hook = pushing
    setup.Layout(setup.data_root()).launcher.unlink()
    assert check(gateseal(root, "status")[1], "push-launcher")[2] == (
        f"{hook} is not the push launcher that gateseal setup installs."
    )


def test_no_push_launcher_is_needed_without_a_push_hook(machine, tmp_path):
    """Another tool's push hook, such as Git LFS's, is then no concern."""
    root = clone(tmp_path, "hygiene")
    executable(git_path(root, "hooks/pre-push"), "#!/bin/sh\ngit lfs pre-push\n")
    code, result = gateseal(root, "status")
    assert (code, result["code"]) == (0, "healthy")
    assert check(result, "push-launcher") == (
        "info",
        "skipped",
        "No selected hook runs at a push.",
    )


def test_a_push_launcher_that_runs_no_check_is_reported(machine, tmp_path):
    """It keeps Git LFS from writing its push hook, and no check guards the push."""
    executable(setup.Layout(setup.data_root()).launcher, COMMIT)
    root = clone(tmp_path, "hygiene")
    executable(git_path(root, "hooks/pre-commit"), COMMIT)
    hook = executable(git_path(root, "hooks/pre-push"), PUSH)
    code, result = gateseal(root, "status")
    assert (code, result["code"]) == (0, "healthy")
    assert check(result, "push-launcher") == (
        "info",
        "skipped",
        f"No selected hook runs at a push, so the push launcher {hook} runs no "
        "check. gateseal setup --refresh removes it, so that Git LFS can write "
        "its push hook.",
    )
    identity = ["-c", "user.name=gateseal test", "-c", "user.email=t@x.invalid"]
    commit = ["commit", "--quiet", "--no-verify", "-m", "Configure"]
    success(["git", *identity, *commit], root)
    success(["git", "worktree", "add", "--quiet", tmp_path / "linked"], root)
    (tmp_path / "linked" / ".pre-commit-config.yaml").write_text(
        '{"default_install_hook_types": ["pre-commit", "pre-push"], "repos": []}'
    )
    assert check(gateseal(root, "status")[1], "push-launcher")[2] == (
        "No selected hook runs at a push."
    )
    (tmp_path / "linked" / ".pre-commit-config.yaml").unlink()
    setup.Layout(setup.data_root()).launcher.unlink()
    assert check(gateseal(root, "status")[1], "push-launcher")[2] == (
        "No selected hook runs at a push."
    )


def test_the_push_launcher_is_not_checked_while_the_lock_does_not_load(pushing):
    root, hook = pushing
    hook.unlink()
    (root / "gateseal.lock").unlink()
    code, result = gateseal(root, "status")
    assert (code, result["code"]) == (3, "unhealthy")
    assert result["diagnostics"][0]["message"] == "1 of 5 checks failed."
    assert check(result, "push-launcher") == (
        "info",
        "skipped",
        "The Lock did not load, so its hooks are unknown.",
    )


def hooks_path_warning(root):
    success(["git", "config", "core.hooksPath", "custom-hooks"], root)
    [warning] = warnings(gateseal(root, "status")[1])
    return warning["message"]


def test_status_warns_that_a_hooks_path_skips_the_commit_launcher(hygiene):
    assert hooks_path_warning(hygiene) == (
        "Git's core.hooksPath names custom-hooks, so git commit skips the commit "
        "launcher."
    )


@pytest.mark.skipif(ON_WINDOWS, reason="Windows file names are Unicode.")
def test_status_names_a_hooks_path_that_is_not_utf_8(hygiene):
    success(["git", "config", "core.hooksPath", os.fsdecode(b"hooks-\xff")], hygiene)
    code, result = gateseal(hygiene, "status")
    assert (code, result["code"]) == (0, "healthy")
    [warning] = warnings(result)
    assert warning["message"].startswith("Git's core.hooksPath names hooks-\ufffd,")


def test_status_warns_that_a_hooks_path_skips_the_push_launcher_too(pushing):
    root, _ = pushing
    assert hooks_path_warning(root) == (
        "Git's core.hooksPath names custom-hooks, so git commit and git push skip "
        "their launchers."
    )


def test_status_warns_about_a_hooks_path_while_the_lock_does_not_load(pushing):
    root, _ = pushing
    (root / "gateseal.lock").unlink()
    assert hooks_path_warning(root) == (
        "Git's core.hooksPath names custom-hooks, so git commit skips the commit "
        "launcher."
    )


def test_status_shows_each_warning_and_its_step_as_text(secrets, monkeypatch):
    for name in ("GITHUB_ACTIONS", "TF_BUILD"):
        monkeypatch.delenv(name, raising=False)
    success(["git", "config", "core.hooksPath", "custom-hooks"], secrets)
    monkeypatch.setenv("MISE_AUTO_INSTALL", "0")
    output = io.StringIO()
    with contextlib.redirect_stdout(output):
        code = main(["--repo", str(secrets), "status"])
    lines = output.getvalue().splitlines()
    assert code == 0
    assert lines[0] == "Every check passed."
    assert [line for line in lines if line.startswith("Warning: ")] == [
        "Warning: Git's core.hooksPath names custom-hooks, so git commit skips the "
        "commit launcher.",
        "Warning: mise's install at first use is off through MISE_AUTO_INSTALL, so "
        "a hook starts an executable of the same name from the PATH when mise has "
        "not installed its tool.",
    ]
    assert lines[-2:] == [
        "Next: Remove the core.hooksPath setting.",
        "Next: Unset MISE_AUTO_INSTALL.",
    ]
