"""The GitHub Actions workflow that follows policy releases, and its opt-in key."""

import json
from pathlib import Path

import pytest
import yaml
from both_commands import BOTH, command
from conftest import PIN, preserved
from gate_files import POLICY, SERVED, gate_file, manifest, policy
from gateseal.ci_providers import PROVIDERS
from gateseal.ci_providers.github import CHECKOUT, UPGRADE_WORKFLOW
from gateseal.diagnostics import GatesealError
from gateseal.lock import CI_FILES, compile_outputs
from gateseal.manifest import BundledSource, parse_manifest, resolve

EXPECTED = Path(__file__).with_name("expected_github_upgrade_workflow.yml")
FOLLOW = "follow_policy = true\n"


def outputs(repository=None, keys=FOLLOW):
    source = policy(repository) if repository else BundledSource(POLICY.release)
    parsed = parse_manifest(manifest("github", keys=keys))
    return compile_outputs(resolve(parsed, POLICY), PIN, source)


def test_the_workflow_equals_the_reviewed_file():
    """A change of these bytes makes every following repository run configure."""
    assert outputs(SERVED["github"])[UPGRADE_WORKFLOW] == EXPECTED.read_bytes()


def test_the_workflow_runs_daily_and_by_hand_and_only_reads_with_its_own_token():
    document = yaml.safe_load(outputs()[UPGRADE_WORKFLOW])
    events = document[True]
    assert set(events) == {"schedule", "workflow_dispatch"}
    assert events["schedule"] == [{"cron": "23 5 * * *"}]
    assert document["permissions"] == {"contents": "read"}
    assert document["concurrency"] == "gateseal-upgrade"
    checkout, prepare, upgrade = document["jobs"]["upgrade"]["steps"]
    assert checkout["uses"] == CHECKOUT
    assert checkout["with"] == {"persist-credentials": False}
    assert prepare["run"].splitlines()[-1] == "gateseal check"
    assert upgrade["run"] == "gateseal upgrade --newest-policy --pull-request"
    assert upgrade["env"] == {
        "GATESEAL_UPGRADE_TOKEN": "${{ secrets.GATESEAL_UPGRADE_TOKEN }}"
    }


def test_the_workflow_says_which_token_starts_the_gate():
    text = outputs()[UPGRADE_WORKFLOW].decode()
    comment = " ".join(
        line.removeprefix("# ") for line in text.splitlines() if line.startswith("#")
    )
    assert "The secret GATESEAL_UPGRADE_TOKEN pushes the branch and opens" in comment
    assert "so the pull request starts the gateseal workflow" in comment


def test_the_upgrade_reads_a_private_policy_with_the_gates_token():
    """Both jobs give Git the same token, scoped to the policy repository."""
    gate = gate_file("github", SERVED["github"]).prepare.env
    document = yaml.safe_load(outputs(SERVED["github"])[UPGRADE_WORKFLOW])
    _, prepare, upgrade = document["jobs"]["upgrade"]["steps"]
    token = {key: value for key, value in gate.items() if "GATESEAL_" not in key}
    token["GATESEAL_POLICY_TOKEN"] = gate["GATESEAL_POLICY_TOKEN"]
    assert token["GATESEAL_POLICY_TOKEN"].startswith("${{ secrets.")
    assert prepare["env"] == gate
    assert token.items() <= upgrade["env"].items()
    assert f"credential.{SERVED['github']}.helper" in token.values()


def test_the_runner_and_the_time_limit_are_the_gates():
    keys = FOLLOW + 'runs_on = ["self-hosted", "linux"]\ntimeout_minutes = 7\n'
    job = yaml.safe_load(outputs(keys=keys)[UPGRADE_WORKFLOW])["jobs"]["upgrade"]
    assert (job["runs-on"], job["timeout-minutes"]) == (["self-hosted", "linux"], 7)


@pytest.mark.parametrize("keys", ["", "follow_policy = false\n"])
def test_a_repository_that_does_not_follow_gets_no_workflow(keys):
    assert UPGRADE_WORKFLOW not in outputs(keys=keys)
    assert UPGRADE_WORKFLOW in CI_FILES


def test_a_job_of_the_teams_own_workflow_can_follow_too():
    parsed = parse_manifest(manifest("github", None, "standalone = false\n" + FOLLOW))
    found = compile_outputs(resolve(parsed, POLICY), PIN, BundledSource(POLICY.release))
    assert {PROVIDERS["github"].path, UPGRADE_WORKFLOW} <= set(found)


def test_follow_policy_is_true_or_false():
    with pytest.raises(GatesealError) as refused:
        parse_manifest(manifest("github", keys='follow_policy = "daily"\n'))
    assert str(refused.value) == "ci.follow_policy must be true or false."


@pytest.fixture(params=BOTH)
def gateseal(request):
    with command(request, {}) as run:
        yield run


def test_opting_in_writes_the_workflow_and_check_guards_it(gateseal, consumer):
    gateseal(consumer, "configure", "--capability", "hygiene", "--ci", "github")
    toml = consumer / "gateseal.toml"
    toml.write_text(toml.read_text() + FOLLOW)
    written = gateseal(consumer, "configure")["changed"]
    assert set(written) == {"gateseal.lock", UPGRADE_WORKFLOW}
    lock = json.loads((consumer / "gateseal.lock").read_bytes())
    assert UPGRADE_WORKFLOW in lock["outputs"]
    assert gateseal(consumer, "configure")["changed"] == []
    assert gateseal(consumer, "check")["code"] == "consistent"
    workflow = consumer / UPGRADE_WORKFLOW
    with preserved(workflow) as original:
        workflow.write_bytes(original.replace(b"23 5 * * *", b"23 5 * * 1"))
        edited = gateseal(consumer, "check", code=2)
        assert edited["code"] == "ownership_conflict"
        assert UPGRADE_WORKFLOW in json.dumps(edited)
    toml.write_text(toml.read_text().replace(FOLLOW, ""))
    assert UPGRADE_WORKFLOW in gateseal(consumer, "configure")["changed"]
    assert not workflow.exists()
