"""Offer an upgrade's changed files as a pull request from a CI job.

The job's checkout is on the branch the pull request targets. The changed
files become one commit on a branch that gateseal owns, and each run replaces
that branch. The commit takes its date from the commit it follows, so a run
that finds the same release makes the same commit, and its push changes
nothing.
"""

from collections.abc import Mapping
from dataclasses import replace

from gateseal.ci_providers.model import Follower, PullRequest
from gateseal.diagnostics import Result
from gateseal.environments import tool_environment
from gateseal.processes import execute
from gateseal.worktree import Worktree

BRANCH = "gateseal/upgrade"

MOVED = ("upgrade", "rollback", "change")


def _title(result: Result) -> str:
    """Name the first target that moved: gateseal, then the policy, then a tool."""
    target, version = next(
        (str(entry["target"]), str(entry["to"]).split(" ")[0])
        for entry in result.entries
        if entry.get("state") in MOVED
    )
    return f"Upgrade {target} to {version}"


def _git_config(environment: dict[str, str], settings: Mapping[str, str]) -> None:
    """Add settings to the Git configuration that environment carries."""
    count = int(environment.get("GIT_CONFIG_COUNT", "0"))
    for index, (key, value) in enumerate(settings.items(), count):
        environment[f"GIT_CONFIG_KEY_{index}"] = key
        environment[f"GIT_CONFIG_VALUE_{index}"] = value
    environment["GIT_CONFIG_COUNT"] = str(count + len(settings))


def deliver(
    worktree: Worktree,
    follower: Follower,
    result: Result,
    environment: Mapping[str, str],
) -> Result:
    """Push result's changed files to BRANCH and offer them as a pull request.

    An upgrade that changed nothing is returned as it is.
    """
    if not result.changed:
        return result
    access = follower.access(environment)
    title = _title(result)
    env = tool_environment()

    def git(*arguments: str) -> str:
        done = execute([worktree.git, *arguments], worktree.root, env)
        return done.stdout.decode().strip()

    when = git("show", "--no-patch", "--format=%cI", "HEAD")
    name, email = access.author
    for role in ("AUTHOR", "COMMITTER"):
        env |= {f"GIT_{role}_NAME": name, f"GIT_{role}_EMAIL": email}
        env[f"GIT_{role}_DATE"] = when
    git("checkout", "--quiet", "-B", BRANCH)
    git("add", "--all", "--", *result.changed)
    git("commit", "--quiet", "--message", title)
    _git_config(env, access.git_config)
    git("push", "--quiet", "--force", access.url, f"HEAD:refs/heads/{BRANCH}")
    body = (
        f"{result.details}\n\ngateseal opened this pull request from a scheduled "
        "job. Review the changed files, then merge it. A newer release replaces "
        "its commit."
    )
    url = follower.propose(PullRequest(BRANCH, title, body), environment)
    return replace(
        result,
        message=f"Upgraded the tracked files in pull request {url}.",
        next_steps=("Review the pull request, then merge it.",),
    )
