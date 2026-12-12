"""setup.set_up gives a clone with the push launcher a Git LFS upload.

The push launcher takes the push hook file of Git LFS. A push hook of Git's
configuration starts Git LFS beside it, on every branch and in every worktree.
A stand-in git-lfs records each start, so these tests run without Git LFS.
test_installed_push uploads with the real Git LFS.
"""

import re
import shlex
from pathlib import Path

import pytest
from conftest import MODE_BITS, ON_WINDOWS
from gateseal import setup
from installation import process, success
from test_setup import (
    commit,
    configuration,
    linked_worktree,
    machine,
    repository,
    set_up,
)

__all__ = ["machine"]

pytestmark = pytest.mark.set_up

HOOK = "hook.gateseal-lfs-upload"

BUNDLED_GIT_LFS = pytest.mark.skipif(
    ON_WINDOWS, reason="The git of Git for Windows starts its own Git LFS first."
)
"""Skip a test that has git start a stand-in git-lfs, or none."""


def settings(clone):
    """Return the clone's own settings of the upload hook, as Git lists them."""
    listed = process(
        ["git", "config", "--local", "-z", "--get-regexp", r"^hook\."], clone
    )
    return [tuple(entry.split("\n", 1)) for entry in listed.stdout.split("\0") if entry]


@pytest.fixture
def pushing(machine, tmp_path):
    """A clone whose configuration asks for the push launcher, and its remote."""
    setup.pre_commit()
    remote = tmp_path / "remote.git"
    success(["git", "init", "--quiet", "--bare", "--template=", remote], tmp_path)
    clone = repository(tmp_path / "clone")
    (clone / ".pre-commit-config.yaml").write_text(
        configuration(tmp_path / "pre-commit.log", "pre-commit", "pre-push")
    )
    success(["git", "remote", "add", "origin", remote], clone)
    return clone


@pytest.fixture
def lfs(machine, tmp_path, monkeypatch):
    """Return the log of a stand-in git-lfs: its arguments, then its input.

    Git LFS is set up only where a test sets it up: a machine's system
    configuration can hold its filter, so Git does not read that here.
    """
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    log = tmp_path / "git-lfs.log"
    machine.shim(
        "git-lfs",
        f"append({str(log)!r}, ' '.join(args))\n"
        f"with open({str(log)!r}, 'ab') as file:\n"
        "    file.write(sys.stdin.buffer.read())\n",
    )
    return log


def test_set_up_writes_the_upload_hook_with_the_push_launcher(pushing):
    hooks = pushing / ".git" / "hooks"
    assert set_up(pushing) == (
        [str(hooks / "pre-commit"), str(hooks / "pre-push"), HOOK],
        [],
    )
    assert settings(pushing) == [
        (f"{HOOK}.command", setup.UPLOAD[0][1]),
        (f"{HOOK}.event", "pre-push"),
    ]
    listed = success(["git", "hook", "list", "pre-push"], pushing).stdout
    assert listed.splitlines() == ["gateseal-lfs-upload", "hook from hookdir"]
    assert set_up(pushing) == ([], [])


def test_a_clone_without_the_push_launcher_gets_no_upload_hook(machine, tmp_path):
    setup.pre_commit()
    clone = repository(tmp_path / "clone")
    (clone / ".pre-commit-config.yaml").write_text(configuration(tmp_path / "log"))
    assert set_up(clone) == ([str(clone / ".git" / "hooks" / "pre-commit")], [])
    assert settings(clone) == []


def push(clone, *refspec):
    pushed = process(["git", "push", "--quiet", "origin", *refspec], clone)
    assert pushed.returncode == 0, pushed.stdout + pushed.stderr


def set_up_git_lfs(clone, *setting):
    """Set a filter of Git LFS, and make the folder where it keeps its objects."""
    setting = setting or ("filter.lfs.process", "git-lfs filter-process")
    success(["git", "config", *setting], clone)
    (clone / ".git" / "lfs").mkdir()


@BUNDLED_GIT_LFS
@pytest.mark.parametrize(
    "filter",
    [
        ("filter.lfs.process", "git-lfs filter-process"),
        ("filter.lfs.clean", "git-lfs clean -- %f"),
    ],
    ids=["process", "clean"],
)
def test_the_upload_hook_starts_git_lfs_with_the_push(pushing, lfs, filter):
    set_up(pushing)
    set_up_git_lfs(pushing, *filter)
    assert commit(pushing).returncode == 0
    head = success(["git", "rev-parse", "HEAD"], pushing).stdout.strip()
    push(pushing, "main")
    remote = pushing.parent / "remote.git"
    assert lfs.read_text() == (
        f"pre-push origin {remote}\nrefs/heads/main {head} refs/heads/main {'0' * 40}\n"
    )
    assert (pushing.parent / "pre-commit.log").read_text() == "pre-commit\n"


@BUNDLED_GIT_LFS
def test_the_upload_hook_starts_git_lfs_where_lfs_storage_keeps_its_objects(
    pushing, lfs, tmp_path
):
    """lfs.storage moves the objects of Git LFS out of the clone's Git folder."""
    set_up(pushing)
    success(["git", "config", "filter.lfs.process", "git-lfs filter-process"], pushing)
    success(["git", "config", "lfs.storage", str(tmp_path / "lfs-objects")], pushing)
    assert commit(pushing).returncode == 0
    push(pushing, "main")
    assert lfs.read_text().startswith("pre-push origin ")


@pytest.mark.parametrize("filter", [False, True], ids=["no filter", "no objects"])
def test_the_upload_hook_does_not_start_git_lfs_where_it_is_not_set_up(
    pushing, lfs, filter
):
    """A user's filter applies to every clone, but a clone without objects of
    Git LFS has none to upload."""
    set_up(pushing)
    if filter:
        success(
            ["git", "config", "filter.lfs.process", "git-lfs filter-process"], pushing
        )
    assert commit(pushing).returncode == 0
    push(pushing, "main")
    assert not lfs.exists()
    assert (pushing.parent / "pre-commit.log").read_text() == "pre-commit\n"


@BUNDLED_GIT_LFS
def test_the_upload_hook_reads_the_settings_that_the_push_reads(
    pushing, lfs, tmp_path, monkeypatch
):
    """GIT_CONFIG makes git config, and no other command, read only that file."""
    set_up(pushing)
    set_up_git_lfs(pushing)
    assert commit(pushing).returncode == 0
    (tmp_path / "other.gitconfig").write_text("")
    monkeypatch.setenv("GIT_CONFIG", str(tmp_path / "other.gitconfig"))
    push(pushing, "main")
    assert lfs.read_text().startswith("pre-push origin ")


@pytest.fixture
def without_git_lfs(machine, tmp_path, monkeypatch):
    """A clone with the upload hook and a filter of Git LFS, but no git-lfs.

    The clone has no push launcher, and PATH holds only git.
    """
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    remote = tmp_path / "remote.git"
    success(["git", "init", "--quiet", "--bare", "--template=", remote], tmp_path)
    clone = repository(tmp_path / "clone", "--template=")
    success(["git", "remote", "add", "origin", remote], clone)
    success(["git", "config", "filter.lfs.clean", "cat"], clone)
    for key, value in setup.UPLOAD:
        success(["git", "config", key, value], clone)
    monkeypatch.setenv("PATH", str(machine.shims))
    assert commit(clone).returncode == 0
    return clone


@BUNDLED_GIT_LFS
def test_the_upload_hook_passes_a_clone_without_git_lfs_objects_where_git_lfs_is_gone(
    without_git_lfs,
):
    push(without_git_lfs, "main")


@BUNDLED_GIT_LFS
def test_the_upload_hook_stops_a_clone_with_git_lfs_objects_where_git_lfs_is_gone(
    without_git_lfs,
):
    (without_git_lfs / ".git" / "lfs").mkdir()
    pushed = process(["git", "push", "--quiet", "origin", "main"], without_git_lfs)
    assert pushed.returncode != 0
    assert setup.NO_GIT_LFS in pushed.stderr
    remote = without_git_lfs.parent / "remote.git"
    assert process(["git", "rev-parse", "--verify", "main"], remote).returncode != 0


@BUNDLED_GIT_LFS
def test_the_upload_hook_runs_on_a_branch_and_in_a_worktree_without_push_hooks(
    pushing, lfs, tmp_path
):
    set_up(pushing)
    set_up_git_lfs(pushing)
    linked = linked_worktree(pushing, tmp_path / "linked ü")
    success(["git", "switch", "--quiet", "-c", "plain"], linked)
    push(linked, "plain")
    (pushing / ".pre-commit-config.yaml").unlink()
    success(["git", "switch", "--quiet", "--orphan", "other"], pushing)
    success(["git", "commit", "--quiet", "--allow-empty", "-m", "Other"], pushing)
    push(pushing, "other")
    started = [line for line in lfs.read_text().splitlines() if "pre-push" in line]
    assert len(started) == 2
    assert not (tmp_path / "pre-commit.log").exists()


@pytest.mark.parametrize(
    "change",
    [
        [f"{HOOK}.command", "true"],
        ["--unset", f"{HOOK}.event"],
        ["--add", f"{HOOK}.event", "post-commit"],
        ["--unset", f"{HOOK}.command"],
    ],
    ids=["command", "no event", "another event", "no command"],
)
def test_set_up_restores_a_changed_upload_hook(pushing, change):
    set_up(pushing)
    written = settings(pushing)
    success(["git", "config", "--local", *change], pushing)
    assert set_up(pushing) == ([HOOK], [])
    assert settings(pushing) == written


def test_set_up_keeps_the_upload_hook_with_the_push_launcher(pushing):
    """A branch without checks at a push keeps both, so Git LFS keeps uploading."""
    set_up(pushing)
    written = settings(pushing)
    (pushing / ".pre-commit-config.yaml").unlink()
    assert set_up(pushing) == ([], [])
    assert settings(pushing) == written


@BUNDLED_GIT_LFS
def test_the_upload_hook_stays_and_uploads_where_the_push_launcher_is_gone(
    pushing, lfs
):
    """A user can remove the launcher. Git LFS writes its own push hook only at
    its next filter run, so until then the upload hook uploads."""
    set_up(pushing)
    set_up_git_lfs(pushing)
    (pushing / ".pre-commit-config.yaml").unlink()
    (pushing / ".git" / "hooks" / "pre-push").unlink()
    assert set_up(pushing) == ([], [])
    assert settings(pushing) == list(setup.UPLOAD)
    assert commit(pushing).returncode == 0
    push(pushing, "main")
    assert lfs.read_text().startswith("pre-push origin ")


def test_set_up_leaves_git_lfs_alone_in_a_clone_without_the_upload_hook(
    machine, tmp_path, lfs
):
    """Git LFS set up in a clone that never had the push launcher writes its
    own hooks when its filter runs."""
    setup.pre_commit()
    clone = repository(tmp_path / "clone")
    (clone / ".pre-commit-config.yaml").write_text(configuration(tmp_path / "log"))
    set_up_git_lfs(clone)
    assert set_up(clone) == ([str(clone / ".git" / "hooks" / "pre-commit")], [])
    assert not lfs.exists()


@MODE_BITS
def test_set_up_keeps_the_upload_hook_beside_a_git_lfs_hook_that_git_cannot_start(
    pushing,
):
    """A umask without the owner's execute bit leaves the hook of Git LFS
    without it, and Git skips that hook."""
    set_up(pushing)
    launcher = pushing / ".git" / "hooks" / "pre-push"
    launcher.write_text('#!/bin/sh\ngit lfs pre-push "$@"\n')
    launcher.chmod(0o644)
    (pushing / ".pre-commit-config.yaml").unlink()
    assert set_up(pushing) == ([], [])
    assert settings(pushing) == list(setup.UPLOAD)


def test_set_up_keeps_the_upload_hook_while_a_push_hook_file_keeps_git_lfs_out(
    pushing,
):
    """A launcher that pre-commit install rewrote stays, and Git LFS cannot write
    its hook beside it."""
    set_up(pushing)
    written = settings(pushing)
    launcher = pushing / ".git" / "hooks" / "pre-push"
    launcher.write_bytes(launcher.read_bytes() + b"# another pre-commit\n")
    (pushing / ".pre-commit-config.yaml").unlink()
    assert set_up(pushing) == ([], [])
    assert settings(pushing) == written
    launcher.write_text('#!/bin/sh\ngit lfs pre-push "$@"\n')
    assert set_up(pushing) == ([HOOK], [])
    assert settings(pushing) == []


def test_set_up_keeps_a_push_hook_of_gits_configuration_that_it_did_not_write(
    pushing,
):
    success(["git", "config", "hook.mine.event", "pre-push"], pushing)
    success(["git", "config", "hook.mine.command", "true"], pushing)
    set_up(pushing)
    (pushing / ".pre-commit-config.yaml").unlink()
    launcher = pushing / ".git" / "hooks" / "pre-push"
    launcher.write_text('#!/bin/sh\ngit lfs pre-push "$@"\n')
    assert set_up(pushing) == ([HOOK], [])
    assert settings(pushing) == [
        ("hook.mine.event", "pre-push"),
        ("hook.mine.command", "true"),
    ]


UNDO = re.compile(
    r"To remove the hooks from a clone, run `uvx pre-commit ([^`]+)` in it\. "
    r"Where gateseal added the hook `gateseal-lfs-upload`, also run `git ([^`]+)`\."
)
"""The steps of docs/install.md that remove gateseal's hooks from a clone."""


def test_the_documented_steps_remove_a_push_launcher_that_no_check_asks_for(
    pushing, tmp_path
):
    """A branch without checks at a push keeps the push launcher."""
    set_up(pushing)
    (pushing / ".pre-commit-config.yaml").write_text(configuration(tmp_path / "log"))
    docs = Path(__file__).parents[1] / "docs" / "install.md"
    pre_commit, git = UNDO.findall(docs.read_text(encoding="utf-8"))[0]
    python = [setup.pre_commit(), "-m", "pre_commit"]
    success([*python, *shlex.split(pre_commit)], pushing)
    success(["git", *shlex.split(git)], pushing)
    assert list((pushing / ".git" / "hooks").iterdir()) == []
    assert settings(pushing) == []
