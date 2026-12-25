"""The commits that gateseal gate checks for each event of a CI provider.

Each event is data: the job's environment, and on GitHub the event's payload
file, go in, and the commits that the gate plans from come out.
"""

import json

import pytest
from gateseal.ci import Change, Merge, Push
from gateseal.ci_providers import PROVIDERS
from gateseal.diagnostics import GatesealError

BASE, BEFORE, HEAD = "b" * 40, "c" * 40, "a" * 40


def github(tmp_path, event, payload, **variables):
    """Return GitHub's environment for event, with payload in its event file."""
    path = tmp_path / "event.json"
    path.write_text(json.dumps(payload))
    environment = {"GITHUB_EVENT_NAME": event, "GITHUB_EVENT_PATH": str(path)}
    return environment | variables


@pytest.mark.parametrize(
    "event,payload,commits",
    [
        ("pull_request", {"pull_request": {"base": {"sha": BASE}}}, Change(BASE, HEAD)),
        ("merge_group", {"merge_group": {"base_sha": BASE}}, Change(BASE, HEAD)),
        ("push", {"before": BEFORE, "after": HEAD}, Push(BEFORE, HEAD)),
        ("schedule", {}, None),
        ("workflow_dispatch", {}, None),
    ],
)
def test_each_github_event_names_its_commits(event, payload, commits, tmp_path):
    environment = github(tmp_path, event, payload, GITHUB_SHA=HEAD)
    assert PROVIDERS["github"].revisions(environment) == commits


@pytest.mark.parametrize(
    "reason,commits",
    [
        ("PullRequest", Merge(HEAD)),
        ("IndividualCI", Push(None, HEAD)),
        ("BatchedCI", Push(None, HEAD)),
        ("Schedule", None),
        ("Manual", None),
    ],
)
def test_each_azure_build_reason_names_its_commits(reason, commits):
    environment = {"BUILD_REASON": reason, "BUILD_SOURCEVERSION": HEAD}
    assert PROVIDERS["azure"].revisions(environment) == commits


def test_a_run_of_every_file_needs_no_event_file():
    environment = {"GITHUB_EVENT_NAME": "workflow_dispatch"}
    assert PROVIDERS["github"].revisions(environment) is None


@pytest.mark.parametrize(
    "event,payload,variables,missing",
    [
        (
            "pull_request",
            {"pull_request": {}},
            {"GITHUB_SHA": HEAD},
            "pull_request.base.sha",
        ),
        ("merge_group", {"merge_group": {"base_sha": BASE}}, {}, "GITHUB_SHA"),
        ("push", {"before": BEFORE, "after": 7}, {}, "after"),
        ("push", [], {}, "before"),
    ],
)
def test_a_missing_value_names_itself_and_the_event(
    event, payload, variables, missing, tmp_path
):
    environment = github(tmp_path, event, payload, **variables)
    with pytest.raises(GatesealError) as failure:
        PROVIDERS["github"].revisions(environment)
    assert failure.value.code == "unsupported_event"
    assert str(failure.value) == (
        f"gateseal gate cannot read {missing} for the {event} event in GitHub Actions."
    )


@pytest.mark.parametrize("content", [None, "{"])
def test_an_event_file_that_cannot_be_read_names_its_variable(content, tmp_path):
    path = tmp_path / "event.json"
    if content is not None:
        path.write_text(content)
    environment = {"GITHUB_EVENT_NAME": "push", "GITHUB_EVENT_PATH": str(path)}
    with pytest.raises(GatesealError) as failure:
        PROVIDERS["github"].revisions(environment)
    assert str(failure.value) == (
        "gateseal gate cannot read the file that GITHUB_EVENT_PATH names for the "
        "push event in GitHub Actions."
    )


def test_a_build_without_its_commit_names_the_variable():
    with pytest.raises(GatesealError) as failure:
        PROVIDERS["azure"].revisions({"BUILD_REASON": "PullRequest"})
    assert str(failure.value) == (
        "gateseal gate cannot read BUILD_SOURCEVERSION for the PullRequest event "
        "in Azure Pipelines."
    )
