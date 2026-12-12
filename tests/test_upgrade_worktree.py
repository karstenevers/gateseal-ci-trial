"""Run gateseal upgrade in process on real Git worktrees.

Each consumer is configured in process with conftest's PIN for gateseal's
release tag. A team policy's releases are published into a local Git
repository that the canonical URL reaches through url.<base>.insteadOf, so
policy moves fetch real commits offline.
"""

import hashlib
import json
import os
from datetime import date

import pytest
from conftest import BUNDLED_TOOLS, PIN, TRACKED, remove_tree, with_git_config
from gateseal import __version__, lock, upgrade
from gateseal.diagnostics import NEXT_STEPS, GatesealError
from gateseal.policy import load_bundled_policy
from gateseal.validation import canonical
from gateseal.worktree import locate_worktree, operation_lock, preparation_directory
from node_projects import NPM, write_project
from team_policy import URL, git, publish
from test_tool_definitions import bundled_before

REASON = "Our fixtures need the older rules"
REVIEW_BY = date(2027, 1, 31)
BUNDLED = lock.PolicyRequest()
BUNDLED_MOVE = lock.PolicyRequest("bundled")
POLICY = load_bundled_policy()
BETTERLEAKS_PIN = BUNDLED_TOOLS["betterleaks"].pin


def older_pins(data):
    toml = data / "policy.toml"
    text = toml.read_text().replace('pin = "6.0.0"', 'pin = "5.0.0"')
    toml.write_text(text.replace(f'pin = "{BETTERLEAKS_PIN}"', 'pin = "1.8.0"'))


def requiring_hooks_6(data):
    toml = data / "policy.toml"
    toml.write_text(
        toml.read_text().replace(
            f'pin = "{BETTERLEAKS_PIN}"\n',
            f'pin = "{BETTERLEAKS_PIN}"\n'
            f'requires."{BETTERLEAKS_PIN}" = {{ pre-commit-hooks = "6.0.0" }}\n',
        )
    )


def without_old_versions(data):
    toml = data / "policy.toml"
    text = toml.read_text().replace('["6.0.0", "5.0.0"]', '["6.0.0"]')
    toml.write_text(text.replace(', "1.8.0"]', "]"))
    document = json.loads((data / "policy.lock").read_bytes())
    del document["components"]["pre-commit-hooks"]["versions"]["5.0.0"]
    del document["components"]["betterleaks"]["versions"]["1.8.0"]
    (data / "policy.lock").write_bytes(canonical(document))


def without_secrets(data):
    toml = data / "policy.toml"
    before, secrets = toml.read_text().split("\n[capabilities.secrets.")
    toml.write_text(before + secrets.split("\n\n", 1)[1])
    (data / "rules/betterleaks.toml").unlink()
    document = json.loads((data / "policy.lock").read_bytes())
    del document["components"]["betterleaks"]
    (data / "policy.lock").write_bytes(canonical(document))


def later_schema(data):
    toml = data / "policy.toml"
    toml.write_text(toml.read_text().replace("schema = 6\n", "schema = 7\n", 1))


@pytest.fixture(scope="module")
def team(tmp_path_factory):
    """Publish v1 with older pins, v2 as bundled, and v3 to v5 that refuse v2's.

    v3's Betterleaks pin needs pre-commit-hooks 6.0.0, v4 no longer reviews
    pre-commit-hooks 5.0.0 or Betterleaks 1.8.0, and v5 offers no secrets. v6
    has a policy schema that this release does not read.
    """
    origin = tmp_path_factory.mktemp("upgrade team ü") / "gateseal-policy"
    origin.mkdir()
    git(origin, "init", "--initial-branch=main")
    releases = {
        "v1": older_pins,
        "v2": None,
        "v3": requiring_hooks_6,
        "v4": without_old_versions,
        "v5": without_secrets,
        "v6": later_schema,
    }
    return origin, {tag: publish(origin, tag, edit) for tag, edit in releases.items()}


@pytest.fixture
def team_commits(team, monkeypatch):
    """Map the team policy's URL to its local origin; return each tag's commit."""
    origin, commits = team
    settings = {f"url.{origin.as_uri()}.insteadOf": URL}
    for key, value in with_git_config(dict(os.environ), settings).items():
        if key.startswith("GIT_CONFIG_"):
            monkeypatch.setenv(key, value)
    return commits


def configure(root, *capabilities, policy=BUNDLED, ci=None):
    """Configure root as gateseal configure does; return its worktree."""
    worktree = locate_worktree(root)
    with operation_lock(preparation_directory(worktree)):
        lock.configure(
            worktree.root,
            worktree.git,
            worktree.preparation,
            list(capabilities),
            policy,
            ci,
        )
    return worktree


def adopted(root, tag, *capabilities):
    return configure(
        root,
        "hygiene",
        *capabilities,
        policy=lock.PolicyRequest(URL, None, "policy", tag),
    )


def request(policy=None, components=None, flags=(None, None)):
    return upgrade.Request(policy, components or {}, *flags)


def tracked(root):
    return {name: (root / name).read_bytes() for name in TRACKED}


def moves(result):
    return {
        entry["target"]: (entry["from"], entry["to"], entry["state"])
        for entry in result.entries
        if entry["category"] == "upgrade"
    }


def refused(worktree, asked):
    before = tracked(worktree.root)
    with pytest.raises(GatesealError) as raised:
        upgrade.run(worktree, asked)
    assert tracked(worktree.root) == before
    return raised.value


def test_an_upgrade_without_targets_writes_nothing(consumer):
    worktree = configure(consumer, "hygiene")
    before = tracked(consumer)
    result = upgrade.run(worktree, request())
    assert (result.code, result.changed) == ("unchanged", ())
    assert result.next_steps == ()
    lines = result.details.split("\n")
    assert lines[0] == f"gateseal {__version__} at {PIN.commit}: unchanged."
    assert (
        f"policy bundled {POLICY.release} ({POLICY.content_digest}): unchanged."
        in lines
    )
    assert lines[-1] == "pre-commit-hooks 6.0.0: unchanged."
    assert {state for _, _, state in moves(result).values()} == {"unchanged"}
    assert tracked(consumer) == before


def written_by_a_newer_release(document):
    """Make document a Lock that gateseal 9.0.0 wrote, in fields only it reads.

    The ledger stays: the format, the pin, the Manifest's SHA-256, the policy's
    digest and outputs.
    """
    document["gateseal"].update(version="9.0.0", commit="9" * 40)
    document["policy"] = {"kind": "future", "digest": document["policy"]["digest"]}
    document["components"] = None
    document["future"] = "a field this release does not know"


def test_a_gateseal_move_reads_only_the_ledger_of_another_releases_lock(consumer):
    worktree = configure(consumer, "hygiene", ci="github")
    path = consumer / "gateseal.lock"
    current = path.read_bytes()
    document = json.loads(current)
    written_by_a_newer_release(document)
    path.write_bytes(canonical(document))
    result = upgrade.run(worktree, request())
    assert (result.code, result.changed) == ("upgraded", ("gateseal.lock",))
    assert path.read_bytes() == current
    old, new = f"9.0.0 at {'9' * 40}", f"{__version__} at {PIN.commit}"
    assert moves(result) == {"gateseal": (old, new, "rollback")}
    fetch, review = result.next_steps
    assert f"uvx gateseal@{__version__} fetch" in fetch
    assert "git diff" in review


def written_with_lockfiles(root):
    """Make root's Lock list the lockfile of each tool from npm as an output.

    Earlier releases wrote each one to the repository as
    .gateseal/<tool>.package-lock.json.
    """
    path = root / "gateseal.lock"
    document = json.loads(path.read_bytes())
    old = []
    for tool in ("eslint", "prettier"):
        name = f".gateseal/{tool}.package-lock.json"
        data = canonical({"name": tool, "lockfileVersion": 3, "packages": {}})
        (root / name).write_bytes(data)
        document["outputs"][name] = {"sha256": hashlib.sha256(data).hexdigest()}
        old.append(name)
    path.write_bytes(canonical(document))
    return old


@pytest.mark.parametrize("command", ["upgrade", "configure"])
def test_a_lock_that_lists_npm_lockfiles_moves_to_none(consumer, command):
    worktree = configure(consumer, "hygiene", "typescript")
    current = tracked(consumer)
    old = written_with_lockfiles(consumer)
    if command == "upgrade":
        path = consumer / "gateseal.lock"
        document = json.loads(path.read_bytes())
        document["gateseal"].update(version="0.2.0", commit="2" * 40)
        path.write_bytes(canonical(document))
        changed = upgrade.run(worktree, request()).changed
    else:
        changed, _ = lock.configure(
            consumer, worktree.git, worktree.preparation, None, BUNDLED, None
        )
    assert set(old) <= set(changed)
    assert not list(consumer.glob(".gateseal/*.package-lock.json"))
    assert tracked(consumer) == current


def test_a_gateseal_move_needs_the_uv_project_before_it_writes(consumer):
    for name in ("pyproject.toml", "uv.lock"):
        (consumer / name).write_text("")
    worktree = configure(consumer, "hygiene", "python-types")
    path = consumer / "gateseal.lock"
    document = json.loads(path.read_bytes())
    written_by_a_newer_release(document)
    path.write_bytes(canonical(document))
    (consumer / "uv.lock").unlink()
    failure = refused(worktree, request())
    assert failure.code == "missing_project"
    assert "the repository has no uv.lock" in str(failure)


def bundled_by_a_newer_release(root, release, digest):
    """Make root's Manifest and Lock those of gateseal 9.0.0 and its bundled policy."""
    manifest = root / "gateseal.toml"
    label = f'release = "{POLICY.release}"'.encode()
    moved = manifest.read_bytes().replace(label, f'release = "{release}"'.encode())
    manifest.write_bytes(moved)
    path = root / "gateseal.lock"
    document = json.loads(path.read_bytes())
    written_by_a_newer_release(document)
    document["policy"]["digest"] = digest
    document["manifest_sha256"] = hashlib.sha256(moved).hexdigest()
    path.write_bytes(canonical(document))


@pytest.mark.parametrize(
    ("release", "digest", "changed"),
    [
        ("future-1", POLICY.content_digest, {"gateseal.toml", "gateseal.lock"}),
        (POLICY.release, "sha256:" + "0" * 64, {"gateseal.lock"}),
    ],
    ids=["another label", "other content under the label"],
)
def test_a_gateseal_move_takes_this_bundled_policy_only_when_asked(
    consumer, release, digest, changed
):
    worktree = configure(consumer, "hygiene")
    current = tracked(consumer)
    bundled_by_a_newer_release(consumer, release, digest)
    error = refused(worktree, request())
    assert error.code == "bundled_policy_moves"
    assert all(value in str(error) for value in (release, digest))
    assert "--policy bundled" in error.next_step
    result = upgrade.run(worktree, request(BUNDLED_MOVE))
    assert set(result.changed) == changed
    assert tracked(consumer) == current


@pytest.mark.parametrize(
    ("added", "capabilities", "left_out"),
    [
        ("typescript-types", ("hygiene", "python", "typescript"), ("tsc",)),
        (
            "typescript-audit",
            ("hygiene", "typescript", "typescript-types"),
            ("knip", "osv-scanner", "vitest", "jest", "crap-typescript", "stryker"),
        ),
        (
            "typescript-vitest",
            ("hygiene", "typescript", "typescript-types"),
            ("vitest", "jest", "crap-typescript", "stryker"),
        ),
        (
            "typescript-typed-lint",
            ("hygiene", "typescript", "typescript-types"),
            ("eslint-typed",),
        ),
    ],
    ids=[
        "before typescript-types",
        "before typescript-audit",
        "before typescript-vitest",
        "before typescript-typed-lint",
    ],
)
def test_a_bundled_move_adds_no_hook_of_a_capability_left_unselected(
    consumer, monkeypatch, tmp_path, added, capabilities, left_out
):
    """An older gateseal bundled the policy before it offered added."""
    earlier = bundled_before(tmp_path / "earlier", added)
    write_project(consumer, NPM)
    with monkeypatch.context() as patched:
        patched.setattr(lock, "load_bundled_policy", lambda: earlier)
        worktree = configure(consumer, *capabilities)
    path = consumer / "gateseal.lock"
    document = json.loads(path.read_bytes())
    document["gateseal"].update(version="0.1.0", commit="1" * 40)
    path.write_bytes(canonical(document))
    current = tracked(consumer)
    error = refused(worktree, request())
    assert error.code == "bundled_policy_moves"
    result = upgrade.run(worktree, request(BUNDLED_MOVE))
    assert result.changed == ("gateseal.lock",)
    moved = tracked(consumer)
    assert moved | {"gateseal.lock": b""} == current | {"gateseal.lock": b""}
    document = json.loads(moved["gateseal.lock"])
    assert document["policy"]["digest"] == POLICY.content_digest
    recorded = {*document["components"], *document["native_artifacts"]}
    assert not recorded & set(left_out)


@pytest.mark.parametrize(
    "asked",
    [
        request(components={"pre-commit-hooks": None}),
        request(lock.PolicyRequest(tag="v2"), flags=(REASON, None)),
        request(BUNDLED_MOVE, flags=(None, REVIEW_BY)),
    ],
    ids=["component", "reason", "review date"],
)
def test_a_gateseal_move_takes_no_component_or_exception_flag(consumer, asked):
    worktree = configure(consumer, "hygiene")
    path = consumer / "gateseal.lock"
    document = json.loads(path.read_bytes())
    written_by_a_newer_release(document)
    path.write_bytes(canonical(document))
    error = refused(worktree, asked)
    assert error.code == "invalid_invocation"
    assert all(flag in str(error) for flag in ("bundled", "-tag", "-commit"))


def pinned_by_an_older_release(root, commits, tag):
    """Make root's Manifest select tag, as gateseal 0.1.0's Lock recorded it."""
    manifest = root / "gateseal.toml"
    text = manifest.read_text().replace('tag = "v1"', f'tag = "{tag}"')
    manifest.write_text(text.replace(commits["v1"], commits[tag]))
    path = root / "gateseal.lock"
    document = json.loads(path.read_bytes())
    document["gateseal"].update(version="0.1.0", commit="1" * 40)
    document["manifest_sha256"] = hashlib.sha256(manifest.read_bytes()).hexdigest()
    path.write_bytes(canonical(document))


@pytest.mark.parametrize("pinned", [False, True], ids=["tag", "tag and commit"])
def test_a_gateseal_move_takes_a_git_policy_it_can_read(consumer, team_commits, pinned):
    worktree = adopted(consumer, "v1")
    pinned_by_an_older_release(consumer, team_commits, "v6")
    error = refused(worktree, request())
    assert error.code == "unsupported_schema"
    assert "--policy-tag" in error.next_step
    assert "--policy-commit" in error.next_step
    commit = team_commits["v2"] if pinned else None
    result = upgrade.run(worktree, request(lock.PolicyRequest(commit=commit, tag="v2")))
    assert moves(result)["gateseal"][1] == f"{__version__} at {PIN.commit}"
    manifest = (consumer / "gateseal.toml").read_text()
    assert f'commit = "{team_commits["v2"]}"\ntag = "v2"' in manifest
    document = json.loads((consumer / "gateseal.lock").read_bytes())
    assert document["gateseal"]["version"] == __version__


def test_a_gateseal_move_keeps_a_targets_own_step(consumer, team_commits):
    worktree = adopted(consumer, "v1")
    pinned_by_an_older_release(consumer, team_commits, "v6")
    error = refused(worktree, request(lock.PolicyRequest(tag="v6")))
    assert error.code == "unsupported_schema"
    assert error.next_step.startswith("Use a gateseal compiler that reads")


def test_a_policy_move_fetches_writes_and_stores_the_new_release(
    consumer, team_commits
):
    worktree = adopted(consumer, "v1", "secrets")
    # As in a fresh clone, neither the preparation nor the v1 release is stored.
    remove_tree(worktree.preparation)
    result = upgrade.run(worktree, request(lock.PolicyRequest(tag="v2")))
    assert result.code == "upgraded"
    assert sorted(result.changed) == [
        ".pre-commit-config.yaml",
        "gateseal.lock",
        "gateseal.toml",
    ]
    (review,) = result.next_steps
    assert "git diff" in review
    moved = moves(result)
    assert moved["pre-commit-hooks"] == ("5.0.0", "6.0.0", "upgrade")
    assert moved["betterleaks"] == ("1.8.0", BETTERLEAKS_PIN, "upgrade")
    policy = moved["policy"]
    assert policy[0].startswith(f"v1 at {team_commits['v1']} (sha256:")
    assert policy[1].startswith(f"v2 at {team_commits['v2']} (sha256:")
    assert policy[2] == "change"
    manifest = (consumer / "gateseal.toml").read_text()
    assert f'commit = "{team_commits["v2"]}"' in manifest and 'tag = "v2"' in manifest
    loaded = lock.load(consumer, worktree.preparation)
    assert loaded.policy.release == POLICY.release


def test_policy_moves_that_break_the_exceptions_write_nothing(consumer, team_commits):
    worktree = adopted(consumer, "v1", "secrets")
    kept = {"pre-commit-hooks": "5.0.0", "betterleaks": "1.8.0"}
    upgraded = upgrade.run(
        worktree, request(lock.PolicyRequest(tag="v2"), kept, (REASON, REVIEW_BY))
    )
    assert moves(upgraded)["betterleaks"] == ("1.8.0", "1.8.0", "unchanged")

    unreviewed = refused(worktree, request(lock.PolicyRequest(tag="v4")))
    assert unreviewed.code == "incompatible_exception"
    named = ("betterleaks 1.8.0", "pre-commit-hooks 5.0.0")
    assert all(value in str(unreviewed) for value in named)
    assert unreviewed.next_step == upgrade.RESOLVE

    required = refused(
        worktree, request(lock.PolicyRequest(tag="v3"), {"betterleaks": None})
    )
    assert required.code == "incompatible_exception"
    named = (f"betterleaks {BETTERLEAKS_PIN}", "pre-commit-hooks 6.0.0")
    assert all(value in str(required) for value in named)
    assert required.next_step == upgrade.RESOLVE

    dropped = refused(worktree, request(lock.PolicyRequest(tag="v5")))
    assert dropped.code == "unsupported_capability"
    assert "secrets" in str(dropped)
    assert dropped.next_step == NEXT_STEPS["unsupported_capability"]


def test_a_gateseal_move_names_how_to_drop_an_exception_it_breaks(
    consumer, team_commits
):
    worktree = adopted(consumer, "v1")
    kept = {"pre-commit-hooks": "5.0.0"}
    upgrade.run(
        worktree, request(lock.PolicyRequest(tag="v2"), kept, (REASON, REVIEW_BY))
    )
    path = consumer / "gateseal.lock"
    document = json.loads(path.read_bytes())
    document["gateseal"].update(version="0.1.0", commit="1" * 40)
    path.write_bytes(canonical(document))
    unreviewed = refused(worktree, request(lock.PolicyRequest(tag="v4")))
    assert unreviewed.code == "incompatible_exception"
    assert "pre-commit-hooks 5.0.0" in str(unreviewed)
    assert "uvx gateseal@0.1.0 upgrade COMPONENT=VERSION" in unreviewed.next_step


def test_only_a_manifest_ahead_of_its_lock_names_the_restore(consumer):
    with pytest.raises(GatesealError) as missing:
        upgrade.run(locate_worktree(consumer), request())
    assert missing.value.code == "missing_configuration"
    assert missing.value.next_step == NEXT_STEPS["missing_configuration"]

    worktree = configure(consumer, "hygiene")
    manifest = consumer / "gateseal.toml"
    manifest.write_text(
        manifest.read_text() + '\n[choices.hygiene]\nexclude = ["vendor"]\n'
    )
    ahead = refused(worktree, request())
    assert ahead.code == "lock_mismatch"
    assert ahead.next_step == upgrade.RESTORE


def test_an_edited_output_is_refused_before_any_write(consumer):
    worktree = configure(consumer, "hygiene")
    config = consumer / ".pre-commit-config.yaml"
    config.write_text(config.read_text() + "# local tweak\n")
    error = refused(worktree, request(components={"pre-commit-hooks": None}))
    assert error.code == "ownership_conflict"
    assert ".pre-commit-config.yaml" in str(error)
    # Loading the Lock with its outputs refuses with the same code. Only the
    # write check says preserve, so upgrade must leave outputs unread at load.
    assert "preserve" in str(error)
