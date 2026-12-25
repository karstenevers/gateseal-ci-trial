"""Lock, add and pin the versions a team policy reviews.

The hook repository is a real local repository that its GitHub URL reaches
through url.<base>.insteadOf, so policy lock and add read its tags with Git.
Git's global configuration is a file of each test's own.
"""

import json
import platform

import pytest
from conftest import BUNDLED_TOOLS
from gateseal import __version__, authoring
from gateseal.diagnostics import GatesealError
from gateseal.policy import load_policy_tree
from team_policy import git

HOOKS = "https://github.com/pre-commit/pre-commit-hooks"
POLICY = """\
schema = 6
release = "team-1"
minimum_compiler = "0.1.0"

[capabilities.hygiene.tools.pre-commit-hooks]
hook_ids = ["check-yaml"]
pin = "6.0.0"
reviewed = ["6.0.0"]

[capabilities.hygiene.choices]
exclude = []
"""


@pytest.fixture(scope="module")
def upstream(tmp_path_factory):
    """The hook repository, with an annotated v5.0.0 and a lightweight v6.0.0."""
    repository = tmp_path_factory.mktemp("upstream") / "pre-commit-hooks"
    repository.mkdir()
    git(repository, "init", "-q", "--initial-branch=main")
    commits = {}
    for tag in ("v5.0.0", "v6.0.0"):
        git(repository, "commit", "-q", "--allow-empty", "-m", tag)
        git(repository, "tag", *(["-a", "-m", tag] if tag == "v5.0.0" else []), tag)
        commits[tag] = git(repository, "rev-parse", "HEAD")
    return repository, commits


@pytest.fixture
def offline(upstream, tmp_path, monkeypatch):
    settings = tmp_path / "global.gitconfig"
    settings.touch()
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(settings))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.delenv("GIT_CONFIG_PARAMETERS", raising=False)
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", f"url.{upstream[0].as_uri()}.insteadOf")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", HOOKS)
    return upstream[1]


def team(tmp_path, policy=POLICY):
    root = tmp_path / "policy"
    root.mkdir()
    (root / "policy.toml").write_text(policy)
    return root


def files(root):
    return {path: path.read_bytes() for path in root.rglob("*") if path.is_file()}


def refused(call, *arguments):
    with pytest.raises(GatesealError) as failure:
        call(*arguments)
    return failure.value


def check_policy_note(notes, root):
    """Check that notes hold one policy note naming team-1 and root's digest."""
    [note] = notes
    assert (note.severity, note.category) == ("info", "policy")
    named = ("team-1", load_policy_tree(root).content_digest)
    assert all(value in note.message for value in named)


def test_lock_and_add_record_the_tagged_commits(offline, tmp_path):
    root = team(tmp_path)
    locked = authoring.lock(root)
    assert (locked.code, locked.changed) == ("locked", ("policy.lock",))
    check_policy_note(locked.notes, root)
    added = authoring.add(root, "pre-commit-hooks", "5.0.0")
    assert (added.code, added.changed) == ("added", ("policy.toml", "policy.lock"))
    check_policy_note(added.notes, root)
    [step] = added.next_steps
    assert "policy.lock" in step
    assert "gateseal policy pin pre-commit-hooks 5.0.0" in step
    lock = json.loads((root / "policy.lock").read_bytes())
    assert lock["components"]["pre-commit-hooks"]["versions"] == {
        "5.0.0": {"revision": offline["v5.0.0"]},
        "6.0.0": {"revision": offline["v6.0.0"]},
    }


def test_adding_an_unreleased_version_names_the_release_to_check(offline, tmp_path):
    root = team(tmp_path)
    authoring.lock(root)
    before = files(root)
    error = refused(authoring.add, root, "pre-commit-hooks", "7.0.0")
    assert error.code == "upstream_tag_missing"
    assert "gateseal policy add pre-commit-hooks 7.0.0" in error.next_step
    assert files(root) == before


@pytest.mark.parametrize("version", ["5.5.0", "7.0.0"], ids=["it", "another"])
def test_a_reviewed_version_without_a_release_keeps_its_own_step(
    offline, tmp_path, version
):
    root = team(tmp_path, POLICY.replace('["6.0.0"]', '["6.0.0", "5.5.0"]'))
    before = files(root)
    error = refused(authoring.add, root, "pre-commit-hooks", version)
    assert error.code == "upstream_tag_missing"
    assert "pre-commit-hooks 5.5.0" in error.next_step
    assert "gateseal policy lock" in error.next_step
    assert "gateseal policy add" not in error.next_step
    assert files(root) == before


def test_a_tag_read_that_fails_names_the_command_to_rerun(offline, tmp_path):
    releases = authoring.Releases("git", tmp_path, "gateseal policy lock")
    assert releases.tagged(HOOKS, "v5.0.0") == offline["v5.0.0"]
    assert releases.tagged(HOOKS, "v9.0.0") is None
    missing = str(tmp_path / "missing")
    error = refused(releases.tagged, missing, "v1.0.0")
    assert (error.code, error.exit_code) == ("upstream_unavailable", 4)
    assert f"git ls-remote {missing}" in error.next_step
    assert "gateseal policy lock" in error.next_step
    assert [path.name for path in tmp_path.iterdir()] == ["global.gitconfig"]


def add_requires(root, tool, version, requires):
    path = root / "policy.toml"
    head, table = path.read_text().split(f"tools.{tool}]\n")
    path.write_text(f'{head}tools.{tool}]\nrequires."{version}" = {requires}\n{table}')


@pytest.fixture
def started(tmp_path):
    root = tmp_path / "policy"
    authoring.init(root)
    return root


def test_pin_refuses_an_unreviewed_version(started):
    before = files(started)
    error = refused(authoring.pin, started, "betterleaks", "1.10.0")
    assert error.code == "version_unreviewed"
    assert "gateseal policy add betterleaks 1.10.0" in error.next_step
    assert files(started) == before


def test_pin_refuses_a_version_that_another_pin_rules_out(started):
    ruff = BUNDLED_TOOLS["ruff"].pin
    add_requires(started, "ruff", ruff, '{ betterleaks = "1.9.0" }')
    before = files(started)
    error = refused(authoring.pin, started, "betterleaks", "1.8.0")
    assert error.code == "requires_conflict"
    named = (f"ruff {ruff}", "betterleaks 1.9.0", "betterleaks 1.8.0")
    assert all(value in str(error) for value in named)
    assert all(value in error.next_step for value in ("requires", "policy.toml"))
    assert files(started) == before


@pytest.mark.parametrize("command", ["lock", "add"])
@pytest.mark.parametrize(
    "release",
    ["3.11.17", "3.12.15", "3.13.17", "3.14.9", "3.15.1", "3.15.2rc1", "3.16.0a1"],
)
def test_a_python_that_trusts_the_compromised_certificates_reads_no_upstream(
    offline, tmp_path, monkeypatch, command, release
):
    root = team(tmp_path)
    call = (authoring.lock, root)
    if command == "add":
        authoring.lock(root)
        call = (authoring.add, root, "pre-commit-hooks", "5.0.0")
    before = files(root)
    missing = (tmp_path / "missing").as_uri()
    monkeypatch.setenv("GIT_CONFIG_KEY_0", f"url.{missing}.insteadOf")
    monkeypatch.setattr(platform, "python_version", lambda: release)
    error = refused(*call)
    assert (error.code, error.exit_code) == ("untrusted_python", 4)
    assert str(error) == (
        f"Python {release} trusts compromised certificates, "
        "so gateseal reads nothing from upstream with it."
    )
    assert error.next_step == (
        "Run uv tool install --reinstall --python 3.14.10 "
        f"gateseal=={__version__}, then rerun gateseal policy {command}"
        + (" pre-commit-hooks 5.0.0." if command == "add" else ".")
    )
    assert files(root) == before


@pytest.mark.parametrize(
    "release",
    ["3.11.18", "3.12.16", "3.13.18", "3.14.10", "3.14.10+", "3.15.2", "3.16.0"],
)
def test_a_python_that_blocks_the_compromised_certificates_locks(
    offline, tmp_path, monkeypatch, release
):
    monkeypatch.setattr(platform, "python_version", lambda: release)
    assert authoring.lock(team(tmp_path)).code == "locked"
