"""Set up the owned pre-commit and its launcher, with a uv that builds no wheel.

The stand-in uv answers `uv tool install` with a virtual environment that
reads the test interpreter's pre-commit through a .pth file, so the launcher,
the template and the clones are pre-commit's own, offline and on every Python.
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
from gateseal.diagnostics import GatesealError
from gateseal.python_releases import FIRST_TRUSTED
from installation import process, success
from stand_ins import program

PYTHON = "{}.{}".format(*sys.version_info)
GIT = shutil.which("git")
UV = shutil.which("uv")
SITE = Path(pre_commit.__file__).parents[1]
MISE = "2026.10.25 linux-x64 (2026-10-25)"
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
    def launcher(self) -> Path:
        return self.root / "git-template" / "hooks" / "pre-commit"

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
    # A refresh that loses its --repo then fails here instead of finding the
    # repository that runs the tests.
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    result = Machine(home, shims, tmp_path / "uv installs")
    result.link_git()
    result.shim("uv", UV_INSTALL.format(installs=str(result.installs)) + RUN_UV)
    result.shim("mise", f"say({MISE!r})\n")
    return result


def repository(path, *options):
    success(["git", "init", "--quiet", "--initial-branch=main", *options, path], "/")
    success(["git", "config", "user.name", "gateseal test"], path)
    success(["git", "config", "user.email", "gateseal@example.invalid"], path)
    return path


def commit(root, env=None):
    (root / "file.txt").write_text("content\n")
    success(["git", "add", "file.txt"], root)
    return process(["git", "commit", "--quiet", "-m", "Add a file"], root, env)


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


def test_setup_installs_pre_commit_and_the_launcher_for_new_clones(machine, tmp_path):
    code, result = gateseal("setup")
    assert (code, result["code"], result["status"]) == (0, "set_up", "changed")
    tools = machine.root / "tools"
    assert result["changed"] == [
        str(tools / "pre-commit"),
        str(machine.launcher),
        "init.templateDir",
    ]
    version = setup.PRE_COMMIT
    assert machine.calls() == [
        ["tool", "install", "--reinstall", "--python", setup.python_request()]
        + [f"pre-commit=={version}", str(tools), str(machine.root / "bin")]
    ]
    assert message(result) == (
        f"pre-commit {version} and its commit launcher are set up. "
        "Every new clone runs pre-commit at git commit."
    )
    assert result["next_steps"] == [
        "Run gateseal setup --refresh in each clone you made before."
    ]
    assert notes(result) == []
    configured = success(["git", "config", "--global", "init.templateDir"], "/")
    assert configured.stdout == f"{machine.root / 'git-template'}\n"
    launcher = machine.launcher.read_text()
    python = setup.Layout(machine.root).python
    assert f"INSTALL_PYTHON={shlex.quote(str(python))}\n" in launcher
    assert "--hook-type=pre-commit --skip-on-missing-config)" in launcher
    if not ON_WINDOWS:  # Windows keeps no mode bits.
        assert machine.launcher.stat().st_mode & 0o777 == 0o755
    assert sorted(p.name for p in machine.launcher.parent.iterdir()) == ["pre-commit"]
    clone = repository(tmp_path / "new clone")
    assert sorted(p.name for p in (clone / ".git" / "hooks").iterdir()) == [
        "pre-commit"
    ]
    assert (clone / ".git/hooks/pre-commit").read_text() == launcher
    committed = commit(clone)
    assert committed.returncode == 0, committed.stdout + committed.stderr
    assert "config file not found. Skipping `pre-commit`." in committed.stderr


def test_only_the_pre_commit_that_setup_installed_is_required(machine):
    with pytest.raises(GatesealError) as failure:
        setup.require_pre_commit()
    assert (failure.value.code, failure.value.exit_code, failure.value.next_step) == (
        "needs_setup",
        3,
        "gateseal setup",
    )
    assert str(machine.root / "tools") in str(failure.value)
    assert gateseal("setup")[0] == 0
    python = setup.Layout(machine.root).python
    assert setup.require_pre_commit() == str(python)


def test_a_release_accepts_a_newer_pre_commit_and_names_an_older_one(
    machine, monkeypatch
):
    gateseal("setup")
    python = str(setup.Layout(machine.root).python)
    monkeypatch.setattr(setup, "PRE_COMMIT", OLDER)
    assert setup.require_pre_commit() == python
    monkeypatch.setattr(setup, "PRE_COMMIT", NEWER)
    with pytest.raises(GatesealError) as failure:
        setup.require_pre_commit()
    assert (failure.value.code, failure.value.exit_code, failure.value.next_step) == (
        "needs_setup",
        3,
        f"uvx gateseal@{__version__} setup",
    )
    assert str(failure.value) == (
        f"gateseal {__version__} needs pre-commit {NEWER} or newer, but gateseal "
        f"setup installed pre-commit {INSTALLED} under {machine.root / 'tools'}."
    )


def test_setup_keeps_a_newer_pre_commit(machine, monkeypatch):
    gateseal("setup")
    launcher = machine.launcher.read_bytes()
    monkeypatch.setattr(setup, "PRE_COMMIT", OLDER)
    code, result = gateseal("setup")
    assert (code, result["code"], result["changed"]) == (0, "already_set_up", [])
    assert message(result).startswith(
        f"pre-commit {INSTALLED} and its commit launcher were already set up."
    )
    assert len(machine.calls()) == 1
    assert machine.launcher.read_bytes() == launcher


def test_a_second_setup_changes_nothing(machine):
    gateseal("setup")
    config = (machine.home / ".gitconfig").read_bytes()
    written = machine.launcher.stat().st_mtime_ns
    code, result = gateseal("setup")
    assert (code, result["code"], result["status"]) == (0, "already_set_up", "ok")
    assert result["changed"] == []
    assert message(result).endswith(
        "commit launcher were already set up. Every new clone runs pre-commit at "
        "git commit. Nothing changed."
    )
    assert len(machine.calls()) == 1
    assert machine.launcher.stat().st_mtime_ns == written
    assert (machine.home / ".gitconfig").read_bytes() == config


def test_setup_restores_a_changed_launcher(machine):
    gateseal("setup")
    launcher = machine.launcher.read_bytes()
    machine.launcher.write_text("#!/bin/sh\nexit 0\n")
    code, result = gateseal("setup")
    assert (code, result["changed"]) == (0, [str(machine.launcher)])
    assert machine.launcher.read_bytes() == launcher


@MODE_BITS
def test_setup_restores_a_launcher_without_execute_permission(machine):
    gateseal("setup")
    launcher = machine.launcher.read_bytes()
    machine.launcher.chmod(0o644)
    code, result = gateseal("setup")
    assert (code, result["code"], result["status"]) == (0, "set_up", "changed")
    assert result["changed"] == [str(machine.launcher)]
    assert machine.launcher.read_bytes() == launcher
    assert machine.launcher.stat().st_mode & 0o777 == 0o755
    assert len(machine.calls()) == 1


@pytest.mark.parametrize("named", ["python", "untrusted python", "newer pre-commit"])
def test_setup_reinstalls_pre_commit_on_another_named_version(
    machine, monkeypatch, named
):
    gateseal("setup")
    if named == "python":
        # A prefix of the running version without its dot, such as 3.1 of 3.14.
        monkeypatch.setattr(setup, "PYTHON", PYTHON[:3])
    elif named == "untrusted python":
        line = tuple(sys.version_info[:2])
        monkeypatch.setitem(FIRST_TRUSTED, line, sys.version_info.micro + 1)
    else:
        monkeypatch.setattr(setup, "PRE_COMMIT", NEWER)
    code, result = gateseal("setup")
    assert (code, result["changed"][0]) == (0, str(machine.root / "tools/pre-commit"))
    assert machine.calls()[1][4:6] == [
        setup.python_request(),
        f"pre-commit=={setup.PRE_COMMIT}",
    ]


def test_setup_reinstalls_a_broken_pre_commit(machine):
    gateseal("setup")
    python = setup.Layout(machine.root).python
    python.unlink()
    python.symlink_to(machine.home / "removed python")
    code, result = gateseal("setup")
    assert (code, result["code"]) == (0, "set_up")
    assert len(machine.calls()) == 2


def test_setup_reinstalls_a_newer_pre_commit_without_its_code(machine):
    gateseal("setup")
    (pth,) = (machine.root / "tools" / "pre-commit").rglob("test.pth")
    pth.unlink()
    info = pth.parent / f"pre_commit-{NEWER}.dist-info"
    info.mkdir()
    (info / "METADATA").write_text(f"Name: pre-commit\nVersion: {NEWER}\n")
    with pytest.raises(GatesealError, match="missing or does not start"):
        setup.require_pre_commit()
    code, result = gateseal("setup")
    assert (code, result["code"]) == (0, "set_up")
    assert len(machine.calls()) == 2


@pytest.mark.parametrize("environment_template", [False, True])
def test_setup_refuses_another_template_folder_and_changes_nothing(
    machine, monkeypatch, environment_template
):
    if environment_template:
        monkeypatch.setenv("GIT_TEMPLATE_DIR", str(machine.root / "git-template"))
    other = machine.home / "my templates"
    success(["git", "config", "--global", "init.templateDir", other], "/")
    config_file = machine.home / ".gitconfig"
    config = config_file.read_bytes()
    code, result = gateseal("setup")
    assert (code, result["code"], result["status"]) == (
        2,
        "template_conflict",
        "failed",
    )
    assert message(result) == (
        f"Git's init.templateDir in {config_file} already names {other}, "
        "so gateseal setup changed nothing."
    )
    assert result["next_steps"] == [
        f"Keep what you need from {other}, run git config --file "
        f"{shlex.quote(str(config_file))} --unset init.templateDir, then run "
        "gateseal setup again."
    ]
    assert not machine.root.exists()
    assert machine.calls() == []
    assert (machine.home / ".gitconfig").read_bytes() == config


@pytest.mark.parametrize(
    "folder",
    [
        "{home}/my templates",
        ".local/share/gateseal/git-template",
        "~/.local/share/gateseal/git-template",
        "",
    ],
)
@pytest.mark.parametrize("existing_config", [False, True])
def test_setup_refuses_another_environment_template_and_changes_nothing(
    machine, monkeypatch, folder, existing_config
):
    folder = folder.format(home=machine.home)
    monkeypatch.chdir(machine.home)
    monkeypatch.setenv("GIT_TEMPLATE_DIR", folder)
    if existing_config:
        success(
            ["git", "config", "--global", "init.templateDir", "other templates"], "/"
        )
    config = machine.home / ".gitconfig"
    before = config.read_bytes() if config.exists() else None
    code, result = gateseal("setup")
    assert (code, result["code"], result["status"]) == (
        2,
        "template_conflict",
        "failed",
    )
    assert message(result) == (
        f"GIT_TEMPLATE_DIR is set to {shlex.quote(folder)}, so Git ignores "
        "init.templateDir and gateseal setup changed nothing."
    )
    assert result["next_steps"] == [
        "Unset GIT_TEMPLATE_DIR where your shell sets it, then run gateseal "
        "setup again."
    ]
    assert result["changed"] == []
    assert not machine.root.exists()
    assert machine.calls() == []
    assert (config.read_bytes() if config.exists() else None) == before


@pytest.mark.parametrize("folder", ["template", "symlink"])
def test_setup_accepts_its_own_environment_template(machine, monkeypatch, folder):
    template = machine.root / "git-template"
    named = template
    if folder == "symlink":
        named = machine.home / "templates"
        named.symlink_to(template, target_is_directory=True)
    monkeypatch.setenv("GIT_TEMPLATE_DIR", str(named))
    code, result = gateseal("setup")
    assert (code, result["code"], result["status"]) == (0, "set_up", "changed")
    assert "init.templateDir" in result["changed"]
    configured = success(["git", "config", "--global", "init.templateDir"], "/")
    assert configured.stdout == f"{template}\n"
    assert machine.launcher.is_file()
    assert len(machine.calls()) == 1


def test_setup_refuses_a_relative_template_folder_and_changes_nothing(machine):
    folder = ".local/share/gateseal/git-template"
    success(["git", "config", "--global", "init.templateDir", folder], "/")
    config = (machine.home / ".gitconfig").read_bytes()
    code, result = gateseal("setup")
    assert (code, result["code"], result["status"]) == (
        2,
        "template_conflict",
        "failed",
    )
    assert result["changed"] == []
    assert not machine.root.exists()
    assert machine.calls() == []
    assert (machine.home / ".gitconfig").read_bytes() == config


@pytest.mark.parametrize("scope", ["system", "environment"])
def test_setup_refuses_an_effective_template_folder_and_changes_nothing(
    machine, tmp_path, monkeypatch, scope
):
    other = machine.home / "my templates"
    system = tmp_path / "system config"
    if scope == "system":
        monkeypatch.setenv("GIT_CONFIG_SYSTEM", str(system))
        monkeypatch.delenv("GIT_CONFIG_NOSYSTEM", raising=False)
        success(["git", "config", "--system", "init.templateDir", other], "/")
    else:
        monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
        monkeypatch.setenv("GIT_CONFIG_KEY_0", "init.templateDir")
        monkeypatch.setenv("GIT_CONFIG_VALUE_0", str(other))
    config = machine.home / ".gitconfig"
    before = config.read_bytes() if config.exists() else None
    system_before = system.read_bytes() if system.exists() else None
    code, result = gateseal("setup")
    assert (code, result["code"], result["status"]) == (
        2,
        "template_conflict",
        "failed",
    )
    assert result["changed"] == []
    source = f" in {system}" if scope == "system" else ""
    assert message(result) == (
        f"Git's init.templateDir{source} already names {other}, so gateseal setup "
        "changed nothing."
    )
    if scope == "system":
        assert result["next_steps"] == [
            f"Keep what you need from {other}, run git config --file "
            f"{shlex.quote(str(system))} --unset init.templateDir, then run "
            "gateseal setup again."
        ]
    else:
        assert result["next_steps"] == [
            "Remove the init.templateDir setting where it is set, then run "
            "gateseal setup again."
        ]
    assert not machine.root.exists()
    assert machine.calls() == []
    assert (config.read_bytes() if config.exists() else None) == before
    assert (system.read_bytes() if system.exists() else None) == system_before


def test_setup_accepts_its_own_template_folder_from_system_config(
    machine, tmp_path, monkeypatch
):
    system = tmp_path / "system config"
    monkeypatch.setenv("GIT_CONFIG_SYSTEM", str(system))
    monkeypatch.delenv("GIT_CONFIG_NOSYSTEM", raising=False)
    template = machine.root / "git-template"
    success(["git", "config", "--system", "init.templateDir", template], "/")
    before = system.read_bytes()
    code, result = gateseal("setup")
    assert (code, result["code"]) == (0, "set_up")
    assert "init.templateDir" not in result["changed"]
    configured = process(
        ["git", "config", "--global", "--get", "init.templateDir"], "/"
    )
    assert (configured.returncode, configured.stdout) == (1, "")
    assert system.read_bytes() == before


def test_setup_recovers_from_an_included_template_folder(machine):
    other = machine.home / "my templates"
    included = machine.home / "included config"
    success(["git", "config", "--file", included, "init.templateDir", other], "/")
    success(["git", "config", "--global", "include.path", included], "/")
    config = (machine.home / ".gitconfig").read_bytes()
    included_config = included.read_bytes()
    code, result = gateseal("setup")
    assert (code, result["code"], result["status"]) == (
        2,
        "template_conflict",
        "failed",
    )
    assert message(result) == (
        f"Git's init.templateDir in {included} already names {other}, "
        "so gateseal setup changed nothing."
    )
    assert result["next_steps"] == [
        f"Keep what you need from {other}, run git config --file "
        f"{shlex.quote(str(included))} --unset init.templateDir, then run "
        "gateseal setup again."
    ]
    assert not machine.root.exists()
    assert machine.calls() == []
    assert (machine.home / ".gitconfig").read_bytes() == config
    assert included.read_bytes() == included_config
    command = result["next_steps"][0].split(", run ", 1)[1].split(", then run ", 1)[0]
    success(shlex.split(command), "/")
    code, result = gateseal("setup")
    assert (code, result["code"]) == (0, "set_up")


@pytest.mark.parametrize(
    ("scope", "folder"),
    [
        ("global", "my hooks"),
        ("system", "my hooks"),
        ("environment", "my hooks"),
        ("global", ""),
    ],
)
def test_setup_refuses_a_custom_hooks_path_and_changes_nothing(
    machine, monkeypatch, scope, folder
):
    other = machine.home / folder if folder else ""
    system = machine.home / "system config"
    if scope == "environment":
        count = int(os.environ.get("GIT_CONFIG_COUNT", "0"))
        monkeypatch.setenv("GIT_CONFIG_COUNT", str(count + 1))
        monkeypatch.setenv(f"GIT_CONFIG_KEY_{count}", "core.hooksPath")
        monkeypatch.setenv(f"GIT_CONFIG_VALUE_{count}", str(other))
    else:
        if scope == "system":
            monkeypatch.setenv("GIT_CONFIG_SYSTEM", str(system))
            monkeypatch.delenv("GIT_CONFIG_NOSYSTEM", raising=False)
        success(["git", "config", f"--{scope}", "core.hooksPath", other], "/")
    config = machine.home / ".gitconfig"
    before = config.read_bytes() if config.exists() else None
    system_before = system.read_bytes() if system.exists() else None
    code, result = gateseal("setup")
    assert (code, result["code"], result["status"]) == (
        2,
        "custom_hooks_path",
        "failed",
    )
    assert result["changed"] == []
    assert message(result) == (
        f"Git's core.hooksPath names {other}, so Git would skip the commit launcher."
    )
    assert result["next_steps"] == [
        "Remove the core.hooksPath setting, then run gateseal setup again."
    ]
    assert not machine.root.exists()
    assert machine.calls() == []
    assert (config.read_bytes() if config.exists() else None) == before
    assert (system.read_bytes() if system.exists() else None) == system_before


def test_setup_ignores_a_local_hooks_path_in_the_home_directory(machine, monkeypatch):
    repository(machine.home, "--template=")
    success(["git", "config", "core.hooksPath", "elsewhere"], machine.home)
    monkeypatch.chdir(machine.home)
    code, result = gateseal("setup")
    assert (code, result["code"]) == (0, "set_up")


@pytest.mark.parametrize("status", [2, 3, 128])
def test_setup_stops_when_git_cannot_read_core_hooks_path(machine, status):
    machine.shim(
        "git",
        'joined = " ".join(args)\n'
        'if joined.startswith("config --includes ") and '
        'joined.endswith("core.hooksPath"):\n'
        '    say("cannot read")\n'
        f"    sys.exit({status})\n" + RUN_GIT,
    )
    code, result = gateseal("setup")
    assert (code, result["code"]) == (4, "tool_failed")
    assert message(result) == "cannot read\n"
    assert not machine.root.exists()
    assert machine.calls() == []


def test_setup_accepts_its_own_template_folder_written_with_a_tilde(machine):
    folder = "~/.local/share/gateseal/git-template"
    success(["git", "config", "--global", "init.templateDir", folder], "/")
    code, result = gateseal("setup")
    assert (code, result["code"]) == (0, "set_up")
    assert "init.templateDir" not in result["changed"]
    configured = success(["git", "config", "--global", "init.templateDir"], "/")
    assert configured.stdout == folder + "\n"


@pytest.mark.parametrize("status", [2, 3, 128])
def test_setup_stops_when_git_cannot_read_init_template_dir(machine, status):
    machine.shim(
        "git",
        'joined = " ".join(args)\n'
        'if joined.startswith("config --includes ") and '
        'joined.endswith("init.templateDir"):\n'
        '    say("cannot read")\n'
        f"    sys.exit({status})\n" + RUN_GIT,
    )
    code, result = gateseal("setup")
    assert (code, result["code"]) == (4, "tool_failed")
    assert message(result) == "cannot read\n"
    assert result["next_steps"] == [
        "Fix what Git reports, then run gateseal setup again."
    ]
    assert not machine.root.exists()
    assert machine.calls() == []


def test_setup_reports_a_failed_install(machine):
    machine.shim(
        "uv",
        'if args[:2] == ["tool", "install"]:\n'
        '    say("No network")\n'
        "    sys.exit(2)\n" + RUN_UV,
    )
    code, result = gateseal("setup")
    assert (code, result["code"]) == (4, "tool_failed")
    assert message(result) == "No network\n"
    assert result["next_steps"] == ["Fix what uv reports, then run the command again."]
    assert not (machine.root / "git-template").exists()


@pytest.mark.parametrize(
    ("missing", "name", "minimum"),
    [("git", "Git", "2.54.0"), ("uv", "uv", "0.13.6")],
)
def test_setup_names_the_minimum_version_of_a_missing_tool(
    machine, monkeypatch, missing, name, minimum
):
    machine.remove(missing)
    # The system folders can hold another git, such as macOS's older one.
    # Windows links no Git into the shims, but Git's own folder holds no uv.
    path = [str(machine.shims)]
    if ON_WINDOWS and missing != "git":
        path.append(SYSTEM_PATH[0])
    monkeypatch.setenv("PATH", os.pathsep.join(path))
    code, result = gateseal("setup")
    assert (code, result["code"]) == (4, "missing_prerequisite")
    assert message(result) == (
        f"gateseal setup needs {name} {minimum} or later, and none is on PATH."
    )
    assert result["next_steps"] == [
        f"Install {name} {minimum} or later, then run gateseal setup again."
    ]
    assert not machine.root.exists()


def test_setup_refuses_an_old_git_or_uv(machine):
    machine.shim(
        "git",
        'if args[:1] == ["--version"]:\n'
        '    say("git version 2.53.9")\n'
        "    sys.exit(0)\n" + RUN_GIT,
    )
    code, result = gateseal("setup")
    assert (code, result["code"]) == (4, "git_version_mismatch")
    assert "gateseal requires Git 2.54.0 or later." in message(result)
    machine.remove("git")
    machine.link_git()
    machine.shim("uv", 'say("uv 0.13.5")\n')
    code, result = gateseal("setup")
    assert (code, result["code"]) == (4, "uv_version_mismatch")
    assert message(result).endswith("requires uv 0.13.6 or later.")
    assert not machine.root.exists()


def test_setup_accepts_the_oldest_uv_it_supports(machine):
    machine.shim(
        "uv",
        'if args[:1] == ["--version"]:\n'
        '    say("uv 0.13.6")\n'
        "    sys.exit(0)\n"
        + UV_INSTALL.format(installs=str(machine.installs))
        + RUN_UV,
    )
    code, result = gateseal("setup")
    assert (code, result["code"]) == (0, "set_up")


NEED = (
    "A Policy with a release binary or an npm tool, such as Betterleaks or "
    "Prettier, needs mise 2026.10.19 or later, and"
)


@pytest.mark.parametrize(
    ("mise", "category", "message"),
    [
        (None, "missing_prerequisite", f"{NEED} none is on PATH."),
        (
            'say("2026.10.18 linux-x64 (2026-10-18)")\n',
            "mise_version_mismatch",
            f"{NEED} an older one is on PATH.",
        ),
        (
            'warn("broken")\nsys.exit(1)\n',
            "tool_failed",
            "The mise on PATH did not report its version: broken",
        ),
    ],
)
def test_setup_warns_about_a_missing_old_or_broken_mise(
    machine, mise, category, message
):
    machine.remove("mise")
    if mise:
        machine.shim("mise", mise)
    code, result = gateseal("setup")
    assert (code, result["code"]) == (0, "set_up")
    assert notes(result) == [
        {"severity": "warning", "category": category, "message": message}
    ]


def test_refresh_installs_the_launcher_in_an_existing_clone(machine, tmp_path):
    clone = repository(tmp_path / "old clone", "--template=")
    hook = clone / ".git" / "hooks" / "pre-commit"
    code, result = gateseal("--repo", clone, "setup", "--refresh")
    assert (code, result["code"]) == (0, "set_up")
    assert result["changed"][-1] == str(hook)
    assert message(result).endswith(f" So does the clone at {clone}.")
    assert result["next_steps"] == []
    assert hook.read_bytes() == machine.launcher.read_bytes()
    assert sorted(p.name for p in hook.parent.iterdir()) == ["pre-commit"]
    assert notes(result) == []
    code, result = gateseal("--repo", clone, "setup", "--refresh")
    assert (code, result["code"], result["changed"]) == (0, "already_set_up", [])
    assert message(result).endswith(f"So does the clone at {clone}. Nothing changed.")


@MODE_BITS
def test_refresh_restores_a_hook_without_execute_permission(machine, tmp_path):
    gateseal("setup")
    clone = repository(tmp_path / "clone")
    hook = clone / ".git" / "hooks" / "pre-commit"
    launcher = hook.read_bytes()
    hook.chmod(0o644)
    code, result = gateseal("--repo", clone, "setup", "--refresh")
    assert (code, result["code"], result["status"]) == (0, "set_up", "changed")
    assert result["changed"] == [str(hook)]
    assert hook.read_bytes() == launcher
    assert hook.stat().st_mode & 0o777 == 0o755
    assert sorted(p.name for p in hook.parent.iterdir()) == ["pre-commit"]
    assert len(machine.calls()) == 1


def test_refresh_makes_a_kept_hook_one_that_pre_commit_can_start(machine, tmp_path):
    """pre-commit starts no hook whose first line names a path that is no file,
    as /bin/sh is on Windows, where Git LFS writes its hook with that line."""
    clone = repository(tmp_path / "clone", "--template=")
    hook = clone / ".git" / "hooks" / "pre-commit"
    hook.parent.mkdir()
    ran = (tmp_path / "kept hook ran").as_posix()
    hook.write_text(f'#!/nowhere/bin/sh -e\necho ran > "{ran}"\n')
    hook.chmod(0o700)
    mode = hook.stat().st_mode
    legacy = hook.with_name("pre-commit.legacy")
    code, result = gateseal("--repo", clone, "setup", "--refresh")
    assert (code, result["changed"][-2:]) == (0, [str(hook), str(legacy)])
    assert legacy.read_text() == f'#!/usr/bin/env sh -e\necho ran > "{ran}"\n'
    assert legacy.stat().st_mode == mode
    committed = commit(clone)
    assert committed.returncode == 0, committed.stdout + committed.stderr
    assert (tmp_path / "kept hook ran").read_text() == "ran\n"
    code, result = gateseal("--repo", clone, "setup", "--refresh")
    assert (code, result["changed"]) == (0, [])


def test_refresh_leaves_a_kept_hook_that_no_launcher_runs(machine, tmp_path):
    clone = repository(tmp_path / "clone", "--template=")
    left = clone / ".git" / "hooks" / "pre-push.legacy"
    left.parent.mkdir()
    left.write_text("#!/nowhere/bin/sh\n")
    code, result = gateseal("--repo", clone, "setup", "--refresh")
    assert (code, result["changed"][-1]) == (0, str(left.with_name("pre-commit")))
    assert left.read_text() == "#!/nowhere/bin/sh\n"


def test_refresh_leaves_a_kept_hook_that_is_a_link(machine, tmp_path):
    clone = repository(tmp_path / "clone", "--template=")
    hook = clone / ".git" / "hooks" / "pre-commit"
    hook.parent.mkdir()
    shared = tmp_path / "shared hook"
    shared.write_text("#!/nowhere/bin/sh\n")
    hook.symlink_to(shared)
    code, result = gateseal("--repo", clone, "setup", "--refresh")
    assert (code, result["changed"][-1]) == (0, str(hook))
    assert hook.with_name("pre-commit.legacy").is_symlink()
    assert shared.read_text() == "#!/nowhere/bin/sh\n"


@pytest.mark.parametrize("folder", ["my\\ tools", '"my tools"', "'my tools'"])
def test_refresh_leaves_a_kept_hook_that_escapes_a_space_in_its_path(
    machine, tmp_path, folder
):
    """pre-commit reads such a path as one word, so the hook may work as it is."""
    clone = repository(tmp_path / "clone", "--template=")
    hook = clone / ".git" / "hooks" / "pre-commit"
    hook.parent.mkdir()
    kept = f"#!/nowhere/{folder}/sh\n"
    hook.write_text(kept)
    code, result = gateseal("--repo", clone, "setup", "--refresh")
    assert (code, result["changed"][-1]) == (0, str(hook))
    assert hook.with_name("pre-commit.legacy").read_text() == kept


def test_refresh_sets_up_a_clone_whose_hooks_folder_is_a_link(machine, tmp_path):
    clone = repository(tmp_path / "clone", "--template=")
    shared = tmp_path / "shared hooks"
    shared.mkdir()
    (clone / ".git" / "hooks").symlink_to(shared, target_is_directory=True)
    (shared / "pre-push").write_text("#!/nowhere/bin/sh\n")
    code, result = gateseal("--repo", clone, "setup", "--refresh")
    assert (code, result["code"]) == (0, "set_up")
    assert sorted(p.name for p in shared.iterdir()) == ["pre-commit", "pre-push"]


def test_refresh_leaves_a_kept_hook_whose_interpreter_is_a_file(machine, tmp_path):
    clone = repository(tmp_path / "clone", "--template=")
    hook = clone / ".git" / "hooks" / "pre-commit"
    hook.parent.mkdir()
    kept = f"#!{Path(sys.executable).as_posix()}\n"
    hook.write_text(kept)
    hook.chmod(0o755)
    code, result = gateseal("--repo", clone, "setup", "--refresh")
    assert (code, result["changed"][-1]) == (0, str(hook))
    assert hook.with_name("pre-commit.legacy").read_text() == kept


def test_refresh_keeps_another_tools_hook_and_runs_both(machine, tmp_path):
    clone = repository(tmp_path / "clone with a hook", "--template=")
    hook = clone / ".git" / "hooks" / "pre-commit"
    hook.parent.mkdir()
    # pre-commit on Windows finds only an interpreter that env names.
    ran = (tmp_path / "other tool ran").as_posix()
    hook.write_text(f'#!/usr/bin/env sh\necho ran > "{ran}"\n')
    hook.chmod(0o755)
    gateseal("setup")
    code, result = gateseal("--repo", clone, "setup", "--refresh")
    assert (code, result["changed"]) == (0, [str(hook)])
    legacy = hook.with_name("pre-commit.legacy")
    assert result["diagnostics"][1] == {
        "severity": "info",
        "category": "legacy_hook",
        "message": f"The launcher {hook} runs the earlier hook, which pre-commit "
        f"keeps as {legacy}.",
    }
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


def test_refresh_installs_the_push_launcher_only_where_the_configuration_asks(
    machine, tmp_path
):
    """Setup's template holds no push launcher, so Git LFS can write its hook."""
    gateseal("setup")
    assert [p.name for p in machine.launcher.parent.iterdir()] == ["pre-commit"]
    clone = repository(tmp_path / "clone")
    hooks = clone / ".git" / "hooks"
    config = clone / ".pre-commit-config.yaml"
    config.write_text(configuration(tmp_path / "log"))
    code, result = gateseal("--repo", clone, "setup", "--refresh")
    assert (code, result["code"], result["changed"]) == (0, "already_set_up", [])
    assert [p.name for p in hooks.iterdir()] == ["pre-commit"]
    config.write_text(configuration(tmp_path / "log", "pre-commit", "pre-push"))
    code, result = gateseal("--repo", clone, "setup", "--refresh")
    assert (code, result["code"]) == (0, "set_up")
    assert result["changed"] == [str(hooks / "pre-push"), setup.UPLOAD_HOOK]
    assert notes(result) == []
    assert sorted(p.name for p in hooks.iterdir()) == ["pre-commit", "pre-push"]
    launcher = machine.launcher.read_bytes()
    assert (hooks / "pre-commit").read_bytes() == launcher
    pushed = (hooks / "pre-push").read_bytes()
    assert pushed == setup.push_launcher(launcher) != launcher
    if not ON_WINDOWS:  # Windows keeps no mode bits.
        assert (hooks / "pre-push").stat().st_mode & 0o777 == 0o755
    code, result = gateseal("--repo", clone, "setup", "--refresh")
    assert (code, result["code"], result["changed"]) == (0, "already_set_up", [])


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
def test_refresh_writes_the_commit_launcher_and_no_launcher_of_another_type(
    machine, tmp_path, config, written
):
    """Only the configuration that gateseal generates, as JSON, gets a push launcher."""
    clone = repository(tmp_path / "clone", "--template=")
    if config is not None:
        (clone / ".pre-commit-config.yaml").write_text(config)
    code, result = gateseal("--repo", clone, "setup", "--refresh")
    hooks = clone / ".git" / "hooks"
    changed = [str(hooks / name) for name in written]
    changed += [setup.UPLOAD_HOOK] if "pre-push" in written else []
    assert code == 0
    assert result["changed"][-len(changed) :] == changed
    assert sorted(p.name for p in hooks.iterdir()) == written


def test_refresh_removes_a_push_launcher_that_the_configuration_no_longer_asks_for(
    machine, tmp_path
):
    """That launcher runs no check and keeps Git LFS from writing its push hook.

    The hook that pre-commit kept comes back and keeps Git LFS out too, so the
    upload hook stays.
    """
    gateseal("setup")
    clone = repository(tmp_path / "clone")
    hooks = clone / ".git" / "hooks"
    kept = "#!/usr/bin/env sh\necho other tool\n"
    (hooks / "pre-push").write_text(kept)
    (hooks / "pre-push").chmod(0o755)
    config = clone / ".pre-commit-config.yaml"
    config.write_text(configuration(tmp_path / "log", "pre-commit", "pre-push"))
    gateseal("--repo", clone, "setup", "--refresh")
    assert (hooks / "pre-push.legacy").read_text() == kept
    config.write_text(configuration(tmp_path / "log"))
    code, result = gateseal("--repo", clone, "setup", "--refresh")
    assert (code, result["code"]) == (0, "set_up")
    assert result["changed"] == [str(hooks / "pre-push")]
    assert notes(result) == []
    assert sorted(p.name for p in hooks.iterdir()) == ["pre-commit", "pre-push"]
    assert (hooks / "pre-push").read_text() == kept
    hook = f"{setup.UPLOAD_HOOK}.event"
    assert success(["git", "config", "--get", hook], clone).stdout == "pre-push\n"
    code, result = gateseal("--repo", clone, "setup", "--refresh")
    assert (code, result["code"], result["changed"]) == (0, "already_set_up", [])
    assert (hooks / "pre-push").read_text() == kept


def test_refresh_removes_a_push_launcher_without_a_kept_hook(machine, tmp_path):
    gateseal("setup")
    clone = repository(tmp_path / "clone")
    hooks = clone / ".git" / "hooks"
    config = clone / ".pre-commit-config.yaml"
    config.write_text(configuration(tmp_path / "log", "pre-commit", "pre-push"))
    gateseal("--repo", clone, "setup", "--refresh")
    config.unlink()
    code, result = gateseal("--repo", clone, "setup", "--refresh")
    assert (code, result["changed"]) == (
        0,
        [str(hooks / "pre-push"), setup.UPLOAD_HOOK],
    )
    assert [p.name for p in hooks.iterdir()] == ["pre-commit"]


def test_refresh_keeps_a_push_launcher_that_it_did_not_write(machine, tmp_path):
    """Another pre-commit's launcher names another Python, and may run its hooks."""
    gateseal("setup")
    clone = repository(tmp_path / "clone")
    hook = clone / ".git" / "hooks" / "pre-push"
    other = setup.push_launcher(machine.launcher.read_bytes()) + b"# another\n"
    hook.write_bytes(other)
    hook.chmod(0o755)
    code, result = gateseal("--repo", clone, "setup", "--refresh")
    assert (code, result["code"], result["changed"]) == (0, "already_set_up", [])
    assert hook.read_bytes() == other


SECOND = 10**9
"""A time that each file system keeps exactly, in nanoseconds."""


def test_refresh_leaves_current_launchers_as_they_are(machine, tmp_path):
    """pre-commit install would write each again, and cannot write a read-only one."""
    gateseal("setup")
    clone = repository(tmp_path / "clone")
    (clone / ".pre-commit-config.yaml").write_text(
        configuration(tmp_path / "log", "pre-commit", "pre-push")
    )
    gateseal("--repo", clone, "setup", "--refresh")
    hooks = [clone / ".git" / "hooks" / name for name in ("pre-commit", "pre-push")]
    for hook in hooks:
        hook.chmod(0o555)
        os.utime(hook, ns=(SECOND, SECOND))
    code, result = gateseal("--repo", clone, "setup", "--refresh")
    assert (code, result["code"], result["changed"]) == (0, "already_set_up", [])
    assert [hook.stat().st_mtime_ns for hook in hooks] == [SECOND, SECOND]


def linked_worktree(clone, path):
    success(["git", "commit", "--quiet", "--allow-empty", "-m", "Start"], clone)
    success(["git", "worktree", "add", "--quiet", "--detach", path], clone)
    return path


def test_refresh_writes_the_push_launcher_that_another_worktree_asks_for(
    machine, tmp_path
):
    """The worktrees of a clone share its launchers."""
    gateseal("setup")
    clone = repository(tmp_path / "clone")
    linked = linked_worktree(clone, tmp_path / "linked ü")
    hook = clone / ".git" / "hooks" / "pre-push"
    config = linked / ".pre-commit-config.yaml"
    config.write_text(configuration(tmp_path / "log", "pre-commit", "pre-push"))
    code, result = gateseal("--repo", clone, "setup", "--refresh")
    assert (code, result["changed"]) == (0, [str(hook), setup.UPLOAD_HOOK])
    code, result = gateseal("--repo", clone, "setup", "--refresh")
    assert (code, result["code"], result["changed"]) == (0, "already_set_up", [])
    config.unlink()
    code, result = gateseal("--repo", clone, "setup", "--refresh")
    assert (code, result["changed"]) == (0, [str(hook), setup.UPLOAD_HOOK])
    assert not hook.exists()


@MODE_BITS
def test_refresh_restores_a_push_launcher_without_execute_permission(machine, tmp_path):
    gateseal("setup")
    clone = repository(tmp_path / "clone")
    (clone / ".pre-commit-config.yaml").write_text(
        configuration(tmp_path / "log", "pre-commit", "pre-push")
    )
    gateseal("--repo", clone, "setup", "--refresh")
    hook = clone / ".git" / "hooks" / "pre-push"
    hook.chmod(0o644)
    code, result = gateseal("--repo", clone, "setup", "--refresh")
    assert (code, result["changed"]) == (0, [str(hook)])
    assert hook.stat().st_mode & 0o777 == 0o755


def test_refresh_keeps_another_tools_push_hook_and_a_push_runs_both(machine, tmp_path):
    """pre-commit runs the kept hook first, as Git LFS needs for its upload."""
    gateseal("setup")
    remote = tmp_path / "remote.git"
    success(["git", "init", "--quiet", "--bare", "--template=", remote], tmp_path)
    clone = repository(tmp_path / "clone")
    log = tmp_path / "log"
    hook = clone / ".git" / "hooks" / "pre-push"
    # pre-commit on Windows finds only an interpreter that env names.
    hook.write_text(f'#!/usr/bin/env sh\necho "other tool $1" >> "{log.as_posix()}"\n')
    hook.chmod(0o755)
    (clone / ".pre-commit-config.yaml").write_text(
        configuration(log, "pre-commit", "pre-push")
    )
    code, result = gateseal("--repo", clone, "setup", "--refresh")
    assert (code, result["changed"]) == (0, [str(hook), setup.UPLOAD_HOOK])
    legacy = hook.with_name("pre-push.legacy")
    assert result["diagnostics"][1:] == [
        {
            "severity": "info",
            "category": "legacy_hook",
            "message": f"The launcher {hook} runs the earlier hook, which "
            f"pre-commit keeps as {legacy}.",
        }
    ]
    success(["git", "add", ".pre-commit-config.yaml"], clone)
    committed = commit(clone)
    assert committed.returncode == 0, committed.stdout + committed.stderr
    assert not log.exists()
    success(["git", "push", "--quiet", remote, "main"], clone)
    assert log.read_text() == f"other tool {remote}\npre-commit\n"


def test_refresh_outside_a_repository_changes_nothing(machine, tmp_path):
    folder = tmp_path / "not a clone"
    folder.mkdir()
    code, result = gateseal("--repo", folder, "setup", "--refresh")
    assert (code, result["code"]) == (2, "not_a_repository")
    assert not machine.root.exists()


def test_refresh_refuses_a_custom_hooks_path_and_keeps_the_hook(machine, tmp_path):
    clone = repository(tmp_path / "clone", "--template=")
    hook = clone / ".git" / "hooks" / "pre-commit"
    hook.parent.mkdir()
    hook.write_bytes(b"#!/bin/sh\n")
    success(["git", "config", "core.hooksPath", "elsewhere"], clone)
    code, result = gateseal("--repo", clone, "setup", "--refresh")
    assert (code, result["code"]) == (2, "custom_hooks_path")
    assert sorted(p.name for p in hook.parent.iterdir()) == ["pre-commit"]
    assert hook.read_bytes() == b"#!/bin/sh\n"
    assert "core.hooksPath" in message(result)
    assert result["next_steps"] == [
        "Remove the core.hooksPath setting, then run gateseal setup again."
    ]


def test_refresh_refuses_a_custom_hooks_path_even_with_the_launcher(machine, tmp_path):
    gateseal("setup")
    clone = repository(tmp_path / "clone")
    hook = clone / ".git" / "hooks" / "pre-commit"
    launcher = hook.read_bytes()
    written = hook.stat().st_mtime_ns
    success(["git", "config", "core.hooksPath", "elsewhere"], clone)
    config = (clone / ".git" / "config").read_bytes()
    global_config = (machine.home / ".gitconfig").read_bytes()
    code, result = gateseal("--repo", clone, "setup", "--refresh")
    assert (code, result["code"], result["status"]) == (
        2,
        "custom_hooks_path",
        "failed",
    )
    assert hook.read_bytes() == launcher
    assert hook.stat().st_mtime_ns == written
    assert sorted(p.name for p in hook.parent.iterdir()) == ["pre-commit"]
    assert (clone / ".git" / "config").read_bytes() == config
    assert (machine.home / ".gitconfig").read_bytes() == global_config
    assert len(machine.calls()) == 1


def test_an_invalid_setup_invocation_names_setup():
    code, result = gateseal("setup", "--unknown")
    assert (code, result["command"], result["code"]) == (
        2,
        "setup",
        "invalid_invocation",
    )
