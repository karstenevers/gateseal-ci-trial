"""A team policy's npm lockfiles under locks/, through the installed command.

The team starts its policy with gateseal policy init, which writes the bundled
lockfiles, and publishes it from a local Git repository that the team URL
reaches through url.<base>.insteadOf. A repository adopts its typescript
capability, whose ESLint and Prettier come from npm, and commits no lockfile.
"""

import hashlib
import json
import os
import shutil
from pathlib import Path

import pytest
from conftest import with_git_config
from installation import clone, process, success
from test_policy_authoring import TEAM, git, publish, started  # noqa: F401
from typescript_policy import BAD, FORMATTED

LOCKFILE = "locks/prettier-3.10.1.package-lock.json"
STEP = "Run gateseal policy lock in the policy directory."
CLOSED = "http://127.0.0.1:9"
"""A proxy on a closed port, so any download fails at once."""


def reaching(installed, team):
    return with_git_config(
        installed.environment, {f"url.{team.as_uri()}.insteadOf": TEAM}
    )


def adopt(installed, consumer, team, tag, code=0):
    return installed.cli(
        consumer,
        "configure",
        "--capability",
        "typescript",
        "--policy",
        TEAM,
        "--policy-path",
        "policy",
        "--policy-tag",
        tag,
        code=code,
        env=reaching(installed, team),
    )


def remove_lockfile(policy):
    (policy / LOCKFILE).unlink()


def edit_lockfile(policy):
    path = policy / LOCKFILE
    path.write_bytes(path.read_bytes().replace(b"sha512-7", b"sha512-8"))


BROKEN = [
    pytest.param(
        remove_lockfile,
        "policy_lock_missing",
        f"The policy has no {LOCKFILE}, which policy.lock names.",
        id="missing",
    ),
    pytest.param(
        edit_lockfile,
        "policy_lock_edited",
        f"{LOCKFILE} is not the file whose SHA-256 policy.lock records; it was edited.",
        id="another SHA-256",
    ),
]


def test_a_policy_from_git_with_tools_from_npm_configures_and_checks_offline(
    installed,
    started,  # noqa: F811
    tmp_path,
):
    team = started.parent
    git(team, "init", "-q", "--initial-branch=main")
    publish(team, "v1")
    consumer = clone(tmp_path / "origin", tmp_path / "consumer")
    configured = adopt(installed, consumer, team, "v1")
    assert configured["code"] == "configured"
    assert not [name for name in configured["changed"] if "package-lock" in name]
    assert not list(consumer.glob(".gateseal/*.package-lock.json"))
    lockfile = (started / LOCKFILE).read_bytes()
    policy_lock = json.loads((started / "policy.lock").read_bytes())
    recorded = policy_lock["components"]["prettier"]["versions"]["3.10.1"]
    lock = json.loads((consumer / "gateseal.lock").read_bytes())
    tool = lock["components"]["prettier"]
    assert tool["lockfile_sha256"] == recorded["lockfile_sha256"]
    assert recorded["lockfile_sha256"] == hashlib.sha256(lockfile).hexdigest()
    shutil.rmtree(team)
    offline = reaching(installed, team) | {
        name: CLOSED for name in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY")
    }
    offline.pop("NO_PROXY", None)
    assert installed.cli(consumer, "check", env=offline)["code"] == "consistent"


@pytest.mark.parametrize(("change", "code", "message"), BROKEN)
def test_policy_check_refuses_a_lockfile_that_policy_lock_does_not_name(
    installed,
    started,  # noqa: F811
    change,
    code,
    message,
):
    change(started)
    refused = installed.cli(started, "policy", "check", str(started), code=2)
    assert (refused["code"], refused["next_steps"]) == (code, [STEP])
    assert refused["diagnostics"][0]["message"] == message


@pytest.mark.parametrize(("change", "code", "message"), BROKEN)
def test_configure_refuses_a_policy_from_git_with_such_a_lockfile(
    installed,
    started,  # noqa: F811
    tmp_path,
    change,
    code,
    message,
):
    team = started.parent
    git(team, "init", "-q", "--initial-branch=main")
    change(started)
    publish(team, "v1")
    consumer = clone(tmp_path / "origin", tmp_path / "consumer")
    refused = adopt(installed, consumer, team, "v1", code=2)
    assert (refused["code"], refused["next_steps"]) == (code, [STEP])
    assert refused["diagnostics"][0]["message"] == message
    assert not (consumer / "gateseal.lock").exists()


def test_a_new_clone_commits_with_a_tool_from_npm_of_a_policy_from_git(
    installed,
    started,  # noqa: F811
    tmp_path,
):
    """A teammate's first commit reads the lockfile from the policy's commit.

    The clone has stored no policy, the cache holds no install, and no
    gateseal is on the PATH: pre-commit starts the hook from its own
    environment, and the hook fetches the policy with the user's Git.
    """
    team = started.parent
    git(team, "init", "-q", "--initial-branch=main")
    publish(team, "v1")
    consumer = clone(tmp_path / "origin", tmp_path / "consumer")
    adopt(installed, consumer, team, "v1")
    success(["git", "add", "-A"], consumer)
    success(["git", "commit", "-q", "--no-verify", "-m", "Adopt"], consumer)
    teammate = tmp_path / "teammate"
    success(["git", "clone", "-q", consumer, teammate], tmp_path)
    for key, value in (("user.name", "Teammate"), ("user.email", "t@x.invalid")):
        success(["git", "config", key, value], teammate)
    path = os.pathsep.join(
        entry
        for entry in installed.environment["PATH"].split(os.pathsep)
        if not (Path(entry) / "gateseal").exists()
    )
    assert shutil.which("gateseal", path=path) is None
    env = reaching(installed, team) | {
        "PATH": path,
        "XDG_CACHE_HOME": str(tmp_path / "cache"),
    }
    (teammate / "src").mkdir()
    (teammate / "src/greet.ts").write_text(BAD)
    success(["git", "add", "src/greet.ts"], teammate)
    stored = teammate / ".git/gateseal/policies"
    assert not stored.exists()
    first = process(["git", "commit", "-m", "Greet"], teammate, env)
    output = first.stdout + first.stderr
    assert first.returncode == 1, output
    assert "files were modified by this hook" in output, output
    assert (teammate / "src/greet.ts").read_text() == FORMATTED
    success(["git", "add", "src/greet.ts"], teammate)
    success(["git", "commit", "-q", "-m", "Greet"], teammate, env)
    assert list(stored.iterdir())
    assert list((tmp_path / "cache").glob("gateseal/npm/*/node-*/*/node_modules"))
