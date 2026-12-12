"""Prepare a fresh home with the installed gateseal, real uv, Git and pre-commit.

Only a clone with a gateseal.lock runs pre-commit at git commit, once a gateseal
command ran in it. No other clone runs a hook that gateseal installed.
"""

import os
import shutil
from dataclasses import dataclass
from pathlib import Path

import pytest
from conftest import SCRIPTS, TRACKED, commit_hygiene
from installation import home_environment, process, share_uv_pythons, success

PROFILES = (
    ".bashrc",
    ".bash_profile",
    ".profile",
    ".zshrc",
    ".zprofile",
    ".zshenv",
    ".config/fish",
)
"""The shell startup files where a tool could add itself to PATH."""

REFUSE = (
    "repos:\n- repo: local\n  hooks:\n  - id: refuse\n    name: refuse\n"
    "    language: fail\n    entry: pre-commit ran\n"
)
"""A plain pre-commit configuration whose hook refuses every commit."""


@dataclass(frozen=True)
class Machine:
    home: Path
    environment: dict[str, str]

    @property
    def root(self) -> Path:
        return self.home / ".local" / "share" / "gateseal"

    def git(self, root, *arguments):
        return success(["git", *arguments], root, self.environment)

    def commit(self, root, name="notes.txt"):
        """Commit a new file quietly, and return the commit's process."""
        (root / name).write_text("notes\n")
        self.git(root, "add", "-A")
        return process(["git", "commit", "-qm", f"Add {name}"], root, self.environment)

    def origin(self, path, files=None):
        """Return a bare origin whose main branch holds files."""
        success(["git", "init", "--quiet", "--bare", "-b", "main", path], path.parent)
        work = self.clone(path, path.with_name(path.name + " work"))
        for name, text in (files or {"README": "readme\n"}).items():
            (work / name).write_text(text)
        self.git(work, "add", "-A")
        self.git(work, "commit", "--quiet", "--no-verify", "-m", "Start")
        self.git(work, "push", "--quiet", "origin", "main")
        return path

    def clone(self, origin, path):
        self.git(origin.parent, "clone", "--quiet", origin, path)
        self.git(path, "config", "user.name", "gateseal test")
        self.git(path, "config", "user.email", "t@e.invalid")
        return path


def fresh_home(installed, base):
    """Return a home where no gateseal command ran, with installed's rewrites."""
    home = base / "home"
    home.mkdir(parents=True)
    share_uv_pythons(home)
    environment = dict(installed.environment, **home_environment(home))
    environment["PRE_COMMIT_HOME"] = str(base / "pre-commit home")
    environment.pop("XDG_DATA_HOME", None)
    shutil.copy(installed.environment["GIT_CONFIG_GLOBAL"], home / ".gitconfig")
    return Machine(home, environment)


def adopted(installed, machine, base):
    """Return an origin that holds a gateseal configuration, and the first clone."""
    origin = machine.origin(base / "gateseal.git")
    first = machine.clone(origin, base / "first")
    installed.cli(
        first, "configure", "--capability", "hygiene", env=machine.environment
    )
    machine.git(first, "add", *TRACKED)
    machine.git(first, "commit", "--quiet", "-m", "Adopt hygiene")
    machine.git(first, "push", "--quiet", "origin", "main")
    return origin, first


@pytest.fixture(scope="module")
def machine(installed, tmp_path_factory):
    """A home with the developer's own pre-commit, where gateseal configured a
    repository."""
    base = tmp_path_factory.mktemp("prepared machine ü").resolve()
    machine = fresh_home(installed, base)
    success(
        ["uv", "tool", "install", "--python", "3.14", "pre-commit==4.6.0"],
        machine.home,
        machine.environment,
    )
    adopted(installed, machine, base)
    return machine


def test_gateseal_leaves_the_developers_own_pre_commit_path_and_git_settings(
    machine,
):
    found = success(["uv", "tool", "dir", "--bin"], machine.home, machine.environment)
    user_bin = Path(found.stdout.strip())
    user = success(
        [user_bin / "pre-commit", "--version"], machine.home, machine.environment
    )
    assert user.stdout == "pre-commit 4.6.0\n"
    owned = success(
        [machine.root / "tools/pre-commit" / SCRIPTS / "python"]
        + ["-m", "pre_commit", "--version"],
        machine.home,
        machine.environment,
    )
    assert owned.stdout == "pre-commit 4.7.0\n"
    assert [Path(name).stem for name in os.listdir(user_bin)] == ["pre-commit"]
    assert [p for p in PROFILES if (machine.home / p).exists()] == []
    on_path = shutil.which("pre-commit", path=machine.environment["PATH"])
    assert on_path is None or not Path(on_path).is_relative_to(machine.home)
    listed = machine.git(machine.home, "config", "--global", "--list")
    assert "init.templatedir" not in listed.stdout
    assert not (machine.root / "git-template").exists()


@pytest.mark.parametrize(
    "files",
    [{".pre-commit-config.yaml": REFUSE}, {"README": "readme\n"}],
    ids=["plain config", "no config"],
)
def test_a_clone_without_a_lock_commits_without_a_hook(machine, tmp_path, files):
    origin = machine.origin(tmp_path / "origin.git", files)
    clone = machine.clone(origin, tmp_path / "clone ü")
    assert not (clone / ".git" / "hooks" / "pre-commit").exists()
    committed = machine.commit(clone)
    assert (committed.returncode, committed.stdout + committed.stderr) == (0, "")


def test_a_clone_with_a_lock_runs_the_checks_after_gateseal_fetch(installed, tmp_path):
    machine = fresh_home(installed, tmp_path)
    origin, _ = adopted(installed, machine, tmp_path)
    clone = machine.clone(origin, tmp_path / "teammate ü")
    hook = clone / ".git" / "hooks" / "pre-commit"
    assert not hook.exists()
    fetched = installed.cli(clone, "fetch", env=machine.environment)
    assert str(hook) in fetched["changed"]
    commit_hygiene(clone, machine.environment)


def test_one_command_removes_the_template_of_an_earlier_setup(installed, tmp_path):
    """An earlier gateseal setup named its template in the global init.templateDir,
    so Git copied pre-commit's launcher into every new clone."""
    machine = fresh_home(installed, tmp_path)
    origin, _ = adopted(installed, machine, tmp_path)
    template = machine.root / "git-template"
    launcher = (machine.root / "tools/pre-commit" / SCRIPTS / "python").as_posix()
    (template / "hooks").mkdir(parents=True)
    (template / "hooks" / "pre-commit").write_text(
        f"#!/bin/sh\nexec {launcher} -m pre_commit hook-impl --hook-type=pre-commit "
        '--hook-dir "$(dirname "$0")" -- "$@"\n'
    )
    (template / "hooks" / "pre-commit").chmod(0o755)
    machine.git(machine.home, "config", "--global", "init.templateDir", template)
    clone = machine.clone(origin, tmp_path / "teammate ü")
    fetched = installed.cli(clone, "fetch", env=machine.environment)
    assert fetched["changed"][-1] == "init.templateDir"
    [note] = [d for d in fetched["diagnostics"] if d["category"] == "template_removed"]
    assert "init.templateDir" in note["message"]
    assert not template.exists()
    unset = process(
        ["git", "config", "--global", "init.templateDir"],
        machine.home,
        machine.environment,
    )
    assert unset.returncode == 1
    plain = machine.origin(tmp_path / "plain.git", {".pre-commit-config.yaml": REFUSE})
    committed = machine.commit(machine.clone(plain, tmp_path / "plain"))
    assert (committed.returncode, committed.stdout + committed.stderr) == (0, "")
    again = installed.cli(clone, "fetch", env=machine.environment)
    assert again["changed"] == []


@pytest.mark.parametrize("command", ["run", "gate"])
def test_run_and_gate_install_the_pinned_pre_commit_on_first_need(
    installed, tmp_path, command
):
    machine = fresh_home(installed, tmp_path)
    _, first = adopted(installed, machine, tmp_path)
    shutil.rmtree(machine.root / "tools")
    result = installed.cli(first, command, env=machine.environment)
    assert result["code"] == "checks_passed"
    owned = success(
        [machine.root / "tools/pre-commit" / SCRIPTS / "python"]
        + ["-m", "pre_commit", "--version"],
        machine.home,
        machine.environment,
    )
    assert owned.stdout == "pre-commit 4.7.0\n"


@pytest.mark.skipif(shutil.which("git-lfs") is None, reason="needs Git LFS")
def test_git_lfs_installs_and_pushes_after_a_gateseal_command(machine, tmp_path):
    origin = tmp_path / "origin.git"
    success(["git", "init", "--quiet", "--bare", origin], tmp_path)
    clone = machine.clone(origin, tmp_path / "clone")
    machine.git(clone, "lfs", "install")
    machine.git(clone, "lfs", "track", "*.bin")
    (clone / "blob.bin").write_bytes(bytes(range(256)) * 4)
    machine.git(clone, "add", "-A")
    machine.git(clone, "commit", "-m", "Add a blob")
    machine.git(clone, "push", "--quiet", "origin", "HEAD:main")
    pointer = machine.git(clone, "lfs", "ls-files", "--long")
    oid = pointer.stdout.split()[0]
    assert (origin / "lfs" / "objects" / oid[:2] / oid[2:4] / oid).is_file()
