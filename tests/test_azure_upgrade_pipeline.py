"""The Azure Pipelines file that follows policy releases."""

import json
from pathlib import Path

import pytest
import yaml
from both_commands import BOTH, command
from conftest import PIN, preserved
from gate_files import POLICY, SERVED, gate_file, manifest, policy
from gateseal.ci_providers.azure import UPGRADE_PIPELINE
from gateseal.diagnostics import GatesealError
from gateseal.lock import compile_outputs
from gateseal.manifest import BundledSource, parse_manifest, resolve

EXPECTED = Path(__file__).with_name("expected_azure_upgrade_pipeline.yml")
FOLLOW = "follow_policy = true\n"


def outputs(repository=None, keys=FOLLOW, branch="release/2.x"):
    source = policy(repository) if repository else BundledSource(POLICY.release)
    parsed = parse_manifest(manifest("azure", branch, keys))
    return compile_outputs(resolve(parsed, POLICY), PIN, source)


def pipeline(repository=None, keys=FOLLOW):
    return yaml.safe_load(outputs(repository, keys)[UPGRADE_PIPELINE])


def test_the_pipeline_equals_the_reviewed_file():
    """A change of these bytes makes every following repository run configure."""
    assert outputs(SERVED["azure"])[UPGRADE_PIPELINE] == EXPECTED.read_bytes()


def test_the_pipeline_runs_daily_on_the_default_branch_and_by_hand():
    document = pipeline()
    assert document["trigger"] == "none"
    assert "pr" not in document
    assert document["schedules"] == [
        {
            "cron": "23 5 * * *",
            "displayName": "Daily gateseal upgrade",
            "branches": {"include": ["release/2.x"]},
            "always": True,
        }
    ]


def test_the_job_offers_the_newest_release_with_its_own_token():
    [job] = pipeline()["jobs"]
    checkout, prepare, upgrade = job["steps"]
    assert (checkout["fetchDepth"], checkout["persistCredentials"]) == (1, False)
    assert prepare["bash"].splitlines()[-1] == "gateseal check"
    assert upgrade["script"] == "gateseal upgrade --newest-policy --pull-request"
    assert upgrade["env"] == {"GATESEAL_JOB_TOKEN": "$(System.AccessToken)"}


def test_the_pipeline_says_which_token_pushes_and_what_starts_the_gate():
    text = outputs()[UPGRADE_PIPELINE].decode()
    comment = " ".join(
        line.removeprefix("# ") for line in text.splitlines() if line.startswith("#")
    )
    assert "The job's own token pushes the branch gateseal/upgrade/<branch>" in comment
    assert "The branch policy of the default branch starts the gate." in comment


def test_the_upgrade_reads_a_private_policy_as_the_gate_does():
    """Both pipelines name the policy as a resource and give Git the same token."""
    gate = gate_file("azure", SERVED["azure"])
    document = pipeline(SERVED["azure"])
    [job] = document["jobs"]
    _, prepare, upgrade = job["steps"]
    [gate_job] = gate.document["jobs"]
    assert document["resources"] == gate.document["resources"]
    assert job["uses"] == gate_job["uses"]
    assert prepare["env"] == gate.prepare.env
    helper = {k: v for k, v in gate.prepare.env.items() if "GATESEAL_" not in k}
    assert helper.items() <= upgrade["env"].items()
    assert upgrade["env"]["GATESEAL_POLICY_TOKEN"] == "$(GATESEAL_POLICY_TOKEN)"


def test_the_pool_and_the_time_limit_are_the_gates():
    keys = FOLLOW + 'pool = "team agents"\ntimeout_minutes = 7\n'
    [job] = pipeline(keys=keys)["jobs"]
    assert job["pool"]["name"] == "team agents"
    assert job["timeoutInMinutes"] == 7


def test_a_job_of_the_teams_own_pipeline_cannot_follow():
    with pytest.raises(GatesealError) as refused:
        outputs(keys="standalone = false\n" + FOLLOW, branch=None)
    assert refused.value.code == "invalid_field"
    assert "names no default branch" in str(refused.value)
    assert refused.value.next_step == (
        "Remove standalone = false and set default_branch, or remove follow_policy."
    )


@pytest.fixture(params=BOTH)
def gateseal(request):
    with command(request, {}) as run:
        yield run


def test_opting_in_writes_the_pipeline_and_check_guards_it(gateseal, consumer):
    gateseal(consumer, "configure", "--capability", "hygiene", "--ci", "azure")
    toml = consumer / "gateseal.toml"
    toml.write_text(toml.read_text() + FOLLOW)
    written = gateseal(consumer, "configure")["changed"]
    assert set(written) == {"gateseal.lock", UPGRADE_PIPELINE}
    lock = json.loads((consumer / "gateseal.lock").read_bytes())
    assert UPGRADE_PIPELINE in lock["outputs"]
    assert gateseal(consumer, "configure")["changed"] == []
    assert gateseal(consumer, "check")["code"] == "consistent"
    file = consumer / UPGRADE_PIPELINE
    with preserved(file) as original:
        file.write_bytes(original.replace(b"23 5 * * *", b"23 5 * * 1"))
        edited = gateseal(consumer, "check", code=2)
        assert edited["code"] == "ownership_conflict"
        assert UPGRADE_PIPELINE in json.dumps(edited)
    toml.write_text(toml.read_text().replace(FOLLOW, ""))
    assert UPGRADE_PIPELINE in gateseal(consumer, "configure")["changed"]
    assert not file.exists()
