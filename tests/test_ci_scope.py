import os

import pytest
from gateseal import ci
from gateseal.diagnostics import GatesealError
from gateseal.worktree import locate_worktree
from installation import process, success

ZEROS = "0" * 40


@pytest.fixture
def repository(tmp_path):
    root = tmp_path / "clone"
    success(["git", "init", "--quiet", "--initial-branch=main", root], tmp_path)
    for key, value in (("user.name", "gateseal test"), ("user.email", "t@x.invalid")):
        success(["git", "config", key, value], root)
    return root


def commit(root, name):
    (root / name).parent.mkdir(parents=True, exist_ok=True)
    (root / name).write_text(name + "\n")
    success(["git", "add", name], root)
    success(["git", "commit", "--quiet", "-m", name], root)
    return success(["git", "rev-parse", "HEAD"], root).stdout.strip()


def refused(plan, *revisions):
    with pytest.raises(GatesealError) as failure:
        plan(*revisions)
    return failure.value


def test_a_change_is_checked_from_its_merge_base(repository):
    base = commit(repository, "a")
    success(["git", "switch", "--quiet", "-c", "topic"], repository)
    head = commit(repository, "b")
    success(["git", "switch", "--quiet", "main"], repository)
    moved = commit(repository, "c")
    scope = ci.change_scope(locate_worktree(repository), moved, head)
    assert scope.files == (base, head)
    assert scope.history == f"{base}..{head}"
    assert base in scope.reason and moved in scope.reason


def test_unrelated_histories_are_checked_whole(repository):
    base = commit(repository, "a")
    success(["git", "switch", "--quiet", "--orphan", "other"], repository)
    head = commit(repository, "b")
    scope = ci.change_scope(locate_worktree(repository), base, head)
    assert (scope.files, scope.history) == (None, head)
    assert "share no history" in scope.reason


def test_a_fast_forward_push_is_checked_by_its_range(repository):
    before = commit(repository, "a")
    after = commit(repository, "b")
    scope = ci.push_scope(locate_worktree(repository), before, after)
    assert scope is not None
    assert scope.files == (before, after)
    assert scope.history == f"{before}..{after}"


@pytest.mark.parametrize(
    "case,reason",
    [
        ("rewrite", "rewrote history"),
        ("new branch", "created its branch"),
        ("missing", "The clone lacks"),
    ],
)
def test_a_push_without_its_own_range_is_checked_whole(repository, case, reason):
    first = commit(repository, "a")
    replaced = commit(repository, "b")
    success(["git", "reset", "--quiet", "--hard", first], repository)
    after = commit(repository, "c")
    before = {
        "rewrite": replaced,
        "new branch": ZEROS,
        "missing": "1" * 40,
    }[case]
    scope = ci.push_scope(locate_worktree(repository), before, after)
    assert scope is not None
    assert (scope.files, scope.history) == (None, after)
    assert reason in scope.reason


def test_a_push_that_names_no_replaced_commit_is_checked_whole(repository):
    commit(repository, "a")
    after = commit(repository, "b")
    scope = ci.push_scope(locate_worktree(repository), None, after)
    assert scope is not None
    assert (scope.files, scope.history, scope.head) == (None, after, after)
    assert "does not name the commit that the push replaced" in scope.reason


def merged(root):
    """Merge topic into main, as a pull request's merge commit does."""
    success(["git", "merge", "--quiet", "--no-ff", "-m", "merge", "topic"], root)
    return success(["git", "rev-parse", "HEAD"], root).stdout.strip()


def test_a_merge_commit_is_checked_from_its_first_parent(repository):
    commit(repository, "a")
    success(["git", "switch", "--quiet", "-c", "topic"], repository)
    commit(repository, "b")
    success(["git", "switch", "--quiet", "main"], repository)
    target = commit(repository, "c")
    merge = merged(repository)
    scope = ci.merge_scope(locate_worktree(repository), merge)
    assert scope.files == (target, merge)
    assert scope.history == f"{target}..{merge}"
    assert scope.head == merge
    assert scope.reason == (
        f"The gate checks the files and commits that the merge commit {merge} "
        f"adds to its first parent {target}."
    )


def test_a_merge_of_a_branch_that_holds_its_target_is_still_a_merge(repository):
    target = commit(repository, "a")
    success(["git", "switch", "--quiet", "-c", "topic"], repository)
    commit(repository, "b")
    success(["git", "switch", "--quiet", "main"], repository)
    merge = merged(repository)
    scope = ci.merge_scope(locate_worktree(repository), merge)
    assert scope.files == (target, merge)


@pytest.mark.parametrize("parents", [0, 1])
def test_a_commit_that_merges_nothing_is_refused(repository, parents):
    head = commit(repository, "a")
    if parents:
        head = commit(repository, "b")
    failure = refused(ci.merge_scope, locate_worktree(repository), head)
    assert (failure.code, failure.exit_code) == ("invalid_invocation", 2)
    assert head in str(failure) and "--merge" in str(failure)


def test_a_deleted_ref_leaves_nothing_to_check(repository):
    before = commit(repository, "a")
    assert ci.push_scope(locate_worktree(repository), before, ZEROS) is None


def test_every_file_scans_no_history():
    scope = ci.full_scope()
    assert (scope.files, scope.history) == (None, None)


@pytest.mark.parametrize(
    "revision", ["HEAD", "--output=x", "A" * 40, "a" * 39, "a" * 41, ""]
)
def test_only_full_object_ids_are_revisions(repository, revision):
    head = commit(repository, "a")
    worktree = locate_worktree(repository)
    for plan, revisions in (
        (ci.change_scope, (revision, head)),
        (ci.change_scope, (head, revision)),
        (ci.push_scope, (revision, head)),
        (ci.push_scope, (head, revision)),
        (ci.push_scope, (None, revision)),
        (ci.merge_scope, (revision,)),
    ):
        assert refused(plan, worktree, *revisions).code == "invalid_invocation"


def test_a_revision_the_clone_lacks_names_full_history(repository):
    head = commit(repository, "a")
    worktree = locate_worktree(repository)
    missing = "1" * 40
    for failure in (
        refused(ci.change_scope, worktree, missing, head),
        refused(ci.change_scope, worktree, head, missing),
        refused(ci.push_scope, worktree, head, missing),
        refused(ci.push_scope, worktree, None, missing),
        refused(ci.merge_scope, worktree, missing),
    ):
        assert failure.code == "unknown_revision"
        assert failure.exit_code == 2
        assert "fetch-depth: 0" in failure.next_step


def test_a_tree_is_not_a_commit(repository):
    commit(repository, "a")
    tree = success(["git", "rev-parse", "HEAD^{tree}"], repository).stdout.strip()
    head = success(["git", "rev-parse", "HEAD"], repository).stdout.strip()
    failure = refused(ci.change_scope, locate_worktree(repository), tree, head)
    assert failure.code == "unknown_revision"


def test_a_partial_clone_fetches_no_missing_commit(repository, tmp_path):
    base = commit(repository, "a")
    for key in ("uploadpack.allowFilter", "uploadpack.allowAnySHA1InWant"):
        success(["git", "config", key, "true"], repository)
    clone = tmp_path / "partial"
    success(
        ["git", "clone", "--quiet", "--filter=blob:none", repository.as_uri(), clone],
        tmp_path,
    )
    success(["git", "switch", "--quiet", "-c", "unfetched"], repository)
    later = commit(repository, "b")
    failure = refused(ci.change_scope, locate_worktree(clone), base, later)
    assert failure.code == "unknown_revision"
    lacks = ["git", "-c", "fetch.negotiationAlgorithm=noop", "cat-file", "-e", later]
    assert process(lacks, clone, {**os.environ, "GIT_NO_LAZY_FETCH": "1"}).returncode


SHARED = {"gateseal.lock", ".gateseal/ruff.toml", "uv.lock"}


@pytest.mark.parametrize("name", sorted(SHARED))
def test_a_change_to_a_shared_input_checks_every_file(repository, name):
    base = commit(repository, "a")
    commit(repository, "b")
    head = commit(repository, name)
    worktree = locate_worktree(repository)
    for revisions in (ci.Change(base, head), ci.Push(base, head)):
        scope = ci.plan(worktree, revisions, SHARED)
        assert scope is not None
        assert (scope.files, scope.refs) == (None, (base, head))
        assert (scope.history, scope.head) == (f"{base}..{head}", head)
        assert f"because {name} changed" in scope.reason


def test_a_merge_that_deletes_a_shared_input_checks_every_file(repository):
    commit(repository, "gateseal.lock")
    base = commit(repository, "a")
    success(["git", "switch", "--quiet", "-c", "topic"], repository)
    success(["git", "rm", "--quiet", "gateseal.lock"], repository)
    success(["git", "commit", "--quiet", "-m", "Remove the Lock"], repository)
    success(["git", "switch", "--quiet", "main"], repository)
    success(["git", "merge", "--quiet", "--no-ff", "-m", "Merge", "topic"], repository)
    merge = success(["git", "rev-parse", "HEAD"], repository).stdout.strip()
    scope = ci.plan(locate_worktree(repository), ci.Merge(merge), SHARED)
    assert scope is not None
    assert scope.files is None
    assert scope.history == f"{base}..{merge}"
    assert scope.refs is not None and scope.refs[1] == merge


def test_a_change_to_other_files_checks_only_them(repository):
    base = commit(repository, "gateseal.lock")
    head = commit(repository, "b")
    scope = ci.plan(locate_worktree(repository), ci.Change(base, head), SHARED)
    assert scope is not None
    assert (scope.files, scope.refs) == ((base, head), None)


def test_a_file_named_like_a_commit_does_not_stop_the_plan(repository):
    base = commit(repository, "a")
    head = commit(repository, "b")
    (repository / head).write_text("named like the head\n")
    scope = ci.plan(locate_worktree(repository), ci.Change(base, head), SHARED)
    assert scope is not None
    assert scope.files == (base, head)
