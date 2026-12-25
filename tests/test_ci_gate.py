import json

import pytest
from conftest import BUNDLED_TOOLS, CONSUMER, on_machine, preserved
from gateseal.tools.npm_package import NpmTool
from installation import clone, process, success

pytestmark = pytest.mark.integration

SECRET = "AKIA" + "Q7XK2M9P4R8T6W3Z"
WORKFLOW = ".github/workflows/gateseal.yml"
TRACKED = (
    "gateseal.toml",
    "gateseal.lock",
    ".pre-commit-config.yaml",
    ".gateseal/betterleaks-history-report.tmpl",
    ".gateseal/betterleaks-ignore.txt",
    ".gateseal/betterleaks-report.tmpl",
    ".gateseal/betterleaks.toml",
    WORKFLOW,
)
ZEROS = "0" * 40


def configure(installed, root, code=0):
    return installed.cli(
        root,
        "configure",
        "--capability",
        "hygiene",
        "--capability",
        "secrets",
        "--ci",
        "github",
        code=code,
    )


def head(root):
    return success(["git", "rev-parse", "HEAD"], root).stdout.strip()


def unchecked(root, name, text, message):
    """Commit text as name without the hook, as a push from elsewhere would."""
    (root / name).write_text(text)
    success(["git", "add", name], root)
    success(["git", "commit", "--no-verify", "-q", "-m", message], root)
    return head(root)


@pytest.fixture(scope="module")
def gated(installed, tmp_path_factory):
    root = tmp_path_factory.mktemp("gated consumer ü").resolve()
    with on_machine(installed):
        consumer = clone(root / "origin", root / CONSUMER)
        configure(installed, consumer)
        success(["git", "add", *TRACKED], consumer)
        committed = process(["git", "commit", "-m", "Adopt the CI gate"], consumer)
    assert committed.returncode == 0, committed.stdout + committed.stderr
    return consumer


@pytest.fixture
def adopted(gated):
    start = head(gated)
    yield gated
    success(["git", "reset", "-q", "--hard", start], gated)


def test_configure_owns_the_workflow_and_check_guards_it(installed, consumer):
    assert WORKFLOW in configure(installed, consumer)["changed"]
    lock = json.loads((consumer / "gateseal.lock").read_bytes())
    assert WORKFLOW in lock["outputs"]
    assert lock["gateseal"]["commit"] in (consumer / WORKFLOW).read_text()
    assert installed.cli(consumer, "check")["code"] == "consistent"
    with preserved(consumer / WORKFLOW) as original:
        (consumer / WORKFLOW).write_bytes(original.replace(b"read", b"write"))
        edited = installed.cli(consumer, "check", code=2)
        assert edited["code"] == "ownership_conflict"
        assert WORKFLOW in json.dumps(edited)
    manifest = consumer / "gateseal.toml"
    with preserved(manifest) as selected:
        manifest.write_bytes(
            selected.replace(b'[ci]\nprovider = "github"\n', b"").replace(
                b'default_branch = "main"\n', b""
            )
        )
        with preserved(consumer / WORKFLOW) as original:
            (consumer / WORKFLOW).write_bytes(original + b"# kept\n")
            kept = installed.cli(consumer, "configure", code=2)
            assert kept["code"] == "ownership_conflict"
            assert (consumer / WORKFLOW).exists()
        dropped = installed.cli(consumer, "configure")
        assert WORKFLOW in dropped["changed"]
        assert not (consumer / WORKFLOW).exists()
        assert (
            WORKFLOW
            not in json.loads((consumer / "gateseal.lock").read_bytes())["outputs"]
        )


def test_a_linked_github_directory_is_refused(installed, consumer, tmp_path):
    (tmp_path / "elsewhere").mkdir()
    (consumer / ".github").symlink_to(tmp_path / "elsewhere")
    assert configure(installed, consumer, 2)["code"] == "unsafe_path"
    assert not list((tmp_path / "elsewhere").iterdir())


def test_every_file_passes_in_the_ci_stage(installed, adopted):
    result = installed.cli(adopted, "gate")
    assert result["code"] == "checks_passed"
    entries = [d for d in result["diagnostics"] if d["category"] == "hook"]
    assert {entry["hook"] for entry in entries} >= {"betterleaks", "check-yaml"}
    assert {entry["stage"] for entry in entries} == {"ci"}
    assert not [d for d in result["diagnostics"] if d["category"] == "history"]


def test_npm_lockfiles_pass_the_commit_and_the_history_scan(installed, adopted):
    """StrykerJS's tree pins "@inquirer/password": "^5.3.1", not a password."""
    start = head(adopted)
    trees = {
        f"{tool.definition.name}/package-lock.json": tool.tree.lockfile
        for tool in BUNDLED_TOOLS.values()
        if isinstance(tool, NpmTool)
    }
    for name, tree in trees.items():
        (adopted / name).parent.mkdir()
        (adopted / name).write_bytes(tree)
    leaked = '{"packages": {"": {"resolved": "https://registry.example/?key=%s"}}}\n'
    (adopted / "package-lock.json").write_text(leaked % SECRET)
    success(["git", "add", *trees, "package-lock.json"], adopted)
    stopped = process(["git", "commit", "-m", "Lockfiles"], adopted)
    output = stopped.stdout + stopped.stderr
    assert stopped.returncode == 1, output
    assert "\npackage-lock.json:1:63: aws-access-token" in output, output
    assert not [name for name in trees if name in output], output
    success(["git", "rm", "--cached", "-q", "package-lock.json"], adopted)
    committed = process(["git", "commit", "-m", "Lockfiles"], adopted)
    assert committed.returncode == 0, committed.stdout + committed.stderr
    gated = installed.cli(adopted, "gate", "--before", start, "--after", head(adopted))
    assert gated["code"] == "checks_passed"
    assert [d for d in gated["diagnostics"] if d["category"] == "history"]


def test_a_range_checks_only_the_files_it_changes(installed, adopted):
    kept = unchecked(adopted, "keep.txt", f"key = {SECRET}\n", "Keep a key")
    clean = unchecked(adopted, "other.txt", "clean\n", "Clean")
    passed = installed.cli(adopted, "gate", "--base", kept, "--head", clean)
    assert passed["code"] == "checks_passed"
    history = [d for d in passed["diagnostics"] if d["category"] == "history"]
    assert [(d["tool"], d["status"]) for d in history] == [("betterleaks", "passed")]
    changed = unchecked(
        adopted, "keep.txt", f"key = {SECRET}\nmore\n", "Change the kept file"
    )
    failed = installed.cli(adopted, "gate", "--base", clean, "--head", changed, code=1)
    assert failed["code"] == "checks_failed"
    findings = [d for d in failed["diagnostics"] if d["category"] == "finding"]
    assert [(d["file"], d["hook"], d["stage"]) for d in findings] == [
        ("keep.txt", "betterleaks", "ci")
    ]
    assert "Fix each finding at its file and line." in failed["next_steps"]
    assert SECRET not in json.dumps(failed)


def test_a_removed_secret_fails_the_history_scan(installed, adopted):
    base = head(adopted)
    # -diff makes git log -p print no patch for the file unless asked for text.
    unchecked(adopted, ".gitattributes", "leak.txt -diff\n", "Hide leak diffs")
    leaked = unchecked(adopted, "leak.txt", f"key = {SECRET}\n", "Leak")
    success(["git", "rm", "-q", "leak.txt"], adopted)
    success(["git", "commit", "-q", "-m", "Remove the leak"], adopted)
    scope = ["gate", "--base", base, "--head", head(adopted)]
    result = installed.cli(adopted, *scope, code=1)
    assert result["code"] == "checks_failed"
    findings = [d for d in result["diagnostics"] if d["category"] == "finding"]
    assert [(f["file"], f["hook"], f["commit"]) for f in findings] == [
        ("leak.txt", "history", leaked)
    ]
    assert findings[0]["rule"] == "aws-access-token"
    assert result["next_steps"] == ["Fix each finding at its file and line."]
    human = process(
        [installed.command, "--repo", adopted, "--verbose", *scope],
        adopted,
        installed.environment,
    )
    assert human.returncode == 1, human.stdout + human.stderr
    assert "leak.txt:1:7: aws-access-token" in human.stdout, human.stdout
    for output in (json.dumps(result), human.stdout + human.stderr):
        assert SECRET not in output


@pytest.mark.parametrize("name", [".gitleaksignore", ".betterleaksignore"])
def test_a_repository_s_ignore_file_cannot_hide_a_secret_from_the_history_scan(
    installed, adopted, name
):
    """Each file names the finding by the fingerprint that Betterleaks gives it.

    Betterleaks reads such a file in the folder that it scans, so one is in
    .gateseal too, where gateseal keeps the scan's other files.
    """
    base = head(adopted)
    leaked = unchecked(adopted, "leak.txt", f"key = {SECRET}\n", "Leak")
    ignore_files = (name, f".gateseal/{name}")
    for path in ignore_files:
        (adopted / path).write_text(f"{leaked}:leak.txt:aws-access-token:1\n")
    success(["git", "add", *ignore_files], adopted)
    success(["git", "rm", "-q", "leak.txt"], adopted)
    success(["git", "commit", "--no-verify", "-q", "-m", "Ignore the leak"], adopted)
    result = installed.cli(
        adopted, "gate", "--base", base, "--head", head(adopted), code=1
    )
    findings = [d for d in result["diagnostics"] if d["category"] == "finding"]
    assert [(f["file"], f["hook"], f["commit"]) for f in findings] == [
        ("leak.txt", "history", leaked)
    ]
    assert SECRET not in json.dumps(result)


def test_a_secret_that_a_merge_added_fails_the_history_scan(installed, adopted):
    base = head(adopted)
    success(["git", "checkout", "-q", "-b", "side"], adopted)
    unchecked(adopted, "side.txt", "side\n", "Side")
    success(["git", "checkout", "-q", "-"], adopted)
    unchecked(adopted, "main.txt", "main\n", "Main")
    success(["git", "merge", "-q", "--no-ff", "--no-commit", "side"], adopted)
    merge = unchecked(adopted, "evil.txt", f"key = {SECRET}\n", "Merge side")
    success(["git", "branch", "-D", "side"], adopted)
    success(["git", "rm", "-q", "evil.txt"], adopted)
    success(["git", "commit", "-q", "-m", "Remove the merged key"], adopted)
    result = installed.cli(
        adopted, "gate", "--base", base, "--head", head(adopted), code=1
    )
    findings = [d for d in result["diagnostics"] if d["category"] == "finding"]
    assert [(f["file"], f["hook"], f["commit"]) for f in findings] == [
        ("evil.txt", "history", merge)
    ]
    assert SECRET not in json.dumps(result)


def test_a_merge_commit_is_gated_from_its_first_parent(installed, adopted):
    """As a pull request's validation build, which names only its merge commit."""
    unchecked(adopted, "old.txt", f"key = {SECRET}\n", "A key the target already has")
    success(["git", "checkout", "-q", "-b", "topic"], adopted)
    unchecked(adopted, "topic.txt", "topic\n", "Topic")
    success(["git", "checkout", "-q", "-"], adopted)
    target = unchecked(adopted, "main.txt", "main\n", "Main")
    success(["git", "merge", "-q", "--no-ff", "-m", "Merge topic", "topic"], adopted)
    passed = installed.cli(adopted, "gate", "--merge", head(adopted))
    assert passed["code"] == "checks_passed"
    [history] = [d for d in passed["diagnostics"] if d["category"] == "history"]
    assert f"{target}..{head(adopted)}" in history["message"]
    success(["git", "checkout", "-q", "topic"], adopted)
    leaked = unchecked(adopted, "leak.txt", f"key = {SECRET}\n", "Leak")
    success(["git", "checkout", "-q", "-"], adopted)
    success(["git", "merge", "-q", "--no-ff", "-m", "Merge the leak", "topic"], adopted)
    success(["git", "branch", "-D", "topic"], adopted)
    failed = installed.cli(adopted, "gate", "--merge", head(adopted), code=1)
    findings = [d for d in failed["diagnostics"] if d["category"] == "finding"]
    assert {(f["file"], f["hook"]) for f in findings} == {
        ("leak.txt", "betterleaks"),
        ("leak.txt", "history"),
    }
    assert {f.get("commit") for f in findings} == {None, leaked, head(adopted)}
    not_a_merge = installed.cli(adopted, "gate", "--merge", leaked, code=2)
    assert not_a_merge["code"] == "invalid_invocation"


def test_a_push_without_its_replaced_commit_scans_every_commit(installed, adopted):
    """As a push build of a CI provider that does not name the replaced commit."""
    leaked = unchecked(adopted, "leak.txt", f"key = {SECRET}\n", "Leak")
    success(["git", "rm", "-q", "leak.txt"], adopted)
    success(["git", "commit", "-q", "-m", "Remove the leak"], adopted)
    clean = unchecked(adopted, "clean.txt", "clean\n", "Clean")
    ranged = installed.cli(adopted, "gate", "--before", head(adopted), "--after", clean)
    assert ranged["code"] == "checks_passed"
    whole = installed.cli(adopted, "gate", "--after", clean, code=1)
    findings = [d for d in whole["diagnostics"] if d["category"] == "finding"]
    assert [(f["file"], f["hook"], f["commit"]) for f in findings] == [
        ("leak.txt", "history", leaked)
    ]
    assert SECRET not in json.dumps(whole)


def test_events_without_a_checkable_range(installed, adopted):
    current = head(adopted)
    deleted = installed.cli(adopted, "gate", "--before", current, "--after", ZEROS)
    assert deleted["code"] == "nothing_to_check"
    unknown = installed.cli(
        adopted, "gate", "--base", "1" * 40, "--head", current, code=2
    )
    assert unknown["code"] == "unknown_revision"
    assert "fetch-depth: 0" in unknown["next_steps"][0]
    half = installed.cli(adopted, "gate", "--base", current, code=2)
    assert half["code"] == "invalid_invocation"


def test_a_named_head_must_be_checked_out_unchanged(installed, adopted):
    base = head(adopted)
    after = unchecked(adopted, "notes.txt", "one\n", "Notes")
    scope = ["gate", "--base", base, "--head", after]
    for changes, staged in (("edited\n", None), ("staged\n", "staged\n")):
        (adopted / "notes.txt").write_text(changes)
        if staged:
            success(["git", "add", "notes.txt"], adopted)
        refused = installed.cli(adopted, *scope, code=2)
        assert refused["code"] == "uncommitted_changes"
        assert refused["next_steps"] == [
            "Commit or stash the changes, then run gateseal gate again."
        ]
        assert (adopted / "notes.txt").read_text() == changes
    (adopted / "notes.txt").write_text("one\n")
    restored = installed.cli(adopted, *scope, code=2)
    assert restored["code"] == "uncommitted_changes", (
        "a staged edit hid by the worktree"
    )
    success(["git", "reset", "-q", "--hard", after], adopted)
    success(["git", "checkout", "-q", "--detach", base], adopted)
    moved = installed.cli(adopted, *scope, code=2)
    assert moved["code"] == "head_not_checked_out"
    assert moved["next_steps"] == [f"Check out {after}, then run gateseal gate again."]
    success(["git", "checkout", "-q", "-"], adopted)
