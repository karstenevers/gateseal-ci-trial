"""The workflow of the policy author's guide, which offers new tool releases."""

import shlex

import yaml
from doc_examples import example
from gateseal.cli import main
from gateseal.python_releases import trusted

WORKFLOW = yaml.safe_load(
    example("author-a-policy.md", "workflow: tool releases", "yaml")
)


def test_the_workflow_runs_weekly_and_by_hand_and_only_reads_with_its_own_token():
    events = WORKFLOW[True]
    assert set(events) == {"schedule", "workflow_dispatch"}
    [schedule] = events["schedule"]
    *_, month, weekday = schedule["cron"].split()
    assert (month, weekday) == ("*", "1")
    assert WORKFLOW["permissions"] == {"contents": "read"}
    assert WORKFLOW["concurrency"]
    [job] = WORKFLOW["jobs"].values()
    assert "permissions" not in job
    assert job["steps"][0]["with"] == {"persist-credentials": False}
    assert job["steps"][-1]["env"] == {
        "GATESEAL_UPGRADE_TOKEN": "${{ secrets.GATESEAL_UPGRADE_TOKEN }}"
    }


def test_gateseal_accepts_the_command_that_the_workflow_runs(capsys):
    """Outside a CI job, a command that parses still needs a job."""
    [job] = WORKFLOW["jobs"].values()
    uvx, option, python, package, *arguments = shlex.split(job["steps"][-1]["run"])
    assert (uvx, option, package) == ("uvx", "--python", "gateseal==VERSION")
    assert trusted(python)
    assert arguments == ["policy", "outdated", "policy", "--pull-request"]
    assert main(arguments) == 2
    assert "needs a job of azure or github" in capsys.readouterr().out
