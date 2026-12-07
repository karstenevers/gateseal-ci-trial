"""Offer an upgrade's changed files as a pull request from a CI job.

The job's checkout is on the branch the pull request targets. The changed
files become one commit on a branch that gateseal owns for that target, and
each run replaces that branch. The commit takes its date from the commit it
follows, so a run that finds the same release makes the same commit, and its
push changes nothing.
"""

from collections.abc import Mapping
from dataclasses import replace

from gateseal.ci_providers.model import Access, Follower, PullRequest
from gateseal.diagnostics import Result
from gateseal.environments import tool_environment
from gateseal.processes import execute
from gateseal.worktree import Worktree

BRANCH = "gateseal/upgrade/"
"""The start of the branch that gateseal owns for each base branch."""

MOVED = ("upgrade", "rollback", "change")


def _title(result: Result) -> str | None:
    """Name the first target that moved: gateseal, then the policy, then a tool."""
    moved = (
        (str(entry["target"]), str(entry["to"]).split(" ")[0])
        for entry in result.entries
        if entry.get("state") in MOVED
    )
    return next((f"Upgrade {target} to {to}" for target, to in moved), None)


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
    access: Access,
    result: Result,
    environment: Mapping[str, str],
) -> Result:
    """Push result's changed files to a branch and offer them as a pull request.

    access is the follower's, read before the upgrade ran. Only those files
    are committed, whatever else the job staged. An upgrade that moved no
    target is returned as it is.
    """
    title = _title(result)
    if title is None:
        return result
    branch = BRANCH + access.base
    env = tool_environment()

    def git(*arguments: str, next_step: str = "") -> str:
        command = [worktree.git, *arguments]
        done = execute(command, worktree.root, env, next_step=next_step)
        return done.stdout.decode().strip()

    when = git("show", "--no-patch", "--format=%cI", "HEAD")
    name, email = access.author
    for role in ("AUTHOR", "COMMITTER"):
        env |= {f"GIT_{role}_NAME": name, f"GIT_{role}_EMAIL": email}
        env[f"GIT_{role}_DATE"] = when
    git("checkout", "--quiet", "-B", branch)
    # The commit holds the upgrade alone, whatever an earlier step staged.
    git("reset", "--quiet")
    git("add", "--all", "--", *result.changed)
    git("commit", "--quiet", "--message", title)
    _git_config(env, access.git_config)
    target = f"HEAD:refs/heads/{branch}"
    git("push", "--quiet", "--force", access.url, target, next_step=access.repair)
    body = (
        f"{result.details}\n\ngateseal opened this pull request from a scheduled "
        "job. Review the changed files, then merge it. A newer release replaces "
        "its commit."
    )
    change = PullRequest(branch, access.base, title, body)
    url = follower.propose(change, environment)
    return replace(
        result,
        message=f"Upgraded the tracked files in pull request {url}.",
        next_steps=("Review the pull request, then merge it.",),
    )
