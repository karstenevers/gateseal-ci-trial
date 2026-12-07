import os
import shutil

import pytest
from gateseal.diagnostics import GatesealError
from gateseal.worktree import locate_worktree
from installation import success
from stand_ins import program

RUN_GIT = (
    "import subprocess\n"
    f"sys.exit(subprocess.run([{shutil.which('git')!r}, *args]).returncode)\n"
)
"""The end of a stand-in git that runs the real one."""

FLOOR = "and gateseal requires Git 2.54.0 or later."
INSTALL = "Install Git 2.54.0 or later, then retry."


def stand_in(directory, reported=None):
    """Write a git into directory that runs the real one, reporting reported."""
    answer = (
        ""
        if reported is None
        else f'if args[:1] == ["--version"]:\n    say({reported!r})\n    sys.exit(0)\n'
    )
    return program(directory / "git", answer + RUN_GIT)


def per_folder(directory, root):
    """Write a git that, as a mise or asdf shim can, reports 2.54.0 only in root."""
    inside = str(root.resolve()) + os.sep
    return program(
        directory / "git",
        'if args[:1] == ["--version"]:\n'
        "    here = os.path.realpath(os.getcwd()) + os.sep\n"
        f"    inside = here.startswith({inside!r})\n"
        '    say("git version 2.54.0" if inside else "git version 2.43.0")\n'
        "    sys.exit(0)\n" + RUN_GIT,
    )


def same(found, git):
    """Return whether found names git, in the case the system compares names."""
    return os.path.normcase(found) == os.path.normcase(git)


@pytest.fixture
def repository(tmp_path):
    root = tmp_path / "clone"
    success(["git", "init", "--quiet", "--initial-branch=main", root], tmp_path)
    return root


@pytest.fixture
def shims(tmp_path, monkeypatch):
    directory = tmp_path / "git shims"
    directory.mkdir()
    monkeypatch.setenv("PATH", os.pathsep.join([str(directory), os.environ["PATH"]]))
    return directory


@pytest.mark.parametrize(
    "reported",
    [
        "git version 2.54.0",
        "git version 2.54.0 (Apple Git-157)",
        "git version 2.56.0.rc1",
        "git version 10.0.0",
    ],
)
def test_git_from_the_floor_locates_the_worktree(repository, shims, reported):
    git = stand_in(shims, reported)
    assert same(locate_worktree(repository).git, git)


@pytest.mark.parametrize(
    ("reported", "found"),
    [
        ("git version 2.53.9", "Git 2.53.9"),
        ("git version 2.43.0", "Git 2.43.0"),
        ("git version 2.9.5", "Git 2.9.5"),
        ("", "no Git version"),
        ("hub version 2.14.2", "no Git version"),
    ],
)
def test_older_git_stops_a_worktree_command(repository, shims, reported, found):
    git = stand_in(shims, reported)
    with pytest.raises(GatesealError) as failure:
        locate_worktree(repository)
    error = failure.value
    assert error.code == "git_version_mismatch"
    assert error.exit_code == 4
    shown, _, rest = str(error).partition(" reports ")
    assert same(shown, git)
    assert rest == f"{found}, {FLOOR}"
    assert error.next_step == INSTALL


def test_a_per_folder_git_is_asked_in_the_repository(
    repository, shims, tmp_path, monkeypatch
):
    git = per_folder(shims, repository)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    assert same(locate_worktree(repository).git, git)


def test_older_git_stops_every_worktree_command(installed, configured, tmp_path):
    shims = tmp_path / "git shims"
    shims.mkdir()
    git = stand_in(shims, "git version 2.43.0")
    path = os.pathsep.join([str(shims), installed.environment["PATH"]])
    shimmed = dict(installed.environment, PATH=path)
    message = f"{git} reports Git 2.43.0, {FLOOR}"
    for command in ("configure", "check", "run", "gate", "status"):
        result = installed.cli(configured, command, code=4, env=shimmed)
        assert result["code"] == "git_version_mismatch", command
        assert same(result["diagnostics"][0]["message"], message)
        assert result["next_steps"] == [INSTALL]
