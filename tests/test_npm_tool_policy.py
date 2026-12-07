"""The first start of a tool from npm reads its lockfile from the policy.

A consumer adopts the typescript capability from a team policy in Git, whose
release is the bundled policy. A fresh clone of it has stored no release, so
the hook fetches the one that the Lock pins, as every gateseal command does.
"""

import json
import os

import pytest
from gateseal import npm_tool
from gateseal.policy import bundled_root
from installation import clone, success
from node_policy import lockfile_path
from team_policy import URL, publish
from test_cli_commands import commit, configure, map_team_url

PRETTIER = "3.10.1"


@pytest.fixture(scope="module")
def team(tmp_path_factory):
    """A team policy origin and a consumer that committed its typescript check."""
    root = tmp_path_factory.mktemp("npm tool team policy")
    origin = root / "gateseal-policy"
    origin.mkdir()
    success(["git", "init", "--quiet", "--initial-branch=main"], origin)
    publish(origin, "v1")
    consumer = clone(root / "consumer origin", root / "consumer")
    with pytest.MonkeyPatch.context() as monkeypatch:
        map_team_url(monkeypatch, origin)
        configure(
            consumer,
            "--capability",
            "typescript",
            "--policy",
            URL,
            "--policy-path",
            "policy",
            "--policy-tag",
            "v1",
        )
    commit(consumer, "Adopt the team policy")
    return origin, consumer


@pytest.fixture
def fresh(team, tmp_path, monkeypatch):
    """A new clone of the consumer, as the working folder of a commit's hook."""
    origin, consumer = team
    map_team_url(monkeypatch, origin)
    fresh = tmp_path / "fresh"
    success(["git", "clone", "--quiet", consumer, fresh], tmp_path)
    monkeypatch.chdir(fresh)
    return fresh


def test_a_first_start_reads_the_lockfile_from_the_policy_that_it_fetches(
    fresh, monkeypatch
):
    """git commit -a names another index, which the hook keeps for the tool."""
    index = str(fresh / ".git/index.commit")
    monkeypatch.setenv("GIT_INDEX_FILE", index)
    lockfile = (bundled_root() / lockfile_path("prettier", PRETTIER)).read_text()
    assert npm_tool.policy_lockfile("prettier") == lockfile
    assert list((fresh / ".git/gateseal/policies").iterdir())
    assert os.environ["GIT_INDEX_FILE"] == index


def test_a_lock_that_records_another_lockfile_reads_none(fresh, monkeypatch):
    monkeypatch.delenv("GIT_INDEX_FILE", raising=False)
    lock = json.loads((fresh / "gateseal.lock").read_bytes())
    lock["components"]["prettier"]["lockfile_sha256"] = "0" * 64
    (fresh / "gateseal.lock").write_text(json.dumps(lock))
    with pytest.raises(npm_tool.Stopped) as stopped:
        npm_tool.policy_lockfile("prettier")
    assert str(stopped.value) == (
        "Lock inputs or ownership disagree with the selected policy.\n"
        "Next: gateseal configure"
    )
    assert "GIT_INDEX_FILE" not in os.environ
