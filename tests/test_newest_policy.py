"""Move a repository to the newest release of its Git policy.

The policy repository holds the releases v1, v2 and v10 and tags that are no
release of that series, so v10 is the newest one in version order.
"""

import contextlib
import io

import pytest
from both_commands import BOTH, command
from conftest import TRACKED, with_git_config
from gateseal import sources
from gateseal.cli import main
from installation import clone
from team_policy import URL, git, publish


def older_hooks(data):
    toml = data / "policy.toml"
    toml.write_text(toml.read_text().replace('pin = "6.0.0"', 'pin = "5.0.0"'))


@pytest.fixture(scope="module")
def team(tmp_path_factory):
    origin = tmp_path_factory.mktemp("newest policy") / "gateseal-policy"
    origin.mkdir()
    git(origin, "init", "--initial-branch=main")
    publish(origin, "v1", older_hooks)
    publish(origin, "v2", older_hooks, annotated=False)
    newest = publish(origin, "v10")
    for other in ("v11-rc1", "docs-12", "latest"):
        git(origin, "tag", other)
    return origin, newest


@pytest.fixture(params=BOTH)
def gateseal(request, team):
    with command(request, {f"url.{team[0].as_uri()}.insteadOf": URL}) as run:
        yield run


def consumer_at(gateseal, root, tag):
    consumer = clone(root / "origin", root / "consumer")
    flags = ["--policy", URL, "--policy-path", "policy", "--policy-tag", tag]
    gateseal(consumer, "configure", "--capability", "hygiene", *flags)
    return consumer


def tracked(root):
    return {name: (root / name).read_bytes() for name in TRACKED}


def policy_target(result):
    (entry,) = (d for d in result["diagnostics"] if d.get("target") == "policy")
    return entry


@pytest.mark.parametrize(
    ("current", "tags", "newest"),
    [
        ("v2", ["v1", "v2", "v10", "v11-rc1", "docs-12", "latest"], "v10"),
        (
            "team-2026.12",
            ["team-2027.01", "team-2026.12.1", "other-2028.01"],
            "team-2027.01",
        ),
        ("team-2026.12", ["team-2026.2", "2027.01", "team-"], "team-2026.12"),
        ("2026.12", ["2026.12.1", "v2027.1"], "2026.12.1"),
        ("stable", ["v1", "stable2"], None),
        ("v3", [], "v3"),
    ],
)
def test_the_newest_release_has_the_highest_version_of_its_series(
    current, tags, newest
):
    assert sources.newest_release(current, tags) == newest


def test_a_repository_one_release_behind_moves_as_its_tag_would_move_it(
    gateseal, team, tmp_path
):
    consumer = consumer_at(gateseal, tmp_path / "newest", "v2")
    named = consumer_at(gateseal, tmp_path / "named", "v2")
    gateseal(named, "upgrade", "--policy-tag", "v10")
    result = gateseal(consumer, "upgrade", "--newest-policy")
    entry = policy_target(result)
    assert (result["code"], entry["state"]) == ("upgraded", "change")
    assert entry["from"].startswith("v2 at ")
    assert entry["to"].startswith(f"v10 at {team[1]} ")
    assert tracked(consumer) == tracked(named)


def test_a_repository_on_the_newest_release_stays(gateseal, tmp_path):
    consumer = consumer_at(gateseal, tmp_path, "v10")
    before = tracked(consumer)
    result = gateseal(consumer, "upgrade", "--newest-policy")
    entry = policy_target(result)
    assert (result["code"], result["changed"]) == ("unchanged", [])
    assert entry["state"] == "unchanged"
    assert entry["to"].startswith("v10 at ")
    assert tracked(consumer) == before


@pytest.mark.parametrize("gateseal", ["in process"], indirect=True)
def test_the_text_result_names_the_release_and_whether_it_moved(
    gateseal, team, tmp_path, monkeypatch
):
    consumer = consumer_at(gateseal, tmp_path, "v2")
    rewrite = {f"url.{team[0].as_uri()}.insteadOf": URL}
    for name, value in with_git_config({}, rewrite).items():
        monkeypatch.setenv(name, value)
    texts = []
    for _ in range(2):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            main(["--repo", str(consumer), "upgrade", "--newest-policy"])
        texts.append(output.getvalue())
    assert "Upgraded the tracked files." in texts[0]
    assert "policy v2 at " in texts[0] and " to v10 at " in texts[0]
    assert "Every target is already selected." in texts[1]
    assert "policy v10 at " in texts[1] and ": unchanged." in texts[1]


@pytest.mark.parametrize("change", [["tag", "--delete"], ["tag", "--force"]])
def test_the_newest_release_keeps_its_commit_when_its_tag_moves_or_goes(
    request, tmp_path, change
):
    origin = tmp_path / "gateseal-policy"
    origin.mkdir()
    git(origin, "init", "--initial-branch=main")
    publish(origin, "v1")
    request.param = "in process"
    with command(request, {f"url.{origin.as_uri()}.insteadOf": URL}) as gateseal:
        consumer = consumer_at(gateseal, tmp_path, "v1")
        before = tracked(consumer)
        git(origin, "commit", "--allow-empty", "-m", "Later work")
        git(origin, *change, "v1")
        result = gateseal(consumer, "upgrade", "--newest-policy")
    assert (result["code"], result["changed"]) == ("unchanged", [])
    assert tracked(consumer) == before


def test_a_bundled_policy_has_no_release_to_follow(gateseal, consumer):
    gateseal(consumer, "configure", "--capability", "hygiene")
    before = tracked(consumer)
    result = gateseal(consumer, "upgrade", "--newest-policy")
    assert (result["code"], result["changed"]) == ("unchanged", [])
    notes = [d for d in result["diagnostics"] if d["category"] == "policy_release"]
    assert [note["message"] for note in notes] == [
        "The bundled policy moves with gateseal, so it has no newer release."
    ]
    assert tracked(consumer) == before


def test_a_tag_without_a_version_stays_and_says_why(gateseal, tmp_path):
    consumer = consumer_at(gateseal, tmp_path, "latest")
    before = tracked(consumer)
    result = gateseal(consumer, "upgrade", "--newest-policy")
    assert (result["code"], result["changed"]) == ("unchanged", [])
    notes = [d for d in result["diagnostics"] if d["category"] == "policy_release"]
    assert [note["message"] for note in notes] == [
        "The policy tag latest has no version number, so no tag is its newer "
        "release. Select a numbered release with --policy-tag."
    ]
    assert tracked(consumer) == before


@pytest.mark.parametrize(
    "flags", [["--policy-tag", "v10"], ["--policy", "bundled"], ["--policy", URL]]
)
def test_the_newest_release_takes_no_other_policy_flag(gateseal, tmp_path, flags):
    consumer = consumer_at(gateseal, tmp_path, "v2")
    before = tracked(consumer)
    refused = gateseal(consumer, "upgrade", "--newest-policy", *flags, code=2)
    assert refused["code"] == "invalid_invocation"
    assert "--newest-policy" in refused["diagnostics"][0]["message"]
    assert tracked(consumer) == before
