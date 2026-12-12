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
from collections.abc import Mapping
from pathlib import Path
from urllib.parse import unquote

from gateseal.ci import Merge, Push, Revisions
from gateseal.ci_providers.model import (
    FETCH,
    GENERATED,
    IMAGE,
    SCHEDULE,
    Event,
    GateJob,
    Reader,
    Triggers,
    flow,
    prepare,
    read_event,
    scoped_helper,
    script,
)
from gateseal.diagnostics import COMMAND_START, Annotation
from gateseal.validation import string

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


def pipeline(job: GateJob) -> bytes:
    """Return the pipeline for the Lock's gateseal and policy repository.

    Only a Git policy in Azure Repos over https gets a token, through a
    credential helper scoped to its repository. The job uses that repository
    as a resource, which lets the job's own token read it. A file that the
    team's pipeline includes keeps the job's use of the resource, and the
    team's pipeline declares it.
    """
    env: dict[str, str] = {}
    resources: list[str] = []
    uses: list[str] = []
    policy = job.policy_repository
    if policy is not None and policy.startswith(AZURE_REPOS):
        env |= TOKENS | scoped_helper(policy, CREDENTIAL_HELPER)
        name = resource_name(policy)
        if name is not None:
            resources = [
                "resources:",
                "  repositories:",
                f"    - repository: {RESOURCE}",
                "      type: git",
                f"      name: {json.dumps(name)}",
            ]
            uses = ["    uses:", "      repositories:", f"        - {RESOURCE}"]
    env |= job.pins()
    lines = [
        GENERATED,
        *([] if job.triggers is None else [*_triggers(job.triggers), *resources]),
        "jobs:",
        "  - job: gateseal",
        *_pool(job.runner),
        f"    timeoutInMinutes: {job.timeout_minutes}",
        *uses,
        "    steps:",
        "      - checkout: self",
        "        displayName: Check out the repository with its full history",
        "        clean: true",
        "        fetchDepth: 0",
        "        persistCredentials: false",
        "      - bash: |",
        *script(PREPARE, "          "),
        "        displayName: Set up the locked gateseal and the policy",
        "        env:",
        *(f"          {key}: {value}" for key, value in env.items()),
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
