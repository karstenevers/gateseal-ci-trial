"""Offer a policy release as a pull request, as the GitHub Actions job does.

gateseal runs with a job's variables. Its repository is a local repository,
and a local server answers for GitHub's pull requests.
"""

import base64
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from both_commands import BOTH, command
from installation import clone, success
from team_policy import URL, git, publish

BRANCH = "gateseal/upgrade/main"
PULL = "https://github.example/team/app/pull/7"


class GitHub:
    """A server that keeps the pull requests of one repository.

    requests holds each request: its method, path, token and JSON body.
    refuse makes every answer that status.
    """

    def __init__(self):
        self.requests = []
        self.open = []
        self.refuse = None
        hub = self

        class Handler(BaseHTTPRequestHandler):
            def answer(self):
                size = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(size)) if size else None
                token = self.headers["Authorization"]
                hub.requests.append((self.command, self.path, token, body))
                status, reply = hub.reply(self.command, body)
                self.send_response(status)
                self.end_headers()
                self.wfile.write(json.dumps(reply).encode())

            do_GET = do_POST = do_PATCH = answer

            def log_message(self, *arguments):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def reply(self, method, body):
        if self.refuse:
            return self.refuse, {"message": "Resource not accessible"}
        if method == "GET":
            return 200, self.open
        if method == "POST":
            self.open = [{"number": 7, **body}]
        else:
            self.open[0] |= body
        return 200, {"html_url": PULL}


@pytest.fixture
def github():
    hub = GitHub()
    yield hub
    hub.server.shutdown()


@pytest.fixture
def team(tmp_path):
    origin = tmp_path / "gateseal-policy"
    origin.mkdir()
    git(origin, "init", "--initial-branch=main")
    publish(origin, "v1")
    return origin


@pytest.fixture(params=BOTH)
def gateseal(request, team):
    with command(request, {f"url.{team.as_uri()}.insteadOf": URL}) as run:
        yield run


@pytest.fixture
def job(gateseal, github, tmp_path):
    """A repository on v1, its server's repository, and the job's variables."""
    hosted = tmp_path / "server" / "team" / "app.git"
    consumer = clone(hosted, tmp_path / "consumer")
    env = {
        "GITHUB_ACTIONS": "true",
        "GITHUB_API_URL": github.url,
        "GITHUB_SERVER_URL": (tmp_path / "server").as_uri(),
        "GITHUB_REPOSITORY": "team/app",
        "GITHUB_REPOSITORY_OWNER": "team",
        "GITHUB_REF_NAME": "main",
        "GITHUB_REF_TYPE": "branch",
        "GATESEAL_UPGRADE_TOKEN": "upgrade-secret",
    }
    flags = ["--policy", URL, "--policy-path", "policy", "--policy-tag", "v1"]
    gateseal(consumer, "configure", "--capability", "hygiene", *flags)
    success(["git", "add", "-A"], consumer)
    success(["git", "commit", "-m", "Adopt the team policy"], consumer)
    return consumer, hosted, env


def offer(gateseal, consumer, env, code=0):
    """Run the job's command on a fresh checkout of main."""
    success(["git", "checkout", "--force", "main"], consumer)
    arguments = ["upgrade", "--newest-policy", "--pull-request"]
    return gateseal(consumer, *arguments, code=code, env=env)


def message(result):
    return result["diagnostics"][0]["message"]


def branch(hosted):
    """Return the commits of the offered branch, newest first."""
    return git(hosted, "log", "--format=%H", BRANCH, "--").split()


def test_a_newer_release_becomes_one_pull_request_that_later_runs_update(
    gateseal, team, job, github
):
    consumer, hosted, env = job
    assert offer(gateseal, consumer, env)["changed"] == []
    assert github.requests == []
    publish(team, "v2")
    base = git(consumer, "rev-parse", "main")
    (consumer / "staged.txt").write_text("staged by an earlier step\n")
    success(["git", "add", "staged.txt"], consumer)
    trace = consumer.parent / "trace"
    traced = {"GIT_TRACE2_EVENT": str(trace), "GIT_TRACE2_CONFIG_PARAMS": "http.*"}
    arguments = ["upgrade", "--newest-policy", "--pull-request"]
    result = gateseal(consumer, *arguments, env=env | traced)
    header = f"http.{hosted.as_uri()}.extraheader"
    secret = base64.b64encode(b"x-access-token:upgrade-secret").decode()
    pushes = [
        event
        for event in map(json.loads, trace.read_text().splitlines())
        if event.get("param") == header
    ]
    assert pushes and {event["value"] for event in pushes} == {
        f"AUTHORIZATION: basic {secret}"
    }
    assert message(result) == f"Upgraded the tracked files in pull request {PULL}."
    assert result["next_steps"] == ["Review the pull request, then merge it."]
    assert branch(hosted)[1:] == [base]
    changed = git(hosted, "show", "--format=", "--name-only", BRANCH).split()
    assert changed == ["gateseal.lock", "gateseal.toml"]
    assert git(hosted, "log", "-1", "--format=%an %s", BRANCH) == (
        "github-actions[bot] Upgrade policy to v2"
    )
    listed, opened = github.requests
    assert listed[:2] == (
        "GET",
        "/repos/team/app/pulls?state=open&head=team%3Agateseal%2Fupgrade%2Fmain"
        "&base=main",
    )
    assert opened[:3] == ("POST", "/repos/team/app/pulls", "Bearer upgrade-secret")
    assert opened[3]["title"] == "Upgrade policy to v2"
    assert (opened[3]["head"], opened[3]["base"]) == (BRANCH, "main")
    assert "policy v1 at " in opened[3]["body"]

    first = branch(hosted)
    offer(gateseal, consumer, env)
    assert branch(hosted) == first
    assert [request[:2] for request in github.requests[2:]] == [
        listed[:2],
        ("PATCH", "/repos/team/app/pulls/7"),
    ]

    publish(team, "v3")
    offer(gateseal, consumer, env)
    assert branch(hosted)[1:] == [base]
    assert git(hosted, "log", "-1", "--format=%s", BRANCH) == "Upgrade policy to v3"
    assert github.open == [github.open[0]]
    assert github.open[0]["title"] == "Upgrade policy to v3"


def test_a_job_without_the_token_names_the_secret_before_a_release_needs_it(
    gateseal, job, github
):
    consumer, hosted, env = job
    del env["GATESEAL_UPGRADE_TOKEN"]
    refused = offer(gateseal, consumer, env, code=4)
    assert refused["code"] == "missing_token"
    assert "secret named GATESEAL_UPGRADE_TOKEN" in refused["next_steps"][0]
    assert github.requests == []
    assert success(["git", "branch", "--list", BRANCH], hosted).stdout == ""


def test_a_job_on_a_tag_asks_for_a_branch_before_it_pushes(gateseal, job, github):
    consumer, hosted, env = job
    on_tag = env | {"GITHUB_REF_TYPE": "tag"}
    refused = offer(gateseal, consumer, on_tag, code=2)
    assert refused["code"] == "invalid_invocation"
    assert refused["next_steps"] == ["Start the workflow on a branch."]
    assert github.requests == []
    assert success(["git", "branch", "--list", BRANCH], hosted).stdout == ""


def test_a_reformatted_lock_alone_is_no_release_to_offer(gateseal, job, github):
    consumer, hosted, env = job
    lock = consumer / "gateseal.lock"
    lock.write_text(json.dumps(json.loads(lock.read_bytes())) + "\n")
    success(["git", "commit", "-am", "Reformat the Lock"], consumer)
    assert offer(gateseal, consumer, env)["changed"] == ["gateseal.lock"]
    assert github.requests == []
    assert success(["git", "branch", "--list", BRANCH], hosted).stdout == ""


def test_a_push_that_the_repository_refuses_names_the_tokens_access(
    gateseal, team, job, github
):
    consumer, _, env = job
    publish(team, "v2")
    refused = offer(gateseal, consumer, env | {"GITHUB_REPOSITORY": "team/gone"}, 4)
    assert refused["code"] == "tool_failed"
    assert "GATESEAL_UPGRADE_TOKEN can write" in refused["next_steps"][0]
    assert github.requests == []


def test_a_token_that_github_refuses_names_its_access(gateseal, team, job, github):
    consumer, _, env = job
    publish(team, "v2")
    github.refuse = 403
    refused = offer(gateseal, consumer, env, code=4)
    assert refused["code"] == "pull_request_failed"
    assert "403" in message(refused)
    assert "Resource not accessible" in message(refused)
    assert "GATESEAL_UPGRADE_TOKEN" in refused["next_steps"][0]


def test_a_pull_request_needs_the_newest_policy_and_a_job_that_can_open_one(
    gateseal, team, job, github
):
    consumer, _, env = job
    publish(team, "v2")
    before = (consumer / "gateseal.lock").read_bytes()
    newest = ["upgrade", "--newest-policy", "--pull-request"]
    named = ["upgrade", "--policy-tag", "v2", "--pull-request"]
    outside = ({"GITHUB_ACTIONS": "false"}, {"GITHUB_ACTIONS": "", "TF_BUILD": "True"})
    for arguments, variables in ((named, {}), *((newest, other) for other in outside)):
        refused = gateseal(consumer, *arguments, code=2, env=env | variables)
        assert refused["code"] == "invalid_invocation"
        assert message(refused).endswith("needs --newest-policy and a job of github.")
    assert (consumer / "gateseal.lock").read_bytes() == before
    assert github.requests == []
