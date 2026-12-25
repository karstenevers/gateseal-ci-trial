"""Report which tools of a policy have a newer release: gateseal policy outdated."""

import json

import pytest
from both_commands import BOTH
from conftest import remove_tree
from tool_upstreams import Upstreams, files, offline, write_policy

HOOKS = "https://github.com/pre-commit/pre-commit-hooks/releases/tag"
NOTES = {
    "pre-commit-hooks": f"{HOOKS}/v6.0.0",
    "betterleaks": "https://github.com/betterleaks/betterleaks/releases/tag/v1.10.1",
    "coverage": "https://pypi.org/project/coverage/7.17.3/",
    "tsc": "https://www.npmjs.com/package/typescript/v/7.0.2",
}


@pytest.fixture
def upstreams(tmp_path):
    return Upstreams(tmp_path / "upstream")


@pytest.fixture(params=BOTH)
def gateseal(request, upstreams):
    with offline(request, upstreams) as run:
        yield run


@pytest.fixture
def policy(gateseal, tmp_path):
    folder = tmp_path / "team ü" / "policy"
    write_policy(folder, gateseal)
    return folder


def releases(gateseal, policy):
    """Return the report's code and its entries by tool, once it wrote nothing."""
    before = files(policy)
    result = json.loads(gateseal(policy, "policy", "outdated", "--json"))
    assert files(policy) == before
    assert (result["command"], result["changed"]) == ("policy outdated", [])
    found = [e for e in result["diagnostics"] if e["category"] == "release"]
    return result["code"], {entry["target"]: entry for entry in found}


def test_a_policy_that_reviews_every_newest_release_is_current(gateseal, policy):
    """tsc is current too: its newest release is reviewed, though not the pin."""
    code, found = releases(gateseal, policy)
    assert code == "current"
    assert {tool: entry["release_notes"] for tool, entry in found.items()} == NOTES
    assert {entry["state"] for entry in found.values()} == {"current"}
    assert (found["tsc"]["pin"], found["tsc"]["newest"]) == ("6.0.3", "7.0.2")
    text = gateseal(policy, "policy", "outdated")
    assert text == (
        "Every tool is current. No tool has a newer stable release than the "
        "policy reviews.\n"
    )


def test_the_report_lists_each_tool_that_is_behind(gateseal, upstreams, policy):
    upstreams.tag("pre-commit-hooks", "v6.2.0", "v6.10.0")
    upstreams.package("typescript", "7.1.0")
    code, found = releases(gateseal, policy)
    assert code == "outdated"
    assert found["pre-commit-hooks"] == {
        "severity": "info",
        "category": "release",
        "target": "pre-commit-hooks",
        "state": "behind",
        "pin": "6.0.0",
        "newest": "6.10.0",
        "release_notes": f"{HOOKS}/v6.10.0",
        "message": f"pre-commit-hooks: pin 6.0.0, newest 6.10.0, {HOOKS}/v6.10.0",
    }
    states = {tool: entry["state"] for tool, entry in found.items()}
    assert states == dict.fromkeys(NOTES, "current") | {
        "pre-commit-hooks": "behind",
        "tsc": "behind",
    }
    assert gateseal(policy.parent, "policy", "outdated", "policy") == (
        "Tools with a newer release than the policy reviews: 2 of 4.\n"
        f"pre-commit-hooks: pin 6.0.0, newest 6.10.0, {HOOKS}/v6.10.0\n"
        "tsc: pin 6.0.3, newest 7.1.0, "
        "https://www.npmjs.com/package/typescript/v/7.1.0\n"
        "Next: Read the release notes. To review a release, run gateseal policy "
        "add in the policy directory, such as gateseal policy add pre-commit-hooks "
        "6.10.0.\n"
    )


@pytest.mark.parametrize(
    "tool,publish,newest",
    [
        ("pre-commit-hooks", lambda u: u.tag("pre-commit-hooks", "v7.0.0-rc.1"), None),
        ("pre-commit-hooks", lambda u: u.tag("pre-commit-hooks", "7.0.0"), None),
        ("betterleaks", lambda u: u.betterleaks("1.11.0"), "1.11.0"),
        ("coverage", lambda u: u.coverage("7.18.0", (True, False)), "7.18.0"),
        ("coverage", lambda u: u.coverage("7.18.0", (True, True)), None),
        ("coverage", lambda u: u.coverage("7.18.0", ()), None),
        ("coverage", lambda u: u.coverage("7.18.0b1"), None),
        ("tsc", lambda u: u.package("typescript", "7.1.0-dev.20261217.1"), None),
    ],
    ids=[
        "pre-release tag",
        "tag of another form",
        "newer archive",
        "partly yanked",
        "yanked",
        "no files",
        "PyPI pre-release",
        "npm pre-release",
    ],
)
def test_only_a_stable_release_that_installs_counts(
    gateseal, upstreams, policy, tool, publish, newest
):
    before = releases(gateseal, policy)[1][tool]["newest"]
    publish(upstreams)
    _, found = releases(gateseal, policy)
    state = "behind" if newest else "current"
    assert (found[tool]["newest"], found[tool]["state"]) == (newest or before, state)


@pytest.mark.parametrize("read", ["tags", "download"])
def test_an_unreachable_upstream_fails_as_policy_lock_does(
    gateseal, upstreams, policy, read
):
    if read == "tags":
        remove_tree(upstreams.root / "pre-commit-hooks")
    env = {"UNREACHABLE": "1"} if read == "download" else {}
    output = gateseal(policy, "policy", "outdated", "--json", code=4, env=env)
    refused = json.loads(output)
    assert refused["code"] == "upstream_unavailable"
    [step] = refused["next_steps"]
    assert step.endswith(", then rerun gateseal policy outdated.")


@pytest.mark.parametrize(
    "tool,page",
    [
        ("coverage", "pypi.org/pypi/coverage/json"),
        ("tsc", "registry.npmjs.org/typescript"),
    ],
)
def test_a_tool_that_upstream_no_longer_lists_is_named(
    gateseal, upstreams, policy, tool, page
):
    (upstreams.root / page).unlink()
    refused = json.loads(gateseal(policy, "policy", "outdated", "--json", code=2))
    assert refused["code"] == "upstream_release_missing"
    assert refused["diagnostics"][0]["message"] == (
        f"Upstream lists no stable release of {tool}."
    )
