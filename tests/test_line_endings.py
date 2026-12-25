"""A clone whose Git converts line ends checks and commits as any other clone.

Git for Windows turns core.autocrlf on by default. A checkout then holds the
files that gateseal owns with CRLF line ends, and Git stores them with LF.
"""

import pytest
from conftest import CONSUMER, published_origin
from gateseal.managed_files import CONFIG
from installation import process, success

pytestmark = pytest.mark.integration


@pytest.fixture(params=["true", "false"])
def teammate(request, installed, tmp_path):
    """A teammate's clone of an adopted repository, with core.autocrlf set, where
    gateseal fetch installed the launcher."""
    origin = published_origin(installed, tmp_path)
    root = tmp_path / CONSUMER
    setting = f"core.autocrlf={request.param}"
    success(["git", "clone", "--config", setting, origin, root], tmp_path)
    success(["git", "config", "user.name", "gateseal test"], root)
    success(["git", "config", "user.email", "gateseal@example.invalid"], root)
    assert (b"\r\n" in (root / CONFIG).read_bytes()) == (request.param == "true")
    installed.cli(root, "fetch")
    return root


def test_an_unchanged_clone_passes_the_check_and_commits(installed, teammate):
    assert installed.cli(teammate, "check")["code"] == "consistent"
    (teammate / "notes.txt").write_bytes(b"clean\n")
    success(["git", "add", "notes.txt"], teammate)
    committed = success(["git", "commit", "-m", "Add notes"], teammate)
    shown = committed.stdout + committed.stderr
    assert "Check files and tools against gateseal.lock" in shown


def test_a_changed_owned_file_fails_the_check_and_the_commit(installed, teammate):
    config = teammate / CONFIG
    config.write_bytes(config.read_bytes() + b"# local\n")
    assert installed.cli(teammate, "check", code=2)["code"] == "ownership_conflict"
    success(["git", "add", CONFIG], teammate)
    refused = process(["git", "commit", "-m", "Edit an owned file"], teammate)
    shown = refused.stdout + refused.stderr
    assert refused.returncode == 1, shown
    assert f"gateseal: The staged {CONFIG} differs from the file gateseal wrote." in (
        shown
    )
