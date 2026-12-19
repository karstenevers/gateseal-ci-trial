"""Leave a hook that pre-commit install would lose, and say how to make room.

pre-commit install writes a launcher through a link, and moves another tool's
hook over an earlier <launcher>.legacy.
"""

from gateseal import setup
from gateseal.diagnostics import Note
from test_setup import machine, repository, set_up

__all__ = ["machine"]


def test_set_up_leaves_a_hook_that_is_a_link(machine, tmp_path):
    """Another clone's launcher, which pre-commit would write over."""
    setup.installed_pre_commit_python()
    clone = repository(tmp_path / "clone")
    hook = clone / ".git" / "hooks" / "pre-commit"
    hook.parent.mkdir()
    shared = tmp_path / "other clone's launcher"
    other = setup.commit_launcher() + b"# another clone\n"
    shared.write_bytes(other)
    hook.symlink_to(shared)
    changed, found = set_up(clone)
    assert str(hook) not in changed
    assert found == [
        Note(
            "warning",
            "hook_kept",
            f"gateseal left the hook {hook} as it is, because it is a link, and "
            "pre-commit install could change the file that it links to. Replace "
            "the link with a copy of that file, then run gateseal fetch.",
        )
    ]
    assert hook.is_symlink()
    assert shared.read_bytes() == other


def test_set_up_leaves_a_hook_that_would_replace_the_kept_one(machine, tmp_path):
    clone = repository(tmp_path / "clone")
    hook = clone / ".git" / "hooks" / "pre-commit"
    hook.parent.mkdir()
    hook.write_text("#!/usr/bin/env sh\necho new\n")
    legacy = hook.with_name("pre-commit.legacy")
    legacy.write_text("#!/nowhere/bin/sh\necho kept\n")
    changed, found = set_up(clone)
    assert str(hook) not in changed
    assert str(legacy) not in changed
    assert found == [
        Note(
            "warning",
            "hook_kept",
            f"gateseal left the hook {hook} as it is, because pre-commit install "
            f"would move it over {legacy}. Merge the two into pre-commit.legacy "
            "and delete pre-commit, then run gateseal fetch.",
        )
    ]
    assert hook.read_text() == "#!/usr/bin/env sh\necho new\n"
    assert legacy.read_text() == "#!/nowhere/bin/sh\necho kept\n"


def test_set_up_replaces_an_earlier_launcher_beside_the_kept_hook(machine, tmp_path):
    """pre-commit writes over its own launcher, so the kept hook stays."""
    setup.installed_pre_commit_python()
    clone = repository(tmp_path / "clone")
    hook = clone / ".git" / "hooks" / "pre-commit"
    hook.parent.mkdir()
    hook.write_bytes(setup.commit_launcher() + b"# an earlier release\n")
    legacy = hook.with_name("pre-commit.legacy")
    legacy.write_text("#!/usr/bin/env sh\necho kept\n")
    changed, found = set_up(clone)
    assert str(hook) in changed
    assert [note.category for note in found] == ["legacy_hook"]
    assert hook.read_bytes() == setup.commit_launcher()
    assert legacy.read_text() == "#!/usr/bin/env sh\necho kept\n"
