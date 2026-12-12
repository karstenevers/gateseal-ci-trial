"""Retire an earlier gateseal's template, and leave it when a command stops.

An earlier gateseal setup named its template folder in the global
init.templateDir, which a user's global file may include from another file.
"""

import pytest
from gateseal.diagnostics import Note
from installation import process, success
from test_setup import gateseal, machine, repository, set_up, template_setting

__all__ = ["machine"]

pytestmark = pytest.mark.set_up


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


def test_a_gate_that_stops_leaves_the_template_and_the_launcher(machine, tmp_path):
    clone = repository(tmp_path / "clone")
    gateseal("--repo", clone, "configure", "--capability", "hygiene")
    hook = clone / ".git" / "hooks" / "pre-commit"
    hook.unlink()
    (machine.template / "hooks").mkdir(parents=True)
    success(["git", "config", "--global", "init.templateDir", machine.template], "/")
    missing = "0" * 40
    _, result = gateseal("--repo", clone, "gate", "--base", missing, "--head", missing)
    assert result["code"] == "unknown_revision"
    assert result["changed"] == []
    assert not hook.exists()
    assert template_setting() == str(machine.template)
    assert machine.template.is_dir()


def test_status_leaves_the_pre_commit_cache_alone(machine, tmp_path, monkeypatch):
    clone = repository(tmp_path / "clone")
    gateseal("--repo", clone, "configure", "--capability", "hygiene")
    cache = tmp_path / "status cache"
    monkeypatch.setenv("PRE_COMMIT_HOME", str(cache))
    code, result = gateseal("--repo", clone, "status")
    assert (code, result["code"]) == (0, "healthy")
    assert not cache.exists()
