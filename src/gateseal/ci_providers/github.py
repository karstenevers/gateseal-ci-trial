"""The GitHub Actions workflow that checks the Lock and runs the CI gate.

The workflow is an owned output, so a reviewer reads it in a pull request's
diff and check refuses an edited one. The gate checks the commit GitHub runs
the workflow from, which for a pull request is its merge commit, so the
workflow, the Lock, and the files it checks come from one commit. Its jobs
never change with the selection: the gate runs the ci stage of the native
configuration, so a tool that runs only in CI needs no workflow branch. A new
push to a pull request cancels its older run, while every other run gets a
concurrency group of its own, so it never cancels or waits for another. A
workflow that another workflow calls has neither triggers nor concurrency of
its own: the caller's workflow owns both.
"""

import base64
import http.client
import json
import secrets
import urllib.error
import urllib.request
from collections.abc import Mapping
from pathlib import Path
from urllib.parse import urlencode

from gateseal.ci import Change, Push, Revisions
from gateseal.ci_providers.model import (
    FETCH,
    GENERATED,
    IMAGE,
    SCHEDULE,
    Access,
    Event,
    Follower,
    GateJob,
    PullRequest,
    Reader,
    Triggers,
    flow,
    prepare,
    read_event,
    scoped_helper,
    script,
)
from gateseal.diagnostics import Annotation, GatesealError
from gateseal.validation import mapping, sequence, string

WORKFLOW = ".github/workflows/gateseal.yml"

CHECKOUT = "actions/checkout@34e114876b0b11c390a56381ad16ebd13914f8d5"
"""The checkout pin this repository's own workflows use."""

TEMPORARY = "RUNNER_TEMP"

PREPARE = prepare(TEMPORARY, 'echo "$tools" >> "$GITHUB_PATH"')


def _payload(event: Event, *keys: str) -> str:
    return event.field("GITHUB_EVENT_PATH", *keys)


EVENTS: dict[str, Reader] = {
    "pull_request": lambda event: Change(
        _payload(event, "pull_request", "base", "sha"), event.variable("GITHUB_SHA")
    ),
    "merge_group": lambda event: Change(
        _payload(event, "merge_group", "base_sha"), event.variable("GITHUB_SHA")
    ),
    "push": lambda event: Push(_payload(event, "before"), _payload(event, "after")),
    "schedule": lambda event: None,
    "workflow_dispatch": lambda event: None,
}
"""The commits that the gate checks for each event that starts the workflow.

The head of a pull request is the merge commit that GitHub runs it on.
"""


def revisions(environment: Mapping[str, str]) -> Revisions:
    """Return the commits of the event that runs this job."""
    return read_event("GitHub Actions", "GITHUB_EVENT_NAME", EVENTS, environment)


RUNNING = ("GITHUB_ACTIONS", "true")

RUNNER_KEY = "runs_on"

BRANCH_NOT_DELETED = "${{ !github.event.deleted }}"

CONCURRENCY = [
    "concurrency:",
    "  group: gateseal-${{ github.event_name }}-"
    "${{ github.event.pull_request.number || github.run_id }}",
    "  cancel-in-progress: ${{ github.event_name == 'pull_request' }}",
]

CALLED = [
    "  workflow_call:",
    "    secrets:",
    "      GATESEAL_POLICY_TOKEN:",
    "        required: false",
]
"""The trigger of a workflow that another workflow calls.

A called workflow sees only the secrets its caller passes, so it declares the
policy token, which a caller may leave out.
"""


def runner(value: object) -> tuple[str, ...]:
    """Return the runner labels that the Manifest lists, at least one."""
    field = f"ci.{RUNNER_KEY}"
    labels = tuple(string(label, field) for label in sequence(value, field))
    if not labels:
        raise GatesealError(
            "invalid_field", f"{field} must list at least one runner label."
        )
    return labels


def annotation(note: Annotation) -> str:
    """Return the workflow command that GitHub shows as an annotation.

    A note with a file annotates that file, at its line and column when it
    has them, and one without annotates the run.
    """
    located = (("file", note.file), ("line", note.line), ("col", note.column))
    properties = [
        f"{key}={_escape_property(str(v))}" for key, v in located if v is not None
    ]
    properties.append("title=gateseal")
    return f"::{note.severity} {','.join(properties)}::{_escape_data(note.message)}"


def quote(text: str) -> str:
    """Return text between commands that stop and resume workflow commands.

    The runner takes a line that starts with two colons as a command. The token
    that resumes them is random, so the text cannot hold it.
    """
    token = secrets.token_hex(16)
    return f"::stop-commands::{token}\n{text}\n::{token}::"


def publish_summary(markdown: str, environment: Mapping[str, str]) -> str:
    """Append markdown to the job's step summary file, if the job names one."""
    path = environment.get("GITHUB_STEP_SUMMARY")
    if path:
        with Path(path).open("a", encoding="utf-8") as file:
            file.write(markdown)
    return ""


def _escape_data(text: str) -> str:
    return text.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def _escape_property(text: str) -> str:
    return _escape_data(text).replace(":", "%3A").replace(",", "%2C")


CREDENTIAL_HELPER = (
    '!f() { test "$1" = get && echo username=x-access-token && '
    'echo "password=$GATESEAL_POLICY_TOKEN"; }; f'
)


def _policy_token(job: GateJob) -> dict[str, str]:
    """Return the environment that lets Git read the job's policy repository.

    Only a Git policy on GitHub over https gets a token, through a credential
    helper scoped to its repository.
    """
    policy = job.policy_repository
    if policy is None or not policy.startswith("https://github.com/"):
        return {}
    return {
        "GATESEAL_POLICY_TOKEN": "${{ secrets.GATESEAL_POLICY_TOKEN || github.token }}",
    } | scoped_helper(policy, CREDENTIAL_HELPER)


def _prepared(job: GateJob, full_history: bool) -> list[str]:
    """Return the start of a job's steps: the checkout and the preparation."""
    env = _policy_token(job) | job.pins()
    return [
        f"    runs-on: {flow(job.runner) if job.runner else IMAGE}",
        f"    timeout-minutes: {job.timeout_minutes}",
        "    steps:",
        "      - name: Check out the repository"
        + (" with its full history" if full_history else ""),
        f"        uses: {CHECKOUT}",
        "        with:",
        *(["          fetch-depth: 0"] if full_history else []),
        "          persist-credentials: false",
        "      - name: Set up the locked gateseal and the policy",
        "        shell: bash",
        "        env:",
        *(f"          {key}: {value}" for key, value in env.items()),
        "        run: |",
        *script(PREPARE, "          "),
    ]


def workflow(job: GateJob) -> bytes:
    """Return the workflow for the Lock's gateseal and policy repository."""
    lines = [
        GENERATED,
        "name: gateseal",
        "on:",
        *_events(job.triggers),
        "permissions:",
        "  contents: read",
        *(CONCURRENCY if job.triggers is not None else []),
        "jobs:",
        "  gateseal:",
        "    name: ${{ github.event_name == 'push' && 'gateseal-push' || 'gateseal' }}",
        *_prepared(job, True),
        f"      - name: {FETCH}",
        f"        if: {BRANCH_NOT_DELETED}",
        "        run: gateseal fetch",
        "      - name: Run the gateseal gate",
        "        run: gateseal gate",
    ]
    return ("\n".join(lines) + "\n").encode()


def _events(triggers: Triggers | None) -> list[str]:
    """Return the events that start the workflow.

    GitHub's * stops at a /, so a branch entry's final /* becomes /**, which
    matches every branch below it.
    """
    if triggers is None:
        return CALLED
    branches = (
        branch + "*" if branch.endswith("/*") else branch
        for branch in triggers.branches
    )
    schedule = ["  schedule:", f'    - cron: "{SCHEDULE}"']
    return [
        "  push:",
        f"    branches: {flow((triggers.default_branch, *branches))}",
        "  pull_request:",
        "  merge_group:",
        "  workflow_dispatch:",
        *(schedule if triggers.schedule else []),
    ]


UPGRADE_WORKFLOW = ".github/workflows/gateseal-upgrade.yml"

UPGRADE_TOKEN = "GATESEAL_UPGRADE_TOKEN"

UPGRADE_SCHEDULE = "23 5 * * *"
"""The daily run's time, 05:23 UTC."""

TOKEN_STEP = (
    f"Add an Actions secret named {UPGRADE_TOKEN}: a fine-grained personal access "
    "token with write access to this repository's contents and pull requests."
)

TOKEN_ACCESS = (
    f"Check that the secret {UPGRADE_TOKEN} can write this repository's contents "
    "and pull requests."
)

TIMEOUT = 60  # pytestmut: skip[num.shift] -- any timeout near a minute serves
"""Seconds one request to GitHub may take."""

AUTHOR = (
    "github-actions[bot]",
    "41898282+github-actions[bot]@users.noreply.github.com",
)


def upgrade_workflow(job: GateJob) -> bytes:
    """Return the workflow that offers each new policy release as a pull request.

    The job's own token only reads. A secret pushes the branch and opens the
    pull request, because GitHub starts no workflow for what the job's own
    token pushes or opens, so no gate would check the pull request. One run
    at a time pushes the branch and names its pull request.
    """
    env = _policy_token(job) | {UPGRADE_TOKEN: f"${{{{ secrets.{UPGRADE_TOKEN} }}}}"}
    lines = [
        GENERATED,
        f"# The secret {UPGRADE_TOKEN} pushes the branch and opens the pull request,",
        "# so the pull request starts the gateseal workflow. GitHub starts no",
        "# workflow for a pull request that the job's own token opens.",
        "name: gateseal upgrade",
        "on:",
        "  schedule:",
        f'    - cron: "{UPGRADE_SCHEDULE}"',
        "  workflow_dispatch:",
        "permissions:",
        "  contents: read",
        "concurrency: gateseal-upgrade",
        "jobs:",
        "  upgrade:",
        *_prepared(job, False),
        "      - name: Offer a newer policy release as a pull request",
        "        env:",
        *(f"          {key}: {value}" for key, value in env.items()),
        "        run: gateseal upgrade --newest-policy --pull-request",
    ]
    return ("\n".join(lines) + "\n").encode()


def access(environment: Mapping[str, str]) -> Access:
    """Return how the job pushes to its repository with the upgrade token.

    Git sends the token as a header to the repository's URL alone, as the
    checkout action does, so no command line or remote URL holds it.
    """
    token = environment.get(UPGRADE_TOKEN)
    if not token:
        raise GatesealError(
            "missing_token",
            f"The job has no {UPGRADE_TOKEN}, which pushes the branch and opens "
            "the pull request.",
            4,
            TOKEN_STEP,
        )
    if environment["GITHUB_REF_TYPE"] != "branch":
        raise GatesealError(
            "invalid_invocation",
            "The job runs on a tag, and a pull request needs a branch to change.",
            next_step="Start the workflow on a branch.",
        )
    url = f"{environment['GITHUB_SERVER_URL']}/{environment['GITHUB_REPOSITORY']}.git"
    basic = base64.b64encode(f"x-access-token:{token}".encode()).decode()
    header = {f"http.{url}.extraheader": f"AUTHORIZATION: basic {basic}"}
    return Access(url, header, AUTHOR, environment["GITHUB_REF_NAME"], TOKEN_ACCESS)


def _request(
    method: str, path: str, environment: Mapping[str, str], body: object = None
) -> object:
    """Return GitHub's JSON answer to one request about the job's pull requests."""
    url = f"{environment['GITHUB_API_URL']}/repos/{environment['GITHUB_REPOSITORY']}"
    request = urllib.request.Request(
        f"{url}/pulls{path}",
        None if body is None else json.dumps(body).encode(),
        {
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {environment[UPGRADE_TOKEN]}",
            "X-GitHub-Api-Version": "2022-11-28",
        },
        method=method,
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            return json.loads(response.read())
    except urllib.error.HTTPError as exc:
        detail = f"{exc.code} {exc.read().decode('utf-8', 'replace')}"
    except (OSError, http.client.HTTPException, ValueError) as exc:
        detail = str(exc)
    raise GatesealError(
        "pull_request_failed",
        f"GitHub did not accept the pull request: {detail}",
        4,
        TOKEN_ACCESS,
    )


def propose(change: PullRequest, environment: Mapping[str, str]) -> str:
    """Open change as a pull request, or update the open one of its branch."""
    head = f"{environment['GITHUB_REPOSITORY_OWNER']}:{change.branch}"
    query = urlencode({"state": "open", "head": head, "base": change.base})
    text = {"title": change.title, "body": change.body}
    found = sequence(_request("GET", f"?{query}", environment), "pull requests")
    if found:
        number = mapping(found[0], "pull request")["number"]
        answer = _request("PATCH", f"/{number}", environment, text)
    else:
        target = {"head": change.branch, "base": change.base}
        answer = _request("POST", "", environment, text | target)
    return string(mapping(answer, "pull request")["html_url"], "html_url")


FOLLOWER = Follower(UPGRADE_WORKFLOW, upgrade_workflow, access, propose)
