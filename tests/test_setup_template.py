"""Retire an earlier gateseal's template, and change nothing where a command stops.

An earlier gateseal setup named its template folder in the global
init.templateDir, which a user's global file may include from another file.
"""

from pathlib import Path

import pytest
from gateseal import checks, setup
from gateseal.diagnostics import Note, Result
from installation import process, success
from test_setup import gateseal, machine, repository, set_up, template_setting

__all__ = ["machine"]


def template_in_included_file(machine):
    """Name the template in a file that the global file includes, and return it."""
    (machine.template / "hooks").mkdir(parents=True)
    included = machine.home / "included config"
    success(
        ["git", "config", "--file", included, "init.templateDir", machine.template], "/"
    )
    success(["git", "config", "--global", "include.path", included], "/")
    return included


def test_set_up_unsets_the_template_in_the_file_that_defines_it(machine, tmp_path):
    included = template_in_included_file(machine)
    changed, found = set_up(repository(tmp_path / "clone"))
    assert changed[-1] == "init.templateDir"
    assert [note.category for note in found] == ["template_removed"]
    unset = process(["git", "config", "--file", included, "init.templateDir"], "/")
    assert unset.returncode == 1
    assert template_setting() is None
    assert not machine.template.exists()


def test_set_up_warns_where_git_cannot_unset_the_template(machine, tmp_path):
    included = template_in_included_file(machine)
    # Git refuses to change a configuration file whose lock file exists.
    included.with_name(included.name + ".lock").touch()
    clone = repository(tmp_path / "clone")
    changed, found = set_up(clone)
    assert "init.templateDir" not in changed
    assert found == [
        Note(
            "warning",
            "template_setting_kept",
            f"Git could not unset init.templateDir in {included}, which names "
            f"{machine.template}, the template of an earlier gateseal. Remove the "
            "setting from that file.",
        )
    ]
    assert not machine.template.exists()
    assert set_up(clone) == ([], found)


@pytest.mark.parametrize(
    "code,exit_code", [("checks_failed", 1), ("missing_report", 2), ("tool_failed", 4)]
)
def test_only_a_run_whose_checks_ran_sets_up_the_clone(
    machine, tmp_path, monkeypatch, code, exit_code
):
    """A failed check is a result of the checks; a worse result stops set-up."""
    clone = repository(tmp_path / "clone")
    gateseal("--repo", clone, "configure", "--capability", "hygiene")
    hook = clone / ".git" / "hooks" / "pre-commit"
    hook.unlink()
    (machine.template / "hooks").mkdir(parents=True)
    success(["git", "config", "--global", "init.templateDir", machine.template], "/")
    ended = Result("run", code, "pre-commit ended.", exit_code)
    monkeypatch.setattr(checks, "run", lambda locked: ended)
    found, result = gateseal("--repo", clone, "run")
    assert (found, result["code"]) == (exit_code, code)
    set_up = exit_code == 1
    assert result["changed"] == ([str(hook), "init.templateDir"] if set_up else [])
    assert hook.exists() == set_up
    assert template_setting() == (None if set_up else str(machine.template))
    assert machine.template.is_dir() != set_up


@pytest.mark.parametrize(
    "mine",
    [Path("hooks", "pre-commit"), Path("description")],
    ids=["hook without the launcher's ID", "file beside the launcher"],
)
def test_set_up_keeps_the_setting_of_a_template_with_files_it_did_not_write(
    machine, tmp_path, mine
):
    """Only the launcher goes, the next command tries again, and the note names
    the folder."""
    launcher = machine.template / "hooks" / "pre-commit"
    launcher.parent.mkdir(parents=True)
    launcher.write_bytes(b"#!/bin/sh\n" + setup.PRE_COMMIT_ID + b"\n")
    (machine.template / mine).write_text("mine\n")
    success(["git", "config", "--global", "init.templateDir", machine.template], "/")
    clone = repository(tmp_path / "clone")
    changed, found = set_up(clone)
    assert "init.templateDir" not in changed
    assert found == [
        Note(
            "warning",
            "template_kept",
            f"{machine.template}, the template of an earlier gateseal that the "
            "global init.templateDir names, holds files that gateseal did not "
            "write, so the setting stays. Move or delete them, then run the "
            "command again.",
        )
    ]
    assert (machine.template / mine).read_text() == "mine\n"
    assert launcher == machine.template / mine or not launcher.exists()
    assert template_setting() == str(machine.template)
    assert set_up(clone) == ([], found)


def test_a_gate_of_another_checkout_installs_nothing(machine, tmp_path, monkeypatch):
    """A wrong checkout fails before the gate changes the machine."""
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    clone = repository(tmp_path / "clone")
    gateseal("--repo", clone, "configure", "--capability", "hygiene")
    success(["git", "add", "-A"], clone)
    success(["git", "commit", "--quiet", "-m", "Adopt gateseal"], clone)
    base = success(["git", "rev-parse", "HEAD"], clone).stdout.strip()
    success(["git", "commit", "--quiet", "--allow-empty", "-m", "Head"], clone)
    head = success(["git", "rev-parse", "HEAD"], clone).stdout.strip()
    success(["git", "checkout", "--quiet", base], clone)
    _, result = gateseal("--repo", clone, "gate", "--base", base, "--head", head)
    assert result["code"] == "head_not_checked_out"
    assert machine.calls() == []


def test_status_leaves_the_pre_commit_cache_alone(machine, tmp_path, monkeypatch):
    clone = repository(tmp_path / "clone")
    gateseal("--repo", clone, "configure", "--capability", "hygiene")
    cache = tmp_path / "status cache"
    monkeypatch.setenv("PRE_COMMIT_HOME", str(cache))
    code, result = gateseal("--repo", clone, "status")
    assert (code, result["code"]) == (0, "healthy")
    assert not cache.exists()
