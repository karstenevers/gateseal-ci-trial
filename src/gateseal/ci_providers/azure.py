"""The Azure Pipelines file that checks the Lock and runs the CI gate.

The file is an owned output, as the GitHub workflow is. A branch's build
validation policy starts the build of a pull request, on the merge commit that
Azure Repos makes for it, so the file, the Lock, and the files the gate checks
come from one commit. Azure Pipelines names neither the target's commit nor
the commit a push replaced: the gate reads the first from the merge commit, and
a push checks every file and scans every commit reachable from it.

A job's own token reads a second repository only when the job names that
repository as a resource it uses, so the file names an Azure Repos policy.
A file that the team's own pipeline includes holds only the job, since the
team's pipeline owns the triggers and an included file declares no resources.
"""

import json
import re
import urllib.request
from collections.abc import Mapping
from pathlib import Path
from urllib.parse import unquote, urlencode

from gateseal.ci import Merge, Push, Revisions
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
    send,
)
from gateseal.diagnostics import COMMAND_START, Annotation, GatesealError
from gateseal.validation import mapping, sequence, string

PIPELINE = "azure-pipelines-gateseal.yml"

AZURE_REPOS = "https://dev.azure.com/"

TEMPORARY = "AGENT_TEMPDIRECTORY"

PREPARE = prepare(TEMPORARY, 'echo "##vso[task.prependpath]$tools"')


def _source(event: Event) -> str:
    return event.variable("BUILD_SOURCEVERSION")


EVENTS: dict[str, Reader] = {
    "PullRequest": lambda event: Merge(_source(event)),
    "IndividualCI": lambda event: Push(None, _source(event)),
    "BatchedCI": lambda event: Push(None, _source(event)),
    "Schedule": lambda event: None,
    "Manual": lambda event: None,
}
"""The commits that the gate checks for each reason that starts a build."""


def revisions(environment: Mapping[str, str]) -> Revisions:
    """Return the commits of the build reason that runs this job."""
    return read_event("Azure Pipelines", "BUILD_REASON", EVENTS, environment)


RUNNING = ("TF_BUILD", "True")

RUNNER_KEY = "pool"

DEMANDS = ["Agent.OS -equals Linux"]
"""What a self-hosted agent in a mixed pool must offer to run the job.

A demand cannot name more than one architecture, so the first step of the job
checks the architecture and names the supported machines.
"""


def runner(value: object) -> tuple[str, ...]:
    """Return the self-hosted agent pool that the Manifest names."""
    return (string(value, f"ci.{RUNNER_KEY}"),)


def annotation(note: Annotation) -> str:
    """Return the logging command that Azure Pipelines shows as an issue.

    A note with a file names that file, at its line and column when it has
    them, and one without is an issue of the run.
    """
    located = (
        ("sourcepath", note.file),
        ("linenumber", note.line),
        ("columnnumber", note.column),
    )
    properties = [f"type={note.severity}"]
    properties += [
        f"{key}={_escape_property(str(v))}" for key, v in located if v is not None
    ]
    return f"##vso[task.logissue {';'.join(properties)}]{_escape_data(note.message)}"


def quote(text: str) -> str:
    """Return text with a space in the start of each logging or formatting
    command, which the agent finds anywhere in a line."""
    return COMMAND_START.sub(r"\1 [", text)


def publish_summary(markdown: str, environment: Mapping[str, str]) -> str:
    """Write markdown to the agent's temporary directory, and return the command
    that uploads it as a summary of the run, or "" when the agent names none."""
    directory = environment.get(TEMPORARY)
    if not directory:
        return ""
    path = Path(directory) / "gateseal-summary.md"
    path.write_text(markdown, encoding="utf-8")
    return f"##vso[task.uploadsummary]{_escape_data(str(path))}"


def _escape_data(text: str) -> str:
    return text.replace("%", "%AZP25").replace("\r", "%0D").replace("\n", "%0A")


def _escape_property(text: str) -> str:
    return _escape_data(text).replace(";", "%3B").replace("]", "%5D")


TOKENS = {
    "GATESEAL_POLICY_TOKEN": "$(GATESEAL_POLICY_TOKEN)",
    "GATESEAL_JOB_TOKEN": "$(System.AccessToken)",
}
"""The policy token a pipeline sets as a secret variable, and the job's own.

Azure Pipelines leaves the reference to a variable that no one set as it is,
so the helper takes a value that still starts with a dollar sign and a
parenthesis as no token.
"""

CREDENTIAL_HELPER = (
    '!f() { test "$1" = get || return 0; token=$GATESEAL_POLICY_TOKEN; '
    'case "$token" in ""|[$]"("*) token=$GATESEAL_JOB_TOKEN ;; esac; '
    'echo username=x-access-token; echo "password=$token"; }; f'
)


RESOURCE = "gateseal_policy"
"""The pipeline's own name for the policy repository.

The resource names no ref. Azure Pipelines then resolves it to the default
branch of the repository, whatever that branch is called, and the job's token
reads every ref of the repository, the policy release's commit included.
"""


def resource_name(policy: str) -> str | None:
    """Return the name that a repository resource gives a policy URL, or None.

    The name is PROJECT/REPOSITORY of
    https://dev.azure.com/ORGANIZATION/PROJECT/_git/REPOSITORY, without percent
    escapes. Azure Pipelines looks for it in the organization of the pipeline,
    whatever the URL's organization is, and a run whose resource it cannot find
    does not start. None for a URL of any other shape, which has no such name.
    """
    parts = [unquote(part) for part in policy.removeprefix(AZURE_REPOS).split("/")]
    if len(parts) != 4 or parts[2] != "_git" or any("/" in part for part in parts):
        return None
    return f"{parts[1]}/{parts[3]}"


def _policy_access(job: GateJob) -> tuple[dict[str, str], list[str], list[str]]:
    """Return the environment, resources and uses that let Git read the policy.

    Only a Git policy in Azure Repos over https gets a token, through a
    credential helper scoped to its repository. The job uses that repository
    as a resource, which lets the job's own token read it.
    """
    policy = job.policy_repository
    if policy is None or not policy.startswith(AZURE_REPOS):
        return {}, [], []
    env = TOKENS | scoped_helper(policy, CREDENTIAL_HELPER)
    name = resource_name(policy)
    if name is None:
        return env, [], []
    resources = [
        "resources:",
        "  repositories:",
        f"    - repository: {RESOURCE}",
        "      type: git",
        f"      name: {json.dumps(name)}",
    ]
    uses = ["    uses:", "      repositories:", f"        - {RESOURCE}"]
    return env, resources, uses


def _prepared_job(job: GateJob, name: str, full_history: bool) -> list[str]:
    """Return a job up to its own steps: the checkout and the preparation."""
    env, _, uses = _policy_access(job)
    return [
        "jobs:",
        f"  - job: {name}",
        *_pool(job.runner),
        f"    timeoutInMinutes: {job.timeout_minutes}",
        *uses,
        "    steps:",
        "      - checkout: self",
        "        displayName: Check out the repository"
        + (" with its full history" if full_history else ""),
        "        clean: true",
        f"        fetchDepth: {0 if full_history else 1}",
        "        persistCredentials: false",
        "      - bash: |",
        *script(PREPARE, "          "),
        "        displayName: Set up the locked gateseal and the policy",
        "        env:",
        *(f"          {key}: {value}" for key, value in (env | job.pins()).items()),
    ]


def pipeline(job: GateJob) -> bytes:
    """Return the pipeline for the Lock's gateseal and policy repository.

    A file that the team's pipeline includes keeps the job's use of the policy
    resource, and the team's pipeline declares it.
    """
    _, resources, _ = _policy_access(job)
    lines = [
        GENERATED,
        *([] if job.triggers is None else [*_triggers(job.triggers), *resources]),
        *_prepared_job(job, "gateseal", True),
        "      - script: gateseal fetch",
        f"        displayName: {FETCH}",
        "      - script: gateseal gate",
        "        displayName: Run the gateseal gate",
    ]
    return ("\n".join(lines) + "\n").encode()


def _triggers(triggers: Triggers) -> list[str]:
    """Return the push trigger and, when the Manifest asks, the weekly run.

    The weekly run checks the default branch only, since Azure Pipelines
    starts one scheduled run for each branch its filter matches.
    """
    default = flow([triggers.default_branch])
    schedule = [
        "schedules:",
        f'  - cron: "{SCHEDULE}"',
        "    displayName: Weekly gateseal gate",
        "    branches:",
        f"      include: {default}",
        "    always: true",
    ]
    return [
        "trigger:",
        "  batch: false",
        "  branches:",
        f"    include: {flow((triggers.default_branch, *triggers.branches))}",
        *(schedule if triggers.schedule else []),
    ]


def _pool(runner: tuple[str, ...]) -> list[str]:
    """Return the hosted image, or the team's pool with the demands of the job."""
    if not runner:
        return ["    pool:", f"      vmImage: {IMAGE}"]
    [name] = runner
    return [
        "    pool:",
        f"      name: {json.dumps(name)}",
        "      demands:",
        *(f"        - {demand}" for demand in DEMANDS),
    ]


UPGRADE_PIPELINE = "azure-pipelines-gateseal-upgrade.yml"

UPGRADE_SCHEDULE = "23 5 * * *"
"""The daily run's time, 05:23 UTC."""

JOB_TOKEN = "GATESEAL_JOB_TOKEN"

PERMISSIONS = (
    "Allow Contribute, Create branch and Contribute to pull requests on this "
    "repository for the build identity PROJECT Build Service (ORGANIZATION), and "
    "limit the job authorization scope to the project."
)

AUTHOR = ("Azure Pipelines", "azure-pipelines@noreply.invalid")
"""The name and email address of the upgrade's commits.

They stay the same for every run, scheduled or manual, so a run that finds
the same release makes the same commit.
"""

BRANCHES = "refs/heads/"

DESCRIPTION = 4000
"""The most characters that Azure Repos takes in a pull request's description."""


def upgrade_pipeline(job: GateJob) -> bytes:
    """Return the pipeline that offers each new policy release as a pull request.

    The job's own token pushes the branch and opens the pull request, and the
    branch policy of the default branch starts the gate on it. The pipeline
    runs on its own, so it needs the default branch of the Manifest.
    """
    if job.triggers is None:
        raise GatesealError(
            "invalid_field",
            "ci.follow_policy on Azure Pipelines adds a pipeline of its own, "
            "which runs on ci.default_branch, but with standalone = false the "
            "Manifest names no default branch.",
            next_step="Remove standalone = false and set default_branch, or "
            "remove follow_policy.",
        )
    env, resources, _ = _policy_access(job)
    lines = [
        GENERATED,
        "# The job's own token pushes the branch gateseal/upgrade/<branch> and",
        "# opens the pull request. The branch policy of the default branch starts",
        "# the gate.",
        "trigger: none",
        "schedules:",
        f'  - cron: "{UPGRADE_SCHEDULE}"',
        "    displayName: Daily gateseal upgrade",
        "    branches:",
        f"      include: {flow([job.triggers.default_branch])}",
        "    always: true",
        *resources,
        *_prepared_job(job, "upgrade", False),
        "      - script: gateseal upgrade --newest-policy --pull-request",
        "        displayName: Offer a newer policy release as a pull request",
        "        env:",
        *(
            f"          {key}: {value}"
            for key, value in (env | {JOB_TOKEN: TOKENS[JOB_TOKEN]}).items()
        ),
    ]
    return ("\n".join(lines) + "\n").encode()


def _repository_url(environment: Mapping[str, str]) -> str:
    """Return the URL of the job's repository without the user name in it."""
    return re.sub(r"//[^/@]*@", "//", environment["BUILD_REPOSITORY_URI"])


def access(environment: Mapping[str, str]) -> Access:
    """Return how the job pushes to its repository with its own token.

    Git sends the token as a header to the repository's URL alone, as the
    checkout step does, so no command line or remote URL holds it.
    """
    token = environment.get(JOB_TOKEN)
    if not token:
        raise GatesealError(
            "missing_token",
            f"The job has no {JOB_TOKEN}, which pushes the branch and opens the "
            "pull request.",
            4,
            f"Add {JOB_TOKEN}: $(System.AccessToken) to the env of the step.",
        )
    branch = environment["BUILD_SOURCEBRANCH"]
    if not branch.startswith(BRANCHES):
        raise GatesealError(
            "invalid_invocation",
            f"The job runs on {branch}, and a pull request needs a branch to change.",
            next_step="Run the pipeline on a branch.",
        )
    host = environment["BUILD_REPOSITORY_PROVIDER"]
    if host != "TfsGit":
        raise GatesealError(
            "invalid_invocation",
            f"The pipeline's repository is on {host}, and the job opens pull "
            "requests in Azure Repos only.",
            next_step="Remove follow_policy, or move the repository to Azure Repos.",
        )
    url = _repository_url(environment)
    header = {f"http.{url}.extraheader": f"AUTHORIZATION: bearer {token}"}
    return Access(url, header, AUTHOR, branch.removeprefix(BRANCHES), PERMISSIONS)


def _request(
    method: str, query: str, environment: Mapping[str, str], body: object = None
) -> object:
    """Return Azure Repos' JSON answer to one request about pull requests."""
    url = (
        f"{environment['SYSTEM_COLLECTIONURI']}{environment['SYSTEM_TEAMPROJECTID']}"
        f"/_apis/git/repositories/{environment['BUILD_REPOSITORY_ID']}/pullrequests"
    )
    request = urllib.request.Request(
        f"{url}{query}",
        None if body is None else json.dumps(body).encode(),
        {
            "Authorization": f"Bearer {environment[JOB_TOKEN]}",
            "Content-Type": "application/json",
        },
        method=method,
    )
    return send(request, "Azure Repos", PERMISSIONS)


def propose(change: PullRequest, environment: Mapping[str, str]) -> str:
    """Open change as a pull request, or update the open one of its branch."""
    source = f"{BRANCHES}{change.branch}"
    target = f"{BRANCHES}{change.base}"
    text = {"title": change.title, "description": change.body[:DESCRIPTION]}
    search = {
        "searchCriteria.sourceRefName": source,
        "searchCriteria.targetRefName": target,
        "searchCriteria.sourceRepositoryId": environment["BUILD_REPOSITORY_ID"],
        "api-version": "7.1",
    }
    listed = mapping(_request("GET", f"?{urlencode(search)}", environment), "list")
    found = sequence(listed["value"], "pull requests")
    if found:
        number = mapping(found[0], "pull request")["pullRequestId"]
        answer = _request("PATCH", f"/{number}?api-version=7.1", environment, text)
    else:
        target_refs = {"sourceRefName": source, "targetRefName": target}
        answer = _request("POST", "?api-version=7.1", environment, text | target_refs)
    opened = mapping(answer, "pull request")
    web = string(mapping(opened["repository"], "repository")["webUrl"], "webUrl")
    return f"{web}/pullrequest/{opened['pullRequestId']}"


FOLLOWER = Follower(UPGRADE_PIPELINE, upgrade_pipeline, access, propose)
