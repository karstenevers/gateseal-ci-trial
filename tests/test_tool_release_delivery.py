"""Offer new tool releases as a pull request, as the scheduled GitHub job does.

gateseal runs with a job's variables. Its repository is a local repository,
and a local server answers for GitHub's pull requests.
"""

import json
import tomllib

import pytest
from both_commands import BOTH
from installation import clone, success
from team_policy import git
from test_pull_request_delivery import PULL, github, message
from tool_upstreams import Upstreams, files, offline, write_policy

__all__ = ["github"]

BRANCH = "gateseal/tools/main"
CLOSING = (
    "gateseal opened this pull request from a scheduled job. It adds each new "
    "version to the reviewed versions and changes no pin. Read the release notes, "
    "then merge it. To make a version the default, run `gateseal policy pin`. "
    "gateseal owns this branch, and each run replaces its commit."
)
TABLE = (
    "| Tool | Newest reviewed version | New version | Release notes |\n"
    "| --- | --- | --- | --- |\n"
)
HOOKS_ROW = (
    "| pre-commit-hooks | 6.0.0 | 6.1.0 | [6.1.0]"
    "(https://github.com/pre-commit/pre-commit-hooks/releases/tag/v6.1.0) |\n"
)
TSC_ROW = (
    "| tsc | 7.0.2 | 7.1.0 | [7.1.0]"
    "(https://www.npmjs.com/package/typescript/v/7.1.0) |\n"
)


@pytest.fixture
def upstreams(tmp_path):
    return Upstreams(tmp_path / "upstream")


@pytest.fixture(params=BOTH)
def gateseal(request, upstreams):
    with offline(request, upstreams) as run:
        yield run


class Job:
    """A policy repository's checkout, its server's repository, and the job."""

    def __init__(self, gateseal, github, tmp_path, folder, eslint=False):
        self.gateseal = gateseal
        self.folder = folder
        self.hosted = tmp_path / "server" / "team" / "policy.git"
        self.checkout = clone(self.hosted, tmp_path / "checkout")
        # The job runs on Linux, where Git keeps the line ends of policy.lock.
        git(self.checkout, "config", "core.autocrlf", "false")
        write_policy(self.checkout / folder, gateseal, eslint)
        git(self.checkout, "add", "-A")
        git(self.checkout, "commit", "-m", "Start the team policy")
        self.env = {
            "GITHUB_ACTIONS": "true",
            "GITHUB_API_URL": github.url,
            "GITHUB_SERVER_URL": (tmp_path / "server").as_uri(),
            "GITHUB_REPOSITORY": "team/policy",
            "GITHUB_REPOSITORY_OWNER": "team",
            "GITHUB_REF_NAME": "main",
            "GITHUB_REF_TYPE": "branch",
            "GATESEAL_UPGRADE_TOKEN": "upgrade-secret",
        }

    def run(self, code=0, env=None):
        """Run the job's command on a fresh checkout of main."""
        git(self.checkout, "checkout", "--force", "main")
        command = ["--json", "policy", "outdated", self.folder, "--pull-request"]
        env = self.env if env is None else env
        return json.loads(self.gateseal(self.checkout, *command, code=code, env=env))

    def offered(self):
        """Return the policy's files on the branch, and the names it changes."""
        git(self.checkout, "fetch", "--force", self.hosted, f"{BRANCH}:offered")
        changed = git(self.checkout, "diff", "--name-only", "main", "offered").split()
        git(self.checkout, "checkout", "--force", "offered")
        found = files(self.checkout / self.folder)
        git(self.checkout, "checkout", "--force", "main")
        return found, changed

    def branches(self):
        return git(self.hosted, "branch", "--list", BRANCH)


@pytest.fixture
def job(gateseal, github, tmp_path):
    return Job(gateseal, github, tmp_path, "policy")


def tools(policy):
    """Return each tool's table in policy.toml, by name."""
    capabilities = tomllib.loads(policy["policy.toml"].decode())["capabilities"]
    return {
        name: table
        for capability in capabilities.values()
        for name, table in capability["tools"].items()
    }


def test_new_releases_become_one_pull_request_that_later_runs_update(
    job, upstreams, github
):
    upstreams.package("typescript", "7.1.0")
    result = job.run()
    assert message(result) == f"Added the new tool releases in pull request {PULL}."
    lockfile = "locks/tsc-7.1.0.package-lock.json"
    assert result["changed"] == [lockfile, "policy.lock", "policy.toml"]
    assert result["next_steps"] == [
        "Read the release notes, then merge the pull request."
    ]
    policy, changed = job.offered()
    assert changed == [f"policy/{name}" for name in result["changed"]]
    assert tools(policy)["tsc"]["pin"] == "6.0.3"
    assert set(tools(policy)["tsc"]["reviewed"]) == {"6.0.3", "7.0.2", "7.1.0"}
    listed, opened = github.requests
    assert listed[:2] == (
        "GET",
        "/repos/team/policy/pulls?state=open&head=team%3Agateseal%2Ftools%2Fmain"
        "&base=main",
    )
    assert opened == (
        "POST",
        "/repos/team/policy/pulls",
        "Bearer upgrade-secret",
        {
            "title": "Review tsc 7.1.0",
            "body": f"{TABLE}{TSC_ROW}\n{CLOSING}",
            "head": BRANCH,
            "base": "main",
        },
    )
    subject = "log", "-1", "--format=%an %s", BRANCH
    assert git(job.hosted, *subject) == "github-actions[bot] Review tsc 7.1.0"

    upstreams.tag("pre-commit-hooks", "v6.1.0")
    job.run()
    assert [request[:2] for request in github.requests[2:]] == [
        listed[:2],
        ("PATCH", "/repos/team/policy/pulls/7"),
    ]
    [pull] = github.open
    assert pull["title"] == "Review 2 new tool releases"
    assert pull["body"] == f"{TABLE}{HOOKS_ROW}{TSC_ROW}\n{CLOSING}"
    assert git(job.hosted, "log", "--format=%s", BRANCH).splitlines() == [
        "Review 2 new tool releases",
        "Start the team policy",
    ]
    policy, _ = job.offered()
    assert tools(policy)["pre-commit-hooks"]["pin"] == "6.0.0"
    assert tools(policy)["pre-commit-hooks"]["reviewed"][0] == "6.1.0"
    git(job.checkout, "checkout", "--force", "offered")
    job.gateseal(job.checkout, "policy", "check", "policy")


def test_a_policy_at_the_repository_root_works_too(
    gateseal, upstreams, github, tmp_path
):
    job = Job(gateseal, github, tmp_path, ".")
    upstreams.tag("pre-commit-hooks", "v6.1.0")
    job.run()
    assert job.offered()[1] == ["policy.lock", "policy.toml"]


def test_a_current_policy_gets_no_pull_request(job, github):
    result = job.run()
    assert (result["code"], result["changed"]) == ("current", [])
    assert (github.requests, job.branches()) == ([], "")


def test_a_release_that_cannot_be_added_stays_out_and_is_named(job, upstreams, github):
    upstreams.tag("pre-commit-hooks", "v6.1.0")
    (upstreams.betterleaks("1.11.0") / "checksums.txt").unlink()
    result = job.run()
    missing = "The betterleaks 1.11.0 release has no checksums.txt."
    [warning] = [e for e in result["diagnostics"] if e["severity"] == "warning"]
    assert warning == {
        "severity": "warning",
        "category": "upstream_asset_missing",
        "message": f"betterleaks 1.11.0 was not added: {missing}",
    }
    [pull] = github.open
    assert pull["title"] == "Review pre-commit-hooks 6.1.0"
    assert pull["body"] == (
        f"{TABLE}{HOOKS_ROW}\nNot added:\n\n- betterleaks 1.11.0\n\n"
        f"  ```text\n  {missing}\n  ```\n\n{CLOSING}"
    )
    policy, changed = job.offered()
    assert changed == ["policy/policy.lock", "policy/policy.toml"]
    assert tools(policy)["betterleaks"]["reviewed"] == ["1.10.1"]
    assert b"1.11.0" not in policy["policy.lock"]


def test_the_job_adds_no_release_whose_lock_runs_its_code(
    gateseal, upstreams, github, tmp_path
):
    """The job can push, and reading an ESLint preset runs the release's code."""
    upstreams.package("eslint", "10.15.0")
    job = Job(gateseal, github, tmp_path, "policy", eslint=True)
    upstreams.package("eslint", "10.16.0")
    upstreams.tag("pre-commit-hooks", "v6.1.0")
    result = job.run()
    refusal = (
        "Locking eslint 10.16.0 runs the code of its packages to read its presets, "
        "so a job that can push to this repository does not."
    )
    [warning] = [e for e in result["diagnostics"] if e["severity"] == "warning"]
    assert warning == {
        "severity": "warning",
        "category": "review_by_hand",
        "message": f"eslint 10.16.0 was not added: {refusal}",
    }
    [pull] = github.open
    assert pull["body"] == (
        f"{TABLE}{HOOKS_ROW}\nNot added:\n\n- eslint 10.16.0\n\n"
        f"  ```text\n  {refusal}\n  ```\n\n{CLOSING}"
    )
    policy, _ = job.offered()
    assert tools(policy)["eslint"]["reviewed"] == ["10.15.0"]

    git(upstreams.root / "pre-commit-hooks", "tag", "-d", "v6.1.0")
    refused = job.run(code=2)
    assert refused["code"] == "review_by_hand"
    step = "Review eslint 10.16.0, then run gateseal policy add eslint 10.16.0"
    assert refused["next_steps"] == [f"{step} in the policy directory."]


def test_the_job_runs_no_code_of_a_version_the_policy_reviews(
    gateseal, upstreams, github, tmp_path
):
    """A lost lockfile makes any addition read the ESLint presets again."""
    upstreams.package("eslint", "10.15.0")
    job = Job(gateseal, github, tmp_path, "policy", eslint=True)
    git(job.checkout, "rm", "-q", "policy/locks/eslint-10.15.0.package-lock.json")
    git(job.checkout, "commit", "-q", "-m", "Lose a lockfile")
    upstreams.tag("pre-commit-hooks", "v6.1.0")
    refused = job.run(code=2)
    assert refused["code"] == "review_by_hand"
    assert (
        "Locking eslint 10.15.0 runs the code" in refused["diagnostics"][1]["message"]
    )
    assert (github.requests, job.branches()) == ([], "")


def test_the_job_fails_when_no_release_can_be_added(job, upstreams, github):
    before = files(job.checkout / "policy")
    (upstreams.betterleaks("1.11.0") / "checksums.txt").unlink()
    upstreams.coverage("7.18.0")
    (upstreams.root / "pypi.org/pypi/coverage/7.18.0/json").unlink()
    refused = job.run(code=2)
    assert refused["code"] == "upstream_asset_missing"
    assert message(refused) == "No new tool release could be added."
    step = "Check that {0} is released, then run gateseal policy add {0} again."
    assert refused["diagnostics"][1]["message"].splitlines() == [
        "betterleaks 1.11.0: The betterleaks 1.11.0 release has no checksums.txt. "
        f"Next: {step.format('betterleaks 1.11.0')}",
        "coverage 7.18.0: PyPI has no release 7.18.0 of coverage, the package of "
        f"coverage. Next: {step.format('coverage 7.18.0')}",
    ]
    assert refused["next_steps"] == [step.format("betterleaks 1.11.0")]
    assert (github.requests, job.branches()) == ([], "")
    assert files(job.checkout / "policy") == before


def test_a_job_without_the_token_fails_before_it_reads_upstream(job, github):
    env = job.env | {"GATESEAL_UPGRADE_TOKEN": "", "UNREACHABLE": "1"}
    refused = job.run(code=4, env=env)
    assert refused["code"] == "missing_token"
    assert "secret named GATESEAL_UPGRADE_TOKEN" in refused["next_steps"][0]


def test_a_pull_request_needs_a_ci_job(job, upstreams, github):
    upstreams.tag("pre-commit-hooks", "v6.1.0")
    refused = job.run(code=2, env=job.env | {"GITHUB_ACTIONS": "false"})
    assert refused["code"] == "invalid_invocation"
    assert message(refused).endswith("needs a job of azure or github.")
    assert success(["git", "status", "--porcelain"], job.checkout).stdout == ""
    assert github.requests == []
