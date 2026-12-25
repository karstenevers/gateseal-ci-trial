"""Run two releases that name different pre-commit versions on one machine."""

import shutil

import pytest
from conftest import TRACKED, home_environment
from installation import (
    next_release,
    package_version,
    runtime_release,
    share_uv_pythons,
    success,
    tag_release,
)

OLDER = "4.6.0"
"""A pre-commit release older than PRE_COMMIT, which the older release runs."""


@pytest.fixture(scope="module")
def older(installed, gateseal_origin, tmp_path_factory):
    """Install and tag a release four after this one, whose pre-commit is older.

    The releases one to three after this one belong to other modules' fixtures.
    """
    directory = tmp_path_factory.mktemp("older pre-commit ü").resolve()
    version = package_version()
    for _ in range(4):
        version = next_release(version)
    package, installation = runtime_release(installed, directory, version, OLDER)
    tag_release(gateseal_origin, version, package)
    return installation


def pre_commit_check(result):
    (check,) = (e for e in result["diagnostics"] if e.get("check") == "pre-commit")
    return check


@pytest.mark.parametrize("older_first", [True, False])
def test_either_release_serves_both(installed, older, tmp_path, older_first):
    """The newer release replaces an older pre-commit, and the older one keeps a
    newer pre-commit."""
    home = tmp_path / "home"
    home.mkdir()
    env = dict(installed.environment, **home_environment(home))
    # Keep the settings of installed's home, such as its rewrites to
    # gateseal_origin, but not its pre-commit.
    shutil.copy(installed.environment["GIT_CONFIG_GLOBAL"], env["GIT_CONFIG_GLOBAL"])
    share_uv_pythons(home)
    tools = str(home / ".local/share/gateseal/tools/pre-commit")
    repositories = []
    for release in (older, installed) if older_first else (installed, older):
        name = "older" if release is older else "newer"
        origin = tmp_path / f"{name}.git"
        success(["git", "init", "--bare", "--initial-branch=main", origin], tmp_path)
        root = tmp_path / name
        success(["git", "clone", origin, root], tmp_path, env)
        for key, value in (("user.name", "Dev"), ("user.email", "d@e.invalid")):
            success(["git", "config", key, value], root, env)
        configured = release.cli(root, "configure", "--capability", "hygiene", env=env)
        repositories.append((release, root))
    assert (tools in configured["changed"]) is older_first

    for release, root in repositories:
        status = release.cli(root, "status", env=env)
        assert status["code"] == "healthy"
        assert pre_commit_check(status)["status"] == "passed"
        assert release.cli(root, "run", env=env)["code"] == "checks_passed"
        success(["git", "add", *TRACKED], root, env)
        committed = success(["git", "commit", "-m", "Adopt hygiene"], root, env)
        assert "check yaml" in committed.stderr
