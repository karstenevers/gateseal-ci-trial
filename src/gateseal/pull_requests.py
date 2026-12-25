"""Offer changed files as a pull request from a CI job.

The job's checkout is on the branch the pull request targets. The changed
files become one commit on a branch that gateseal owns for that target, and
each run replaces that branch. The commit takes its date from the commit it
follows, so a run that finds the same release makes the same commit, and its
push changes nothing.
"""

from collections.abc import Iterable, Mapping

from gateseal.ci_providers.model import Access, Follower, PullRequest
from gateseal.environments import tool_environment
from gateseal.processes import execute
from gateseal.worktree import Worktree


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
    change: PullRequest,
    files: Iterable[str],
    environment: Mapping[str, str],
) -> str:
    """Push files to change's branch, and return the URL of its pull request.

    access is the follower's, read before the job changed a file. files are
    paths in the worktree. Only they are committed, whatever else the job staged.
    """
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
    git("checkout", "--quiet", "-B", change.branch)
    git("reset", "--quiet")
    git("add", "--all", "--", *files)
    git("commit", "--quiet", "--message", change.title)
    _git_config(env, access.git_config)
    target = f"HEAD:refs/heads/{change.branch}"
    git("push", "--quiet", "--force", access.url, target, next_step=access.repair)
    return follower.propose(change, environment)
