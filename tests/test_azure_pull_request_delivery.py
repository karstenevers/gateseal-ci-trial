"""Offer a policy release as a pull request, as the Azure Pipelines job does.

gateseal runs with a job's variables. Its repository is a local repository,
and a local server answers for the pull requests of Azure Repos.
"""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qsl, urlsplit

import pytest
from gateseal.ci_providers import azure as provider
from gateseal.ci_providers.model import PullRequest
from installation import clone, success
from team_policy import URL, git, publish
from test_pull_request_delivery import BRANCH, branch, gateseal, message, offer, team

__all__ = ["gateseal", "team"]

API = "/team/project-id/_apis/git/repositories/repo-id/pullrequests"
WEB = "https://dev.azure.com/team/app/_git/app"


class AzureRepos:
    """A server that keeps the pull requests of one repository.

    requests holds each request: its method, path, query, token and JSON body.
    refuse makes every answer that status.
    """

    def __init__(self):
        self.requests = []
        self.open = []
        self.refuse = None
        repos = self

        class Handler(BaseHTTPRequestHandler):
            def answer(self):
                size = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(size)) if size else None
                url = urlsplit(self.path)
                query = dict(parse_qsl(url.query))
                token = self.headers["Authorization"]
                repos.requests.append((self.command, url.path, query, token, body))
                status, reply = repos.reply(self.command, body)
                self.send_response(status)
                self.end_headers()
                self.wfile.write(json.dumps(reply).encode())

            do_GET = do_POST = do_PATCH = answer

            def log_message(self, *arguments):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}/team/"

    def reply(self, method, body):
        if self.refuse:
            return self.refuse, {"message": "TF401027: You need the Git permission"}
        if method == "GET":
            return 200, {"value": self.open, "count": len(self.open)}
        if method == "POST":
            self.open = [{"pullRequestId": 7, **body}]
        else:
            self.open[0] |= body
        return 201, {"pullRequestId": 7, "repository": {"webUrl": WEB}}


@pytest.fixture
def azure():
    repos = AzureRepos()
    yield repos
    repos.server.shutdown()


@pytest.fixture
def job(gateseal, azure, tmp_path):
    """A repository on v1, its server's repository, and the job's variables."""
    hosted = tmp_path / "server" / "app.git"
    consumer = clone(hosted, tmp_path / "consumer")
    env = {
        "GITHUB_ACTIONS": "",
        "TF_BUILD": "True",
        "SYSTEM_COLLECTIONURI": azure.url,
        "SYSTEM_TEAMPROJECTID": "project-id",
        "BUILD_REPOSITORY_ID": "repo-id",
        "BUILD_REPOSITORY_URI": hosted.as_uri().replace("file://", "file://team@"),
        "BUILD_SOURCEBRANCH": "refs/heads/main",
        "BUILD_REPOSITORY_PROVIDER": "TfsGit",
        "GATESEAL_JOB_TOKEN": "job-token",
    }
    flags = ["--policy", URL, "--policy-path", "policy", "--policy-tag", "v1"]
    gateseal(consumer, "configure", "--capability", "hygiene", *flags)
    success(["git", "add", "-A"], consumer)
    success(["git", "commit", "-m", "Adopt the team policy"], consumer)
    return consumer, hosted, env


def test_a_newer_release_becomes_one_pull_request_that_later_runs_update(
    gateseal, team, job, azure
):
    consumer, hosted, env = job
    assert offer(gateseal, consumer, env)["changed"] == []
    assert azure.requests == []
    publish(team, "v2")
    base = git(consumer, "rev-parse", "main")
    trace = consumer.parent / "trace"
    traced = {"GIT_TRACE2_EVENT": str(trace), "GIT_TRACE2_CONFIG_PARAMS": "http.*"}
    result = offer(gateseal, consumer, env | traced)
    header = f"http.{hosted.as_uri()}.extraheader"
    pushes = [
        event
        for event in map(json.loads, trace.read_text().splitlines())
        if event.get("param") == header
    ]
    assert pushes
    assert {event["value"] for event in pushes} == {"AUTHORIZATION: bearer job-token"}
    pull = f"{WEB}/pullrequest/7"
    assert message(result) == f"Upgraded the tracked files in pull request {pull}."
    assert branch(hosted)[1:] == [base]
    assert git(hosted, "log", "-1", "--format=%an %s", BRANCH) == (
        "Azure Pipelines Upgrade policy to v2"
    )
    listed, opened = azure.requests
    refs = {"sourceRefName": f"refs/heads/{BRANCH}", "targetRefName": "refs/heads/main"}
    assert listed[:3] == (
        "GET",
        API,
        {f"searchCriteria.{key}": ref for key, ref in refs.items()}
        | {"searchCriteria.sourceRepositoryId": "repo-id", "api-version": "7.1"},
    )
    assert opened[:4] == ("POST", API, {"api-version": "7.1"}, "Bearer job-token")
    assert opened[4]["title"] == "Upgrade policy to v2"
    assert refs.items() <= opened[4].items()
    assert "policy v1 at " in opened[4]["description"]

    first = branch(hosted)
    offer(gateseal, consumer, env)
    assert branch(hosted) == first
    assert [request[:2] for request in azure.requests[2:]] == [
        listed[:2],
        ("PATCH", f"{API}/7"),
    ]

    publish(team, "v3")
    offer(gateseal, consumer, env)
    assert git(hosted, "log", "-1", "--format=%s", BRANCH) == "Upgrade policy to v3"
    assert azure.open == [azure.open[0]]
    assert azure.open[0]["title"] == "Upgrade policy to v3"


def test_a_job_without_its_token_names_the_env_it_needs(gateseal, job, azure):
    consumer, hosted, env = job
    del env["GATESEAL_JOB_TOKEN"]
    refused = offer(gateseal, consumer, env, code=4)
    assert refused["code"] == "missing_token"
    assert refused["next_steps"] == [
        "Add GATESEAL_JOB_TOKEN: $(System.AccessToken) to the env of the step."
    ]
    assert azure.requests == []
    assert success(["git", "branch", "--list", BRANCH], hosted).stdout == ""


def test_a_job_on_a_tag_asks_for_a_branch_before_it_pushes(gateseal, job, azure):
    consumer, hosted, env = job
    on_tag = env | {"BUILD_SOURCEBRANCH": "refs/tags/v1"}
    refused = offer(gateseal, consumer, on_tag, code=2)
    assert refused["code"] == "invalid_invocation"
    assert message(refused).startswith("The job runs on refs/tags/v1,")
    assert refused["next_steps"] == ["Run the pipeline on a branch."]
    assert azure.requests == []
    assert success(["git", "branch", "--list", BRANCH], hosted).stdout == ""


def test_a_repository_outside_azure_repos_never_gets_the_token(
    gateseal, team, job, azure
):
    consumer, hosted, env = job
    publish(team, "v2")
    elsewhere = env | {"BUILD_REPOSITORY_PROVIDER": "GitHub"}
    refused = offer(gateseal, consumer, elsewhere, code=2)
    assert refused["code"] == "invalid_invocation"
    assert message(refused).startswith("The pipeline's repository is on GitHub,")
    assert azure.requests == []
    assert success(["git", "branch", "--list", BRANCH], hosted).stdout == ""


def test_a_refusal_names_the_permissions_of_the_build_identity(
    gateseal, team, job, azure
):
    consumer, _, env = job
    publish(team, "v2")
    azure.refuse = 403
    refused = offer(gateseal, consumer, env, code=4)
    assert refused["code"] == "pull_request_failed"
    assert message(refused).startswith("Azure Repos did not accept the pull request")
    assert "TF401027" in message(refused)
    assert "Contribute to pull requests" in refused["next_steps"][0]


def test_a_long_description_is_cut_to_what_azure_repos_takes(azure):
    variables = {
        "SYSTEM_COLLECTIONURI": azure.url,
        "SYSTEM_TEAMPROJECTID": "project-id",
        "BUILD_REPOSITORY_ID": "repo-id",
        "GATESEAL_JOB_TOKEN": "job-token",
    }
    change = PullRequest(BRANCH, "main", "Upgrade policy to v2", "x" * 4001)
    assert provider.propose(change, variables) == f"{WEB}/pullrequest/7"
    assert azure.requests[-1][4]["description"] == "x" * 4000
