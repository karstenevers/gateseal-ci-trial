"""Install the owned pre-commit and a clone's launchers, with a uv that builds no wheel.

The stand-in uv answers `uv tool install` with a virtual environment that
reads the test interpreter's pre-commit through a .pth file, so the launchers
and the clones are pre-commit's own, offline and on every Python.
"""

import contextlib
import io
import json
import os
import shlex
import shutil
import sys
from dataclasses import dataclass
from importlib.metadata import version
from pathlib import Path

import pre_commit
import pytest
from conftest import MODE_BITS, ON_WINDOWS, SYSTEM_PATH
from gateseal import __version__, setup
from gateseal.cli import main
from gateseal.diagnostics import GatesealError, Note
from gateseal.python_releases import FIRST_TRUSTED
from gateseal.worktree import locate_worktree
from installation import process, success
from stand_ins import program

pytestmark = pytest.mark.set_up

PYTHON = "{}.{}".format(*sys.version_info)
GIT = shutil.which("git")
UV = shutil.which("uv")
SITE = Path(pre_commit.__file__).parents[1]
INSTALLED = version("pre-commit")
"""The pre-commit that the stand-in uv installs: the tests' own."""
OLDER = "4.0.0"
NEWER = "9.9.9"

RUN_GIT = f"import subprocess\nsys.exit(subprocess.run([{GIT!r}, *args]).returncode)\n"
"""The end of a stand-in Git that runs the real Git."""

RUN_UV = f"import subprocess\nsys.exit(subprocess.run([{UV!r}, *args]).returncode)\n"
"""The end of a stand-in uv that runs the real uv."""

UV_INSTALL = (
    "import json, subprocess, sysconfig\n"
    'if args[:2] == ["tool", "install"]:\n'
    '    tools = [os.environ["UV_TOOL_DIR"], os.environ["UV_TOOL_BIN_DIR"]]\n'
    "    append({installs!r}, json.dumps(args + tools))\n"
    '    venv = Path(os.environ["UV_TOOL_DIR"]) / "pre-commit"\n'
    f"    made = [{sys.executable!r}, '-m', 'venv', '--clear', '--without-pip']\n"
    "    subprocess.run([*made, str(venv)], check=True)\n"
    '    scripts = sysconfig.get_path("scripts", "venv", {{"base": str(venv)}})\n'
    '    python = Path(scripts) / ("python" + sysconfig.get_config_var("EXE"))\n'
    '    site = "import site, sys; folder = site.getsitepackages()[0]; "\n'
    "    pth = site + \"open(folder + '/test.pth', 'w').write(sys.argv[1])\"\n"
    f"    sys.exit(subprocess.run([python, '-c', pth, {str(SITE)!r}]).returncode)\n"
)
"""A stand-in uv's install of pre-commit, as a venv that sees the tests' one."""


@dataclass(frozen=True)
class Machine:
    home: Path
    shims: Path
    installs: Path
    """The stand-in uv appends each `uv tool install` call here."""

    @property
    def root(self) -> Path:
        return (self.home / ".local" / "share" / "gateseal").resolve()

    @property
    def template(self) -> Path:
        """The template folder that an earlier gateseal setup wrote."""
        return self.root / "git-template"

    def calls(self) -> list[list[str]]:
        if not self.installs.exists():
            return []
        return [json.loads(line) for line in self.installs.read_text().splitlines()]

    def shim(self, name, source):
        """Put a Python program named name first on PATH."""
        self.remove(name)
        program(self.shims / name, source)

    def remove(self, name):
        """Remove the program named name, a link to Git included."""
        # Writing through a symlink to the real tool would replace that tool.
        for found in self.shims.glob(f"{name}*"):
            found.unlink()

    def link_git(self):
        """Put the real Git on PATH, as a link where Git's folder holds more."""
        if not ON_WINDOWS:
            (self.shims / "git").symlink_to(GIT)


def gateseal(*arguments):
    output = io.StringIO()
    with contextlib.redirect_stdout(output):
        code = main(["--json", *map(str, arguments)])
    return code, json.loads(output.getvalue())


def message(result):
    return result["diagnostics"][0]["message"]


def notes(result):
    return [d for d in result["diagnostics"] if d["severity"] != "info"]


@pytest.fixture
def machine(tmp_path, monkeypatch):
    home = tmp_path / "home ü"
    home.mkdir()
    shims = tmp_path / "shims"
    shims.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(home / ".gitconfig"))
    monkeypatch.setenv("PRE_COMMIT_HOME", str(tmp_path / "pre-commit home"))
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    monkeypatch.delenv("GIT_TEMPLATE_DIR", raising=False)
    monkeypatch.setenv("PATH", os.pathsep.join([str(shims), *SYSTEM_PATH]))
    monkeypatch.setattr(setup, "PYTHON", PYTHON)
    # A command that loses its --repo then fails here instead of finding the
    # repository that runs the tests.
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    result = Machine(home, shims, tmp_path / "uv installs")
    result.link_git()
    result.shim("uv", UV_INSTALL.format(installs=str(result.installs)) + RUN_UV)
    return result


def repository(path, *options):
    """Make a repository without Git's sample hooks."""
    initial = ["--quiet", "--initial-branch=main", "--template="]
    success(["git", "init", *initial, *options, path], "/")
    success(["git", "config", "user.name", "gateseal test"], path)
    success(["git", "config", "user.email", "gateseal@example.invalid"], path)
    return path


def commit(root, env=None):
    (root / "file.txt").write_text("content\n")
    success(["git", "add", "file.txt"], root)
    return process(["git", "commit", "--quiet", "-m", "Add a file"], root, env)


def set_up(root):
    """Set up the clone at root, and return what changed and the notes."""
    changed, notes = setup.set_up(locate_worktree(root))
    return list(changed), list(notes)


def install_call(machine):
    """Return the uv call that installs the pinned pre-commit."""
    tools = machine.root / "tools"
    return ["tool", "install", "--reinstall", "--force", "--python"] + [
        setup.python_request(),
        f"pre-commit=={setup.PRE_COMMIT}",
        str(tools),
        str(machine.root / "bin"),
    ]


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        (None, "home/.local/share/gateseal"),
        ("", "home/.local/share/gateseal"),
        ("relative/data", "home/.local/share/gateseal"),
        ("{tmp}/data", "data/gateseal"),
    ],
)
def test_data_root_follows_an_absolute_xdg_data_home(
    tmp_path, monkeypatch, data, expected
):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
    if data is None:
        monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    else:
        monkeypatch.setenv("XDG_DATA_HOME", data.format(tmp=tmp_path))
    assert setup.data_root() == (tmp_path / expected).resolve()


def test_configure_installs_pre_commit_and_the_launcher_in_that_clone_only(
    machine, tmp_path
):
    clone = repository(tmp_path / "clone")
    code, result = gateseal("--repo", clone, "configure", "--capability", "hygiene")
    hook = clone / ".git" / "hooks" / "pre-commit"
    assert (code, result["code"]) == (0, "configured")
    assert result["changed"][-2:] == [str(machine.root / "tools/pre-commit"), str(hook)]
    assert notes(result) == []
    assert machine.calls() == [install_call(machine)]
    launcher = hook.read_text()
    python = setup.Layout(machine.root).python
    assert f"INSTALL_PYTHON={shlex.quote(str(python))}\n" in launcher
    assert "--hook-type=pre-commit --skip-on-missing-config)" in launcher
    if not ON_WINDOWS:  # Windows keeps no mode bits.
        assert hook.stat().st_mode & 0o777 == 0o755
    assert sorted(p.name for p in hook.parent.iterdir()) == ["pre-commit"]
    assert not (machine.home / ".gitconfig").exists()
    other = tmp_path / "other"
    success(["git", "init", "--quiet", "--initial-branch=main", other], "/")
    success(["git", "config", "user.name", "gateseal test"], other)
    success(["git", "config", "user.email", "gateseal@example.invalid"], other)
    assert not (other / ".git" / "hooks" / "pre-commit").exists()
    committed = commit(other)
    assert committed.returncode == 0, committed.stdout + committed.stderr
    assert committed.stdout + committed.stderr == ""


def test_configure_in_a_ci_job_installs_nothing(machine, tmp_path, monkeypatch):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    clone = repository(tmp_path / "clone")
    code, result = gateseal("--repo", clone, "configure", "--capability", "hygiene")
    assert (code, result["code"]) == (0, "configured")
    assert machine.calls() == []
    assert not (clone / ".git" / "hooks").exists()
    assert not machine.root.exists()


def test_pre_commit_installs_the_pinned_pre_commit_once(machine):
    assert setup.pre_commit() == str(setup.Layout(machine.root).python)
    assert machine.calls() == [install_call(machine)]
    assert setup.pre_commit_problem() is None
    assert setup.pre_commit() == str(setup.Layout(machine.root).python)
    assert len(machine.calls()) == 1


def test_the_pre_commit_problem_names_a_missing_or_older_pre_commit(
    machine, monkeypatch
):
    tools = machine.root / "tools"
    assert setup.pre_commit_problem() == (
        f"The pre-commit that gateseal installs under {tools} is missing or does "
        "not start."
    )
    setup.pre_commit()
    monkeypatch.setattr(setup, "PRE_COMMIT", OLDER)
    assert setup.pre_commit_problem() is None
    monkeypatch.setattr(setup, "PRE_COMMIT", NEWER)
    assert setup.pre_commit_problem() == (
        f"gateseal {__version__} needs pre-commit {NEWER} or newer, but "
        f"pre-commit {INSTALLED} is installed under {tools}."
    )
    assert len(machine.calls()) == 1


def test_pre_commit_keeps_a_newer_pre_commit(machine, monkeypatch):
    setup.pre_commit()
    monkeypatch.setattr(setup, "PRE_COMMIT", OLDER)
    setup.pre_commit()
    assert len(machine.calls()) == 1


@pytest.mark.parametrize("named", ["python", "untrusted python", "newer pre-commit"])
def test_pre_commit_reinstalls_pre_commit_on_another_named_version(
    machine, monkeypatch, named
):
    setup.pre_commit()
    if named == "python":
        # A prefix of the running version without its dot, such as 3.1 of 3.14.
        monkeypatch.setattr(setup, "PYTHON", PYTHON[:3])
    elif named == "untrusted python":
        line = tuple(sys.version_info[:2])
        monkeypatch.setitem(FIRST_TRUSTED, line, sys.version_info.micro + 1)
    else:
        monkeypatch.setattr(setup, "PRE_COMMIT", NEWER)
    setup.pre_commit()
    assert machine.calls()[1][5:7] == [
        setup.python_request(),
        f"pre-commit=={setup.PRE_COMMIT}",
    ]


def test_pre_commit_reinstalls_a_broken_pre_commit(machine):
    setup.pre_commit()
    python = setup.Layout(machine.root).python
    python.unlink()
    python.symlink_to(machine.home / "removed python")
    setup.pre_commit()
    assert len(machine.calls()) == 2


def test_pre_commit_reinstalls_a_newer_pre_commit_without_its_code(machine):
    setup.pre_commit()
    (pth,) = (machine.root / "tools" / "pre-commit").rglob("test.pth")
    pth.unlink()
    info = pth.parent / f"pre_commit-{NEWER}.dist-info"
    info.mkdir()
    (info / "METADATA").write_text(f"Name: pre-commit\nVersion: {NEWER}\n")
    assert "missing or does not start" in str(setup.pre_commit_problem())
    setup.pre_commit()
    assert len(machine.calls()) == 2


def test_configure_keeps_its_files_and_warns_when_the_install_fails(machine, tmp_path):
    machine.shim(
        "uv",
        'if args[:2] == ["tool", "install"]:\n'
        '    say("No network")\n'
        "    sys.exit(2)\n" + RUN_UV,
    )
    clone = repository(tmp_path / "clone")
    code, result = gateseal("--repo", clone, "configure", "--capability", "hygiene")
    assert (code, result["code"]) == (0, "configured")
    assert "gateseal.lock" in result["changed"]
    assert notes(result) == [
        {"severity": "warning", "category": "tool_failed", "message": "No network\n"}
    ]
    assert result["next_steps"][-1] == (
        "Fix what uv reports, then run the command again."
    )
    assert not (clone / ".git" / "hooks").exists()


def test_a_command_that_cannot_install_pre_commit_leaves_the_template_to_the_next(
    machine, tmp_path
):
    """The next command that installs pre-commit removes it and says so."""
    (machine.template / "hooks").mkdir(parents=True)
    success(["git", "config", "--global", "init.templateDir", machine.template], "/")
    offline = 'if args[:2] == ["tool", "install"]:\n    sys.exit(2)\n' + RUN_UV
    machine.shim("uv", offline)
    clone = repository(tmp_path / "clone")
    code, result = gateseal("--repo", clone, "configure", "--capability", "hygiene")
    assert (code, result["code"]) == (0, "configured")
    assert "init.templateDir" not in result["changed"]
    assert template_setting() == str(machine.template)
    assert machine.template.is_dir()
    machine.shim("uv", UV_INSTALL.format(installs=str(machine.installs)) + RUN_UV)
    code, result = gateseal("--repo", clone, "configure", "--capability", "hygiene")
    assert code == 0
    assert "init.templateDir" in result["changed"]
    assert "template_removed" in [d["category"] for d in result["diagnostics"]]
    assert template_setting() is None
    assert not machine.template.exists()


def test_a_missing_uv_is_named_with_its_minimum_version(machine, monkeypatch):
    machine.remove("uv")
    # Windows links no Git into the shims, but Git's own folder holds no uv.
    path = [str(machine.shims), *SYSTEM_PATH[:1]] if ON_WINDOWS else [machine.shims]
    monkeypatch.setenv("PATH", os.pathsep.join(map(str, path)))
    with pytest.raises(GatesealError) as failure:
        setup.pre_commit()
    assert (failure.value.code, failure.value.exit_code) == ("missing_prerequisite", 4)
    assert str(failure.value) == (
        "gateseal needs uv 0.13.6 or later to install pre-commit, and none is on PATH."
    )
    assert failure.value.next_step == (
        "Install uv 0.13.6 or later, then run the command again."
    )
    assert not machine.root.exists()


def test_an_old_uv_is_refused_and_the_oldest_supported_one_installs(machine):
    machine.shim("uv", 'say("uv 0.13.5")\n')
    with pytest.raises(GatesealError) as failure:
        setup.pre_commit()
    assert failure.value.code == "uv_version_mismatch"
    assert str(failure.value).endswith("requires uv 0.13.6 or later.")
    machine.shim(
        "uv",
        'if args[:1] == ["--version"]:\n'
        '    say("uv 0.13.6")\n'
        "    sys.exit(0)\n"
        + UV_INSTALL.format(installs=str(machine.installs))
        + RUN_UV,
    )
    setup.pre_commit()
    assert machine.calls() == [install_call(machine)]


def template_setting():
    found = process(["git", "config", "--global", "init.templateDir"], "/")
    return found.stdout.removesuffix("\n") if found.returncode == 0 else None


@pytest.mark.parametrize("named", ["absolute", "tilde", "symlink", "deleted"])
def test_set_up_removes_the_template_of_an_earlier_setup(machine, tmp_path, named):
    """An earlier gateseal setup named its template in the global init.templateDir.

    A run that stopped after it deleted the folder left the setting.
    """
    if named != "deleted":
        (machine.template / "hooks").mkdir(parents=True)
        (machine.template / "hooks" / "pre-commit").write_text("#!/bin/sh\n")
    value = str(machine.template)
    if named == "tilde":
        value = "~/.local/share/gateseal/git-template"
    elif named == "symlink":
        value = str(machine.home / "templates")
        Path(value).symlink_to(machine.template, target_is_directory=True)
    success(["git", "config", "--global", "init.templateDir", value], "/")
    clone = repository(tmp_path / "clone")
    changed, found = set_up(clone)
    assert changed[-1] == "init.templateDir"
    assert found == [
        Note(
            "info",
            "template_removed",
            f"gateseal unset the global init.templateDir and deleted "
            f"{machine.template}, so new clones no longer run pre-commit at git "
            "commit. A clone of a gateseal repository gets its launcher from its "
            "first gateseal command.",
        )
    ]
    assert template_setting() is None
    assert not machine.template.exists()
    assert set_up(clone) == ([], [])


def test_set_up_leaves_another_template_setting(machine, tmp_path):
    other = machine.home / "my templates"
    (other / "hooks").mkdir(parents=True)
    success(["git", "config", "--global", "init.templateDir", other], "/")
    changed, found = set_up(repository(tmp_path / "clone"))
    assert "init.templateDir" not in changed
    assert found == []
    assert template_setting() == str(other)
    assert (other / "hooks").is_dir()


@pytest.mark.parametrize("setting", ["init.templateDir", "core.hooksPath"])
@pytest.mark.parametrize("status", [2, 128])
def test_set_up_stops_when_git_cannot_read_a_setting(
    machine, tmp_path, setting, status
):
    clone = repository(tmp_path / "clone")
    machine.shim(
        "git",
        'joined = " ".join(args)\n'
        'if joined.startswith("config --includes ") and '
        f"joined.endswith({setting!r}):\n"
        '    say("cannot read")\n'
        f"    sys.exit({status})\n" + RUN_GIT,
    )
    with pytest.raises(GatesealError) as failure:
        set_up(clone)
    assert (failure.value.code, failure.value.exit_code) == ("tool_failed", 4)
    assert str(failure.value) == "cannot read\n"
    assert (
        failure.value.next_step == "Fix what Git reports, then run the command again."
    )
    hooks = (clone / ".git" / "hooks").exists()
    assert hooks == (setting == "init.templateDir")


def test_set_up_leaves_the_hooks_of_a_custom_hooks_path_and_warns(machine, tmp_path):
    clone = repository(tmp_path / "clone")
    hook = clone / ".git" / "hooks" / "pre-commit"
    hook.parent.mkdir()
    hook.write_bytes(b"#!/bin/sh\n")
    success(["git", "config", "core.hooksPath", "elsewhere"], clone)
    changed, found = set_up(clone)
    assert changed == [str(machine.root / "tools/pre-commit")]
    assert found == [
        Note(
            "warning",
            "custom_hooks_path",
            f"Git's core.hooksPath names elsewhere, so Git skips the launchers in "
            f"{hook.parent}, and gateseal left them as they are.",
        )
    ]
    assert sorted(p.name for p in hook.parent.iterdir()) == ["pre-commit"]
    assert hook.read_bytes() == b"#!/bin/sh\n"


def test_set_up_installs_the_commit_launcher_once(machine, tmp_path):
    clone = repository(tmp_path / "clone")
    hook = clone / ".git" / "hooks" / "pre-commit"
    assert set_up(clone) == ([str(machine.root / "tools/pre-commit"), str(hook)], [])
    assert hook.read_bytes() == setup.commit_launcher()
    assert sorted(p.name for p in hook.parent.iterdir()) == ["pre-commit"]
    written = hook.stat().st_mtime_ns
    assert set_up(clone) == ([], [])
    assert hook.stat().st_mtime_ns == written


@MODE_BITS
def test_set_up_restores_a_hook_without_execute_permission(machine, tmp_path):
    clone = repository(tmp_path / "clone")
    set_up(clone)
    hook = clone / ".git" / "hooks" / "pre-commit"
    launcher = hook.read_bytes()
    hook.chmod(0o644)
    assert set_up(clone) == ([str(hook)], [])
    assert hook.read_bytes() == launcher
    assert hook.stat().st_mode & 0o777 == 0o755
    assert len(machine.calls()) == 1


def test_set_up_keeps_another_tools_hook_and_runs_both(machine, tmp_path):
    clone = repository(tmp_path / "clone with a hook")
    hook = clone / ".git" / "hooks" / "pre-commit"
    hook.parent.mkdir()
    # pre-commit on Windows finds only an interpreter that env names.
    ran = (tmp_path / "other tool ran").as_posix()
    hook.write_text(f'#!/usr/bin/env sh\necho ran > "{ran}"\n')
    hook.chmod(0o755)
    changed, found = set_up(clone)
    assert changed[-1] == str(hook)
    legacy = hook.with_name("pre-commit.legacy")
    assert found == [
        Note(
            "info",
            "legacy_hook",
            f"The launcher {hook} runs the earlier hook, which pre-commit keeps "
            f"as {legacy}.",
        )
    ]
    (clone / ".pre-commit-config.yaml").write_text(
        "repos:\n- repo: local\n  hooks:\n  - id: mine\n    name: mine\n"
        "    language: unsupported\n    pass_filenames: false\n"
        f"    entry: sh -c 'echo ran > \"{tmp_path}/pre-commit ran\"'\n"
    )
    success(["git", "add", ".pre-commit-config.yaml"], clone)
    committed = commit(clone)
    assert committed.returncode == 0, committed.stdout + committed.stderr
    assert (tmp_path / "other tool ran").read_text() == "ran\n"
    assert (tmp_path / "pre-commit ran").read_text() == "ran\n"


def test_set_up_makes_a_kept_hook_one_that_pre_commit_can_start(machine, tmp_path):
    """pre-commit starts no hook whose first line names a path that is no file,
    as /bin/sh is on Windows, where Git LFS writes its hook with that line."""
    clone = repository(tmp_path / "clone")
    hook = clone / ".git" / "hooks" / "pre-commit"
    hook.parent.mkdir()
    ran = (tmp_path / "kept hook ran").as_posix()
    hook.write_text(f'#!/nowhere/bin/sh -e\necho ran > "{ran}"\n')
    hook.chmod(0o700)
    mode = hook.stat().st_mode
    legacy = hook.with_name("pre-commit.legacy")
    assert set_up(clone)[0][-2:] == [str(hook), str(legacy)]
    assert legacy.read_text() == f'#!/usr/bin/env sh -e\necho ran > "{ran}"\n'
    assert legacy.stat().st_mode == mode
    committed = commit(clone)
    assert committed.returncode == 0, committed.stdout + committed.stderr
    assert (tmp_path / "kept hook ran").read_text() == "ran\n"
    assert set_up(clone) == ([], [])


def test_set_up_leaves_a_kept_hook_that_no_launcher_runs(machine, tmp_path):
    clone = repository(tmp_path / "clone")
    left = clone / ".git" / "hooks" / "pre-push.legacy"
    left.parent.mkdir()
    left.write_text("#!/nowhere/bin/sh\n")
    assert set_up(clone)[0][-1] == str(left.with_name("pre-commit"))
    assert left.read_text() == "#!/nowhere/bin/sh\n"


def test_set_up_leaves_a_kept_hook_that_is_a_link(machine, tmp_path):
    clone = repository(tmp_path / "clone")
    hook = clone / ".git" / "hooks" / "pre-commit"
    hook.parent.mkdir()
    shared = tmp_path / "shared hook"
    shared.write_text("#!/nowhere/bin/sh\n")
    hook.symlink_to(shared)
    assert set_up(clone)[0][-1] == str(hook)
    assert hook.with_name("pre-commit.legacy").is_symlink()
    assert shared.read_text() == "#!/nowhere/bin/sh\n"


@pytest.mark.parametrize("folder", ["my\\ tools", '"my tools"', "'my tools'"])
def test_set_up_leaves_a_kept_hook_that_escapes_a_space_in_its_path(
    machine, tmp_path, folder
):
    """pre-commit reads such a path as one word, so the hook may work as it is."""
    clone = repository(tmp_path / "clone")
    hook = clone / ".git" / "hooks" / "pre-commit"
    hook.parent.mkdir()
    kept = f"#!/nowhere/{folder}/sh\n"
    hook.write_text(kept)
    assert set_up(clone)[0][-1] == str(hook)
    assert hook.with_name("pre-commit.legacy").read_text() == kept


def test_set_up_installs_a_launcher_in_a_hooks_folder_that_is_a_link(machine, tmp_path):
    clone = repository(tmp_path / "clone")
    shared = tmp_path / "shared hooks"
    shared.mkdir()
    (clone / ".git" / "hooks").symlink_to(shared, target_is_directory=True)
    (shared / "pre-push").write_text("#!/nowhere/bin/sh\n")
    set_up(clone)
    assert sorted(p.name for p in shared.iterdir()) == ["pre-commit", "pre-push"]


def test_set_up_leaves_a_kept_hook_whose_interpreter_is_a_file(machine, tmp_path):
    clone = repository(tmp_path / "clone")
    hook = clone / ".git" / "hooks" / "pre-commit"
    hook.parent.mkdir()
    kept = f"#!{Path(sys.executable).as_posix()}\n"
    hook.write_text(kept)
    hook.chmod(0o755)
    assert set_up(clone)[0][-1] == str(hook)
    assert hook.with_name("pre-commit.legacy").read_text() == kept


def configuration(log, *launchers):
    """Return a configuration as gateseal generates it, with a hook at a push.

    It is JSON, which pre-commit reads as YAML. launchers are the hook types
    that it asks pre-commit install for.
    """
    hook = {"id": "slow", "name": "slow", "language": "unsupported"}
    hook |= {"pass_filenames": False, "stages": ["pre-push"]}
    hook["entry"] = f"sh -c 'echo pre-commit >> \"{log}\"'"
    config: dict[str, object] = {"repos": [{"repo": "local", "hooks": [hook]}]}
    if launchers:
        config["default_install_hook_types"] = list(launchers)
    return json.dumps(config)


def test_set_up_installs_the_push_launcher_only_where_the_configuration_asks(
    machine, tmp_path
):
    """Git LFS can write its push hook where no push launcher is."""
    clone = repository(tmp_path / "clone")
    hooks = clone / ".git" / "hooks"
    config = clone / ".pre-commit-config.yaml"
    config.write_text(configuration(tmp_path / "log"))
    set_up(clone)
    assert [p.name for p in hooks.iterdir()] == ["pre-commit"]
    config.write_text(configuration(tmp_path / "log", "pre-commit", "pre-push"))
    assert set_up(clone) == ([str(hooks / "pre-push"), setup.UPLOAD_HOOK], [])
    assert sorted(p.name for p in hooks.iterdir()) == ["pre-commit", "pre-push"]
    launcher = setup.commit_launcher()
    assert (hooks / "pre-commit").read_bytes() == launcher
    pushed = (hooks / "pre-push").read_bytes()
    assert pushed == setup.push_launcher(launcher) != launcher
    if not ON_WINDOWS:  # Windows keeps no mode bits.
        assert (hooks / "pre-push").stat().st_mode & 0o777 == 0o755
    assert set_up(clone) == ([], [])


@pytest.mark.parametrize(
    ("config", "written"),
    [
        (configuration("log", "pre-push"), ["pre-commit", "pre-push"]),
        (configuration("log", "commit-msg", "pre-push"), ["pre-commit", "pre-push"]),
        (configuration("log", "commit-msg"), ["pre-commit"]),
        ("default_install_hook_types: [pre-push]\nrepos: []\n", ["pre-commit"]),
        ('{"default_install_hook_types": "pre-push", "repos": []}', ["pre-commit"]),
        ('["pre-push"]', ["pre-commit"]),
        (None, ["pre-commit"]),
    ],
    ids=["push alone", "push and another", "another", "yaml", "text", "list", "none"],
)
def test_set_up_writes_the_commit_launcher_and_no_launcher_of_another_type(
    machine, tmp_path, config, written
):
    """Only the configuration that gateseal generates, as JSON, gets a push launcher."""
    clone = repository(tmp_path / "clone")
    if config is not None:
        (clone / ".pre-commit-config.yaml").write_text(config)
    changed, _ = set_up(clone)
    hooks = clone / ".git" / "hooks"
    expected = [str(hooks / name) for name in written]
    expected += [setup.UPLOAD_HOOK] if "pre-push" in written else []
    assert changed[-len(expected) :] == expected
    assert sorted(p.name for p in hooks.iterdir()) == written


def test_a_branch_without_checks_at_a_push_keeps_the_push_launcher(machine, tmp_path):
    """A push from the branch with checks at a push then runs them at once."""
    remote = tmp_path / "remote.git"
    success(["git", "init", "--quiet", "--bare", "--template=", remote], tmp_path)
    clone = repository(tmp_path / "clone")
    log = tmp_path / "log"
    config = clone / ".pre-commit-config.yaml"
    config.write_text(configuration(log, "pre-commit", "pre-push"))
    set_up(clone)
    success(["git", "add", config.name], clone)
    success(["git", "commit", "--quiet", "-m", "Check at a push"], clone)
    success(["git", "switch", "--quiet", "-c", "plain"], clone)
    config.write_text(configuration(log))
    success(["git", "commit", "--quiet", "-am", "No check at a push"], clone)
    hooks = clone / ".git" / "hooks"
    launchers = {path: path.read_bytes() for path in hooks.iterdir()}
    upload = success(["git", "config", "--get-regexp", r"^hook\."], clone).stdout
    assert set_up(clone) == ([], [])
    assert {path: path.read_bytes() for path in hooks.iterdir()} == launchers
    assert success(["git", "config", "--get-regexp", r"^hook\."], clone).stdout == (
        upload
    )
    success(["git", "switch", "--quiet", "main"], clone)
    success(["git", "push", "--quiet", remote, "main"], clone)
    assert log.read_text() == "pre-commit\n"


def test_set_up_keeps_a_push_launcher_that_it_did_not_write(machine, tmp_path):
    """Another pre-commit's launcher names another Python, and may run its hooks."""
    clone = repository(tmp_path / "clone")
    set_up(clone)
    hook = clone / ".git" / "hooks" / "pre-push"
    other = setup.push_launcher(setup.commit_launcher()) + b"# another\n"
    hook.write_bytes(other)
    hook.chmod(0o755)
    assert set_up(clone) == ([], [])
    assert hook.read_bytes() == other


SECOND = 10**9
"""A time that each file system keeps exactly, in nanoseconds."""


def test_set_up_leaves_current_launchers_as_they_are(machine, tmp_path):
    """pre-commit install would write each again, and cannot write a read-only one."""
    clone = repository(tmp_path / "clone")
    (clone / ".pre-commit-config.yaml").write_text(
        configuration(tmp_path / "log", "pre-commit", "pre-push")
    )
    set_up(clone)
    hooks = [clone / ".git" / "hooks" / name for name in ("pre-commit", "pre-push")]
    for hook in hooks:
        hook.chmod(0o555)
        os.utime(hook, ns=(SECOND, SECOND))
    assert set_up(clone) == ([], [])
    assert [hook.stat().st_mtime_ns for hook in hooks] == [SECOND, SECOND]


def linked_worktree(clone, path):
    success(["git", "commit", "--quiet", "--allow-empty", "-m", "Start"], clone)
    success(["git", "worktree", "add", "--quiet", "--detach", path], clone)
    return path


def test_set_up_writes_the_push_launcher_that_another_worktree_asks_for(
    machine, tmp_path
):
    """The worktrees of a clone share its launchers."""
    clone = repository(tmp_path / "clone")
    set_up(clone)
    linked = linked_worktree(clone, tmp_path / "linked ü")
    hook = clone / ".git" / "hooks" / "pre-push"
    config = linked / ".pre-commit-config.yaml"
    config.write_text(configuration(tmp_path / "log", "pre-commit", "pre-push"))
    assert set_up(clone) == ([str(hook), setup.UPLOAD_HOOK], [])
    assert set_up(clone) == ([], [])
    config.unlink()
    assert set_up(clone) == ([], [])
    assert hook.exists()


@MODE_BITS
def test_set_up_restores_a_push_launcher_without_execute_permission(machine, tmp_path):
    clone = repository(tmp_path / "clone")
    (clone / ".pre-commit-config.yaml").write_text(
        configuration(tmp_path / "log", "pre-commit", "pre-push")
    )
    set_up(clone)
    hook = clone / ".git" / "hooks" / "pre-push"
    hook.chmod(0o644)
    assert set_up(clone) == ([str(hook)], [])
    assert hook.stat().st_mode & 0o777 == 0o755


def test_set_up_keeps_another_tools_push_hook_and_a_push_runs_both(machine, tmp_path):
    """pre-commit runs the kept hook first, as Git LFS needs for its upload."""
    remote = tmp_path / "remote.git"
    success(["git", "init", "--quiet", "--bare", "--template=", remote], tmp_path)
    clone = repository(tmp_path / "clone")
    set_up(clone)
    log = tmp_path / "log"
    hook = clone / ".git" / "hooks" / "pre-push"
    # pre-commit on Windows finds only an interpreter that env names.
    hook.write_text(f'#!/usr/bin/env sh\necho "other tool $1" >> "{log.as_posix()}"\n')
    hook.chmod(0o755)
    (clone / ".pre-commit-config.yaml").write_text(
        configuration(log, "pre-commit", "pre-push")
    )
    legacy = hook.with_name("pre-push.legacy")
    assert set_up(clone) == (
        [str(hook), setup.UPLOAD_HOOK],
        [
            Note(
                "info",
                "legacy_hook",
                f"The launcher {hook} runs the earlier hook, which pre-commit "
                f"keeps as {legacy}.",
            )
        ],
    )
    success(["git", "add", ".pre-commit-config.yaml"], clone)
    committed = commit(clone)
    assert committed.returncode == 0, committed.stdout + committed.stderr
    assert not log.exists()
    success(["git", "push", "--quiet", remote, "main"], clone)
    assert log.read_text() == f"other tool {remote}\npre-commit\n"


def test_a_command_outside_a_repository_changes_nothing(machine, tmp_path):
    folder = tmp_path / "not a clone"
    folder.mkdir()
    code, result = gateseal("--repo", folder, "fetch")
    assert (code, result["code"]) == (2, "not_a_repository")
    assert not machine.root.exists()


def test_setup_is_no_command():
    code, result = gateseal("setup")
    assert (code, result["code"]) == (2, "invalid_invocation")
