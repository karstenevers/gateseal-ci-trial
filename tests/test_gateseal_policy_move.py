"""Move gateseal and a team's Git policy to a new layout in one gateseal upgrade.

installed reads one policy schema, and later_release, a release built from
this tree, reads only the next one, as gateseal 0.3.0 and 0.4.0 read schema
5 and 6. The team policy's v1 has installed's schema and v2 later_release's,
so no release reads both, and the repository moves to both in one upgrade.
"""

import dataclasses
import json

import pytest
from conftest import TRACKED, commit_hygiene
from gateseal.policy import SCHEMAS
from installation import (
    clone,
    install,
    package_version,
    success,
    tag_release,
    versioned_package,
)
from team_policy import URL, environment, git, publish

pytestmark = pytest.mark.integration

(SCHEMA,) = SCHEMAS
MAJOR, MINOR, _ = package_version().split(".")
LAYOUT = f"{MAJOR}.{int(MINOR) + 1}.0"


def later_schema(text):
    old = f"schema = {SCHEMA}\n"
    assert old in text
    return text.replace(old, f"schema = {SCHEMA + 1}\n", 1)


@pytest.fixture(scope="module")
def later_release(installed, gateseal_origin, tmp_path_factory):
    """Install and tag a release that reads only the next policy schema."""
    directory = tmp_path_factory.mktemp("layout release ü").resolve()
    package = versioned_package(directory / "package", LAYOUT)
    source = package / "src/gateseal"
    reader = source / "policy.py"
    old = f"SCHEMAS = frozenset({{{SCHEMA}}})"
    assert old in reader.read_text()
    reader.write_text(
        reader.read_text().replace(old, f"SCHEMAS = frozenset({{{SCHEMA + 1}}})")
    )
    bundled = source / "data/reference/policy.toml"
    bundled.write_text(later_schema(bundled.read_text()))
    tag_release(gateseal_origin, LAYOUT, package)
    return dataclasses.replace(
        install(directory, package), environment=installed.environment
    )


@pytest.fixture(scope="module")
def team(tmp_path_factory):
    """Publish v1 in installed's policy layout and v2 in later_release's."""
    origin = tmp_path_factory.mktemp("layout team ü") / "gateseal-policy"
    origin.mkdir()
    git(origin, "init", "--initial-branch=main")

    def newer(data):
        policy = data / "policy.toml"
        policy.write_text(later_schema(policy.read_text()))

    return origin, {"v1": publish(origin, "v1"), "v2": publish(origin, "v2", newer)}


def tracked(root):
    return {name: (root / name).read_bytes() for name in TRACKED}


def adopted(installed, root, env):
    """Configure root on the team policy's v1 with installed, and commit it."""
    installed.cli(
        root,
        "configure",
        "--capability",
        "hygiene",
        "--policy",
        URL,
        "--policy-path",
        "policy",
        "--policy-tag",
        "v1",
        env=env,
    )
    installed.cli(root, "setup", "--refresh", env=env)
    success(["git", "add", *TRACKED], root)
    success(["git", "commit", "-m", "Adopt the team policy v1"], root)
    return root


@pytest.mark.parametrize("pinned", [False, True], ids=["tag", "tag and commit"])
def test_one_upgrade_moves_gateseal_and_the_policy_to_the_new_layout(
    installed, later_release, team, tmp_path, pinned
):
    origin, commits = team
    env = environment(installed, origin)
    consumer = adopted(installed, clone(tmp_path / "origin", tmp_path / "ü"), env)
    commit = ["--policy-commit", commits["v2"]] if pinned else []

    moved = later_release.cli(
        consumer, "upgrade", "--policy-tag", "v2", *commit, env=env
    )
    assert moved["code"] == "upgraded"
    assert "gateseal.toml" in moved["changed"]
    manifest = (consumer / "gateseal.toml").read_text()
    assert f'commit = "{commits["v2"]}"\ntag = "v2"' in manifest
    assert later_release.cli(consumer, "configure", env=env)["changed"] == []
    success(["git", "add", *TRACKED], consumer)
    commit_hygiene(consumer, env)
    committed = success(["git", "show", "HEAD:gateseal.lock"], consumer).stdout
    assert json.loads(committed)["gateseal"]["version"] == LAYOUT
    assert later_release.cli(consumer, "check", env=env)["code"] == "consistent"


def test_a_move_that_cannot_complete_changes_no_file(
    installed, later_release, team, tmp_path
):
    origin, _ = team
    env = environment(installed, origin)
    consumer = adopted(installed, clone(tmp_path / "origin", tmp_path / "ü"), env)
    before = tracked(consumer)

    stuck = later_release.cli(consumer, "upgrade", code=2, env=env)
    assert stuck["code"] == "unsupported_schema"
    (step,) = stuck["next_steps"]
    assert "--policy-tag" in step
    assert "--policy-commit" in step

    missing = later_release.cli(
        consumer, "upgrade", "--policy-tag", "v9", code=2, env=env
    )
    assert missing["code"] == "policy_tag_missing"

    for extra in (
        ["pre-commit-hooks"],
        ["--reason", "Needed for the migration"],
        ["--review-by", "2027-01-31"],
    ):
        refused = later_release.cli(
            consumer, "upgrade", "--policy-tag", "v2", *extra, code=2, env=env
        )
        assert refused["code"] == "invalid_invocation"
        message = refused["diagnostics"][0]["message"]
        for allowed in ("--policy bundled", "--policy-tag", "--policy-commit"):
            assert allowed in message
    assert tracked(consumer) == before
