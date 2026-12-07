"""find_program finds a program in the folders of PATH, and in no other folder."""

import os

import pytest
from conftest import MODE_BITS
from gateseal import npm_tool
from gateseal.processes import resolve_program
from gateseal.programs import find_program
from stand_ins import executable, program


@pytest.fixture
def folders(tmp_path, monkeypatch):
    """Two folders of PATH, and a working folder that PATH does not name."""
    first, second, working = (tmp_path / name for name in ("first", "second", "work"))
    for folder in (first, second, working):
        folder.mkdir()
    monkeypatch.chdir(working)
    monkeypatch.setenv("PATH", os.pathsep.join([str(first), "", str(second)]))
    monkeypatch.delenv("PATHEXT", raising=False)
    return first, second, working


def test_the_first_folder_of_path_that_holds_the_program_wins(folders):
    first, second, _ = folders
    executable(second / "tool")
    assert find_program("tool") == str(second / "tool")
    executable(first / "tool")
    assert find_program("tool") == str(first / "tool")


def test_a_program_of_the_working_folder_is_not_found(folders):
    _, _, working = folders
    executable(working / "tool")
    assert find_program("tool") is None


def test_a_folder_is_no_program(folders):
    first, _, _ = folders
    (first / "tool").mkdir()
    assert find_program("tool") is None


@MODE_BITS
def test_a_file_that_the_user_may_not_execute_is_no_program(folders):
    first, _, _ = folders
    (first / "tool").write_text("")
    (first / "tool").chmod(0o644)
    assert find_program("tool") is None


def test_a_given_path_replaces_path(folders, tmp_path):
    first, _, _ = folders
    executable(first / "tool")
    assert find_program("tool", str(tmp_path)) is None
    assert find_program("tool", str(first)) == str(first / "tool")


def test_without_path_the_system_s_default_folders_are_searched(folders, monkeypatch):
    first, _, _ = folders
    executable(first / "tool")
    monkeypatch.delenv("PATH")
    assert find_program("tool") is None
    monkeypatch.setattr(os, "defpath", str(first))
    assert find_program("tool") == str(first / "tool")


def test_pathext_names_the_endings_of_a_program(folders, monkeypatch):
    first, second, working = folders
    monkeypatch.setenv("PATHEXT", os.pathsep.join([".COM", "", ".EXE", ".CMD"]))
    executable(first / "tool")
    executable(first / "other.exe")
    executable(second / "tool.CMD")
    executable(second / "tool.EXE")
    executable(working / "tool.EXE")
    assert find_program("tool") == str(second / "tool.EXE")
    assert find_program("tool.CMD") == str(second / "tool.CMD")
    assert find_program("other.exe") == str(first / "other.exe")
    assert find_program("tool.EXE.TXT") is None


def test_a_mise_in_the_working_folder_does_not_install_node(tmp_path, monkeypatch):
    """Windows would start mise.EXE from the working folder, the repository."""
    program(tmp_path / "repository" / "mise", "say('planted')\n")
    (tmp_path / "empty").mkdir()
    monkeypatch.chdir(tmp_path / "repository")
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    with pytest.raises(npm_tool.Stopped, match="needs mise, and none is on PATH"):
        npm_tool.pinned_node("24.22.3", {})


def test_a_program_that_is_named_with_a_folder_starts_as_named(tmp_path):
    env = {"PATH": str(tmp_path)}
    command = [os.path.join("tools", "check"), "--all"]
    assert resolve_program(command, tmp_path, env) == command
