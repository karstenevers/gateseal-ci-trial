"""policy.lock names each npm lockfile by its SHA-256, and the file is under locks/.

The team policy of node_policy formats docs with Prettier from npm. Its fake
upstream records each set of packages that npm resolves, so a test sees when
gateseal policy lock and add start npm.
"""

import json
import shutil

from gateseal import authoring
from gateseal.diagnostics import GatesealError
from gateseal.policy import load_policy_tree
from gateseal.validation import canonical
from node_policy import (
    PACKAGES,
    PRETTIER,
    docs,
    lock_records,
    lockfile,
    lockfile_path,
    releases,  # noqa: F401
    sha,
)
from node_policy import POLICY as DOCS
from test_lock_configure import refused

DEPENDENCIES = {"prettier": PRETTIER, **PACKAGES}
NEWER = "3.10.2"
LOCKFILE = lockfile_path("prettier-docs", PRETTIER)
STEP = "Run gateseal policy lock in the policy directory."


def written(root):
    """Return the record of prettier-docs at its pin as policy.lock holds it."""
    lock = json.loads((root / "policy.lock").read_bytes())
    return lock["components"]["prettier-docs"]["versions"][PRETTIER]


def test_lock_writes_the_lockfile_beside_policy_lock_and_its_sha_256_in_it(
    tmp_path,
    releases,  # noqa: F811
):
    root = docs(tmp_path)
    locked = authoring.lock(root)
    assert locked.changed == (LOCKFILE, "policy.lock")
    data = canonical(lockfile(DEPENDENCIES))
    assert (root / LOCKFILE).read_bytes() == data
    assert written(root) == {"lockfile_sha256": sha(data)}
    assert authoring.check(root).code == "consistent"


def test_a_second_lock_changes_no_file_and_starts_no_npm(
    tmp_path,
    releases,  # noqa: F811
):
    root = docs(tmp_path)
    authoring.lock(root)
    before = {path: path.read_bytes() for path in root.rglob("*") if path.is_file()}
    assert authoring.lock(root).changed == ()
    assert releases.resolved == [DEPENDENCIES]
    after = {path: path.read_bytes() for path in root.rglob("*") if path.is_file()}
    assert after == before


def test_add_writes_the_new_version_s_lockfile(tmp_path, releases):  # noqa: F811
    root = docs(tmp_path)
    authoring.lock(root)
    added = authoring.add(root, "prettier-docs", NEWER)
    newer = lockfile_path("prettier-docs", NEWER)
    assert added.changed == ("policy.toml", newer, "policy.lock")
    data = canonical(lockfile(DEPENDENCIES | {"prettier": NEWER}))
    assert (root / newer).read_bytes() == data
    assert authoring.check(root).code == "consistent"


def test_lock_deletes_each_lockfile_that_no_reviewed_version_names(
    tmp_path,
    releases,  # noqa: F811
):
    root = docs(tmp_path)
    authoring.lock(root)
    authoring.add(root, "prettier-docs", NEWER)
    newer = lockfile_path("prettier-docs", NEWER)
    gone = lockfile_path("eslint", "10.15.0")
    (root / gone).write_bytes(b"{}\n")
    kept = (
        "locks/README.md",
        "locks/prettier-docs.json",
        "locks/workspace.package-lock.json",
        "locks/prettier-docs-3.10.package-lock.json",
    )
    for name in kept:
        (root / name).write_bytes(b"ours\n")
    (root / "policy.toml").write_text(DOCS)
    locked = authoring.lock(root)
    assert locked.changed == ("policy.lock", gone, newer)
    assert not (root / newer).exists() and not (root / gone).exists()
    assert all((root / name).read_bytes() == b"ours\n" for name in kept)
    assert (root / LOCKFILE).is_file()
    assert authoring.check(root).code == "consistent"


def test_a_lockfile_changed_before_the_write_stops_the_lock(
    tmp_path,
    releases,  # noqa: F811
):
    root = docs(tmp_path)
    authoring.lock(root)
    stale = root / lockfile_path("prettier-docs", NEWER)
    stale.write_bytes(b"{}\n")
    snapshot = authoring.Snapshot(root)
    unnamed = snapshot.unnamed_lockfiles({LOCKFILE})
    assert unnamed == {lockfile_path("prettier-docs", NEWER): None}
    stale.write_bytes(b"{}\n\n")
    assert refused(snapshot.write, unnamed).code == "policy_changed"
    assert stale.read_bytes() == b"{}\n\n"


def edit_lockfile(root):
    """Change one byte of the lockfile, in an integrity hash."""
    path = root / LOCKFILE
    data = path.read_bytes()
    at = data.index(b'"integrity": "sha512-') + len(b'"integrity": "sha512-')
    path.write_bytes(
        data[:at] + (b"B" if data[at : at + 1] == b"A" else b"A") + data[at + 1 :]
    )


def test_lock_resolves_a_missing_or_edited_lockfile_again(
    tmp_path,
    releases,  # noqa: F811
):
    root = docs(tmp_path)
    authoring.lock(root)
    data = (root / LOCKFILE).read_bytes()
    (root / LOCKFILE).unlink()
    missing = refused(load_policy_tree, root)
    assert (missing.code, str(missing), missing.next_step) == (
        "policy_lock_missing",
        f"The policy has no {LOCKFILE}, which policy.lock names.",
        STEP,
    )
    assert authoring.lock(root).changed == (LOCKFILE,)
    edit_lockfile(root)
    edited = refused(load_policy_tree, root)
    assert (edited.code, str(edited), edited.next_step) == (
        "policy_lock_edited",
        f"{LOCKFILE} is not the file whose SHA-256 policy.lock records; it was edited.",
        STEP,
    )
    assert authoring.lock(root).changed == (LOCKFILE,)
    assert releases.resolved == [DEPENDENCIES] * 3
    assert (root / LOCKFILE).read_bytes() == data


def test_one_lock_moves_a_schema_5_policy_to_the_new_layout(
    tmp_path,
    releases,  # noqa: F811
):
    """A schema 5 lock holds each lockfile in its record, and no reader takes it.

    Its records still name every other fact, so only npm runs again.
    """
    root = docs(tmp_path)
    authoring.lock(root)
    lock = json.loads((root / "policy.lock").read_bytes())
    record = lock["components"]["prettier-docs"]["versions"][PRETTIER]
    record["lockfile"] = json.loads((root / LOCKFILE).read_bytes())
    del record["lockfile_sha256"]
    (root / "policy.lock").write_bytes(canonical(lock))
    shutil.rmtree(root / "locks")
    (root / "policy.toml").write_text(DOCS.replace("schema = 6", "schema = 5"))
    assert refused(load_policy_tree, root).code == "unsupported_schema"
    (root / "policy.toml").write_text(DOCS)
    old = refused(load_policy_tree, root)
    assert (old.code, old.next_step) == ("policy_lock_edited", STEP)
    assert str(old) == (
        f"policy.lock holds the lockfile of prettier-docs {PRETTIER}, which "
        f"belongs in {LOCKFILE}."
    )
    assert authoring.lock(root).changed == (LOCKFILE, "policy.lock")
    assert releases.resolved == [DEPENDENCIES, DEPENDENCIES]
    assert lock_records(root)["prettier-docs"]["versions"][PRETTIER] == {
        "lockfile": lockfile(DEPENDENCIES)
    }
    assert authoring.check(root).code == "consistent"


def test_check_refuses_a_lockfile_beside_its_sha_256_in_policy_lock(
    tmp_path,
    releases,  # noqa: F811
):
    """policy.lock never shows reviewers another tree than locks/ holds."""
    root = docs(tmp_path)
    authoring.lock(root)
    lock = json.loads((root / "policy.lock").read_bytes())
    record = lock["components"]["prettier-docs"]["versions"][PRETTIER]
    record["lockfile"] = lockfile(DEPENDENCIES | {"prettier": "3.9.0"})
    (root / "policy.lock").write_bytes(canonical(lock))
    edited = refused(authoring.check, root)
    assert (edited.code, edited.next_step) == ("policy_lock_edited", STEP)


def test_a_lockfile_that_changes_while_lock_reads_it_stops_the_lock(
    tmp_path,
    releases,  # noqa: F811
    monkeypatch,
):
    """A save during the read is not an edited lockfile, so lock writes nothing."""
    root = docs(tmp_path)
    authoring.lock(root)
    before = (root / "policy.lock").read_bytes()
    read = authoring.read_optional

    def saving(directory, name, **options):
        if name == LOCKFILE:
            raise GatesealError("concurrent_change", f"{name} changed while read.")
        return read(directory, name, **options)

    monkeypatch.setattr(authoring, "read_optional", saving)
    assert refused(authoring.lock, root).code == "concurrent_change"
    assert (root / "policy.lock").read_bytes() == before
    assert releases.resolved == [DEPENDENCIES]
