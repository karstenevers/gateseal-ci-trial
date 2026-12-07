"""gateseal-uv-tool starts a tool of the uv project in its own environment.

Each hook of such a tool is gateseal's own hook with the tool's name, uv run's
options, the executable and the tool's own arguments.
"""

import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml
from conftest import ON_WINDOWS
from gateseal import authoring, uv_tool
from gateseal.compiler_release import UV_TOOL_HOOK, UV_TOOL_HOOK_NAME
from gateseal.policy import load_policy_tree
from gateseal.tools.model import OWNED
from stand_ins import executable, program
from test_team_tools import upstream  # noqa: F401
from test_uv_project import typed

PROJECT = """\
[project]
name = "demo"
version = "0.1.0"
requires-python = ">=3.11"
dependencies = []

[tool.uv]
package = false
"""


def declared():
    root = Path(__file__).parents[1]
    hooks = yaml.safe_load((root / ".pre-commit-hooks.yaml").read_text())
    return next(hook for hook in hooks if hook["id"] == UV_TOOL_HOOK)


def start(cwd, *arguments, env=None):
    """Start the hook's entry as pre-commit does, with arguments."""
    program, *rest = shlex.split(declared()["entry"])
    # pre-commit looks a program up on PATH, which Windows would not search first.
    command = [shutil.which(program), *rest, *arguments]
    return subprocess.run(
        command, cwd=cwd, env=env or os.environ, capture_output=True, text=True
    )


def test_the_hook_starts_a_program_of_gateseal_one_process_at_a_time():
    assert {k: v for k, v in declared().items() if k != "description"} == {
        "id": UV_TOOL_HOOK,
        "name": UV_TOOL_HOOK_NAME,
        "entry": "python -I -m gateseal.uv_tool",
        "language": "python",
        "require_serial": True,
    }


def test_each_environment_is_in_gateseal_s_own_folder():
    assert uv_tool.ENVIRONMENTS == f"{OWNED}/environments"


def test_a_hook_without_a_tool_s_name_stops_with_127(capsys):
    assert uv_tool.run([]) == 127
    assert capsys.readouterr().err == (
        "gateseal-uv-tool needs a tool's name. Run gateseal configure.\n"
    )


def test_the_hook_imports_no_module_of_the_python_path(tmp_path):
    """pre-commit keeps PYTHONPATH, which can name the repository."""
    (tmp_path / "subprocess.py").write_text("raise SystemExit('planted')\n")
    env = os.environ | {"PYTHONPATH": str(tmp_path)}
    ran = start(tmp_path, env=env)
    assert (ran.returncode, ran.stderr) == (
        127,
        "gateseal-uv-tool needs a tool's name. Run gateseal configure.\n",
    )


def test_a_missing_uv_stops_the_hook_with_127(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("PATH", str(tmp_path))
    assert uv_tool.run(["demo", "--", "demo"]) == 127
    assert capsys.readouterr().err == (
        "The tool demo runs with uv, and no uv is on PATH. "
        "Install uv, or put it on PATH.\n"
    )


@pytest.mark.skipif(ON_WINDOWS, reason="Windows finds no program without an ending.")
def test_a_uv_that_cannot_start_stops_the_hook_with_127(tmp_path, monkeypatch, capsys):
    executable(tmp_path / "uv", "no program")
    monkeypatch.setenv("PATH", str(tmp_path))
    assert uv_tool.run(["demo", "--", "demo"]) == 127
    err = capsys.readouterr().err
    assert err.startswith("The tool demo runs with uv, and uv cannot start: ")
    assert err.endswith(". Install uv, or put it on PATH.\n")


def test_a_uv_in_the_working_folder_does_not_start(tmp_path, monkeypatch, capfd):
    """Windows would start uv.EXE from the working folder, the repository."""
    program(tmp_path / "repository" / "uv", "say('planted')\n")
    (tmp_path / "empty").mkdir()
    monkeypatch.chdir(tmp_path / "repository")
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    assert uv_tool.run(["demo", "--", "demo"]) == 127
    out, err = capfd.readouterr()
    assert (out, "no uv is on PATH" in err) == ("", True)


def test_the_history_scan_starts_the_hook_of_the_gateseal_that_runs(
    tmp_path,
    upstream,  # noqa: F811
):
    """The scan runs in the consumer's repository, where a folder gateseal
    can hold another uv_tool, and so can a folder on PYTHONPATH."""
    root = typed(tmp_path / "policy", upstream)
    authoring.lock(root)
    program = load_policy_tree(root).tools["mypy"].program()
    repository = tmp_path / "repository"
    (repository / "gateseal").mkdir(parents=True)
    (repository / "gateseal/__init__.py").write_text("")
    (repository / "gateseal/uv_tool.py").write_text("print('planted')\n")
    (repository / "empty").mkdir()
    env = os.environ | {
        "PYTHONPATH": str(repository),
        "PATH": str(repository / "empty"),
    }
    ran = subprocess.run(
        program, cwd=repository, env=env, capture_output=True, text=True
    )
    assert (ran.returncode, ran.stdout) == (uv_tool.STOPPED, "")
    assert ran.stderr.startswith("The tool mypy runs with uv, and no uv is on PATH.")


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    (root / "pyproject.toml").write_text(PROJECT)
    locked = subprocess.run(
        ["uv", "lock", "--offline"], cwd=root, capture_output=True, text=True
    )
    assert locked.returncode == 0, locked.stderr
    return root


def test_the_tool_runs_in_its_own_environment_and_keeps_the_caller_s(
    project, monkeypatch, capfd
):
    monkeypatch.chdir(project)
    monkeypatch.setenv("UV_PROJECT_ENVIRONMENT", ".venv")
    monkeypatch.setenv("VIRTUAL_ENV", sys.prefix)
    monkeypatch.setenv("DEMO_SETTING", "kept")
    show = "import os, sys; print(sys.prefix); print(os.environ['DEMO_SETTING'])"
    assert uv_tool.run(["demo", "--offline", "--", "python", "-c", show]) == 0
    out, err = capfd.readouterr()
    prefix, setting = out.splitlines()
    assert "VIRTUAL_ENV" not in err
    assert Path(prefix).resolve() == (project / OWNED / "environments/demo").resolve()
    assert setting == "kept"
    assert not (project / ".venv").exists()
    exits = ["demo", "--offline", "--", "python", "-c", "raise SystemExit(3)"]
    assert uv_tool.run(exits) == 3
