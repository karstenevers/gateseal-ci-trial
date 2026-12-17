"""The gate checks every file when a change touches a file that every check reads.

A consumer of the bundled policy selects hygiene and secrets. Its notes.txt
has trailing whitespace, which a check of every file finds and a check of the
changed files alone does not. Each case commits an edit of one file and then
its undo, so the range between them changes that file alone and its head is
the adopted tree, which the Lock agrees with.
"""

import json

import pytest
from conftest import on_machine
from installation import clone, success

pytestmark = pytest.mark.integration

SHARED = {
    "the Lock": "gateseal.lock",
    "a generated file": ".pre-commit-config.yaml",
    "a tool's configuration from its rule file": ".gateseal/betterleaks.toml",
}


@pytest.fixture(scope="module")
def module_consumer(installed, tmp_path_factory):
    root = tmp_path_factory.mktemp("gate scope consumer").resolve()
    with on_machine(installed):
        consumer = clone(root / "origin", root / "consumer")
        (consumer / "notes.txt").write_text("trailing  \n")
        (consumer / "README.md").write_text("The consumer.\n")
        installed.cli(
            consumer, "configure", "--capability", "hygiene", "--capability", "secrets"
        )
        success(["git", "add", "-A"], consumer)
        success(["git", "commit", "-q", "--no-verify", "-m", "Adopt"], consumer)
        success(["git", "tag", "adopted"], consumer)
    return consumer


@pytest.fixture
def consumer(module_consumer):
    yield module_consumer
    success(["git", "reset", "-q", "--hard", "adopted"], module_consumer)
    success(["git", "clean", "-fdq"], module_consumer)


def commit(consumer, name, data):
    (consumer / name).write_bytes(data)
    success(["git", "add", name], consumer)
    success(["git", "commit", "-q", "--no-verify", "-m", f"Change {name}"], consumer)
    return success(["git", "rev-parse", "HEAD"], consumer).stdout.strip()


def edit_and_undo(consumer, name):
    """Return a commit that edits name and the next one, which undoes it."""
    original = (consumer / name).read_bytes()
    return commit(consumer, name, original + b"\n"), commit(consumer, name, original)


def gate(installed, consumer, event, base, head, tmp_path, code):
    """Run the gate on base..head as event names them, and undo its fixes."""
    flags, environment = (), None
    if event == "pull request":
        flags = ("--base", base, "--head", head)
    elif event == "push":
        flags = ("--before", base, "--after", head)
    else:
        payload = tmp_path / "event.json"
        payload.write_text(json.dumps({"merge_group": {"base_sha": base}}))
        environment = installed.environment | {
            "GITHUB_ACTIONS": "true",
            "GITHUB_EVENT_NAME": "merge_group",
            "GITHUB_EVENT_PATH": str(payload),
            "GITHUB_SHA": head,
        }
    result = installed.cli(consumer, "gate", *flags, code=code, env=environment)
    success(["git", "checkout", "--", "."], consumer)
    return json.dumps(result)


@pytest.mark.parametrize("event", ["pull request", "merge group", "push"])
@pytest.mark.parametrize("case", sorted(SHARED))
def test_a_change_to_a_shared_file_checks_every_file(
    installed, consumer, tmp_path, event, case
):
    name = SHARED[case]
    base, head = edit_and_undo(consumer, name)
    shown = gate(installed, consumer, event, base, head, tmp_path, 1)
    assert f"because {name} changed" in shown
    assert "notes.txt" in shown


@pytest.mark.parametrize("event", ["pull request", "merge group", "push"])
def test_a_change_to_another_file_checks_only_that_file(
    installed, consumer, tmp_path, event
):
    base = success(["git", "rev-parse", "HEAD"], consumer).stdout.strip()
    head = commit(consumer, "README.md", b"The consumer, changed.\n")
    shown = gate(installed, consumer, event, base, head, tmp_path, 0)
    assert "checks every file" not in shown
    assert "notes.txt" not in shown
