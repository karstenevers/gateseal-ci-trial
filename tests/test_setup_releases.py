"""Set up two releases that name different pre-commit versions on one machine."""

import shutil

import pytest
from conftest import TRACKED, home_environment
from gateseal.compiler_release import PRE_COMMIT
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
def test_setup_of_either_release_serves_both(installed, older, tmp_path, older_first):
    home = tmp_path / "home"
    home.mkdir()
    env = dict(installed.environment, **home_environment(home))
    # Keep the settings of installed's home, such as its rewrites to
    # gateseal_origin, but not its setup.
    shutil.copy(installed.environment["GIT_CONFIG_GLOBAL"], env["GIT_CONFIG_GLOBAL"])
    success(["git", "config", "--global", "--unset", "init.templateDir"], home, env)
    share_uv_pythons(home)
    first, second = (older, installed) if older_first else (installed, older)
    first.cli(home, "setup", env=env)

    repositories = []
    for release, name in ((installed, "newer"), (older, "older")):
        origin = tmp_path / f"{name}.git"
        success(["git", "init", "--bare", "--initial-branch=main", origin], tmp_path)
        root = tmp_path / name
        success(["git", "clone", origin, root], tmp_path, env)
        for key, value in (("user.name", "Dev"), ("user.email", "d@e.invalid")):
            success(["git", "config", key, value], root, env)
        release.cli(root, "configure", "--capability", "hygiene", env=env)
        repositories.append((release, root))

    if older_first:
        refused = installed.cli(repositories[0][1], "run", code=3, env=env)
        assert refused["code"] == "needs_setup"
        assert refused["next_steps"] == [f"uvx gateseal@{package_version()} setup"]
        assert refused["diagnostics"][0]["message"] == (
            f"gateseal {package_version()} needs pre-commit {PRE_COMMIT} or newer, "
            f"but gateseal setup installed pre-commit {OLDER} under "
            f"{home / '.local/share/gateseal/tools'}."
        )
    set_up = second.cli(home, "setup", env=env)
    assert set_up["code"] == ("set_up" if older_first else "already_set_up")
    assert f"pre-commit {PRE_COMMIT} and its commit launcher" in str(set_up)

    for release, root in repositories:
        status = release.cli(root, "status", env=env)
        assert status["code"] == "healthy"
        assert pre_commit_check(status)["status"] == "passed"
        assert release.cli(root, "run", env=env)["code"] == "checks_passed"
        success(["git", "add", *TRACKED], root, env)
        committed = success(["git", "commit", "-m", "Adopt hygiene"], root, env)
        assert "check yaml" in committed.stderr
