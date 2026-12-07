"""A Manifest's [node] generate becomes the install hook's arguments.

configure and the Lock checks run in process with the bundled policy, whose
typescript-types capability runs the node-project tool tsc, and conftest's
PIN, so the network stays off.
"""

import json

import pytest
from doc_examples import example
from gateseal import lock
from gateseal.diagnostics import NEXT_STEPS
from gateseal.manifest import BundledSource, parse_manifest, render, resolve
from test_lock_configure import (
    CONFIG,
    LOCK,
    MANIFEST,
    POLICY,
    configure,
    preparation,
    refused,
    tracked,
    worktree,
)

GENERATE = '\n[node]\ngenerate = ["prisma", "generate", "--schema=db/schema.prisma"]\n'
INSTALL = "gateseal-node-packages"


def manifest(capabilities, extra=GENERATE):
    return render(capabilities, BundledSource(POLICY.release)).decode() + extra


def parsed(text):
    return parse_manifest(text.encode())


@pytest.mark.parametrize(
    "command", [["prisma"], ["graphql-codegen", "--config", "codegen.ts"], ["o_2.x"]]
)
def test_generate_is_a_program_name_and_its_arguments(command):
    text = manifest(
        ("typescript-types",), f"\n[node]\ngenerate = {json.dumps(command)}\n"
    )
    assert parsed(text).generate == tuple(command)


def test_the_documented_table_runs_prisma_generate():
    text = manifest(
        ("typescript-types",),
        "\n" + example("policy-contract.md", "manifest tables: node generate"),
    )
    assert parsed(text).generate == ("prisma", "generate")


def test_a_manifest_without_node_generates_nothing():
    assert parsed(manifest(("typescript-types",), "")).generate == ()


@pytest.mark.parametrize(
    ("table", "message"),
    [
        ("generate = []", "node.generate must start with the name of a program"),
        ('generate = "prisma generate"', "node.generate must be an array."),
        ('generate = ["prisma", ""]', "node.generate must be a nonempty"),
        ('generate = ["prisma"]\ncwd = "db"', "node requires exactly generate."),
    ],
    ids=["empty", "string", "empty argument", "other key"],
)
def test_generate_is_one_list_of_nonempty_strings(table, message):
    failure = refused(parsed, manifest(("typescript-types",), f"\n[node]\n{table}\n"))
    assert failure.code == "invalid_field"
    assert str(failure).startswith(message)


def test_generate_needs_a_check_that_reads_the_node_project():
    """ESLint and Prettier run from npm, but read no Node project."""
    failure = refused(resolve, parsed(manifest(("hygiene", "typescript"))), POLICY)
    assert (failure.code, str(failure), failure.next_step) == (
        "unused_generate",
        "node.generate makes files for the checks that read the Node project, but "
        "no selected capability runs one.",
        "Select a capability with such a check, such as typescript-types, or remove "
        "[node] from gateseal.toml. Then run gateseal configure.",
    )


def configuration(root):
    return json.loads((root / CONFIG).read_bytes())


def install_hook(root):
    own = configuration(root)["repos"][0]["hooks"]
    return next(hook for hook in own if hook["id"] == INSTALL)


def node_project(tmp_path):
    """Return a worktree of an npm project, configured for typescript-types."""
    root = worktree(tmp_path)
    for name in ("package.json", "package-lock.json"):
        (root / name).write_text("{}")
    configure(root, ["hygiene", "typescript-types"])
    return root


def add_generate(root):
    (root / MANIFEST).write_text((root / MANIFEST).read_text() + GENERATE)
    return configure(root)


@pytest.mark.parametrize(
    "program", ["./prisma", "/usr/bin/prisma", "bin\\\\prisma", "..", ".bin"]
)
def test_configure_stops_when_the_program_is_a_path(tmp_path, program):
    root = node_project(tmp_path)
    before = tracked(root)
    (root / MANIFEST).write_text(
        (root / MANIFEST).read_text() + f'\n[node]\ngenerate = ["{program}"]\n'
    )
    failure = refused(configure, root)
    assert (failure.code, str(failure), failure.next_step) == (
        "invalid_field",
        "node.generate must start with the name of a program from the project's "
        "packages, such as prisma, not a path.",
        NEXT_STEPS["invalid_field"],
    )
    assert {**tracked(root), MANIFEST: before[MANIFEST]} == before


def test_the_step_runs_after_the_install_and_before_tsc_in_its_stages(tmp_path):
    """The gate runs the ci stage's hooks of the same configuration."""
    root = node_project(tmp_path)
    add_generate(root)
    hooks = [
        hook
        for repository in configuration(root)["repos"]
        for hook in repository["hooks"]
    ]
    names = [hook.get("alias", hook["id"]) for hook in hooks]
    assert names.index(INSTALL) < names.index("tsc")
    assert install_hook(root) == {
        "id": INSTALL,
        "args": ["prisma", "generate", "--schema=db/schema.prisma"],
        "stages": ["pre-push", "manual"],
    }
    assert hooks[names.index("tsc")]["stages"] == ["pre-push", "manual"]


def test_changing_generate_changes_the_files_and_removing_it_restores_them(tmp_path):
    root = node_project(tmp_path)
    before = tracked(root)
    assert add_generate(root)[0] == (LOCK, CONFIG)
    first = tracked(root)
    (root / MANIFEST).write_text(first[MANIFEST].decode().replace("db/", ""))
    assert configure(root)[0] == (LOCK, CONFIG)
    assert install_hook(root)["args"][-1] == "--schema=schema.prisma"
    assert tracked(root)[LOCK] != first[LOCK]
    (root / MANIFEST).write_bytes(before[MANIFEST])
    assert configure(root)[0] == (LOCK, CONFIG)
    assert tracked(root) == before


@pytest.mark.parametrize(
    "drift",
    [lambda text: text.replace("db/", ""), lambda text: text.replace(GENERATE, "")],
    ids=["changed", "removed"],
)
def test_a_generate_that_configure_did_not_compile_fails_the_check(tmp_path, drift):
    """gateseal check and the gate load the Lock this way."""
    root = node_project(tmp_path)
    add_generate(root)
    (root / MANIFEST).write_text(drift((root / MANIFEST).read_text()))
    assert refused(lock.load, root, preparation(root)).code == "lock_mismatch"


def test_a_configuration_without_the_step_fails_the_check(tmp_path):
    root = node_project(tmp_path)
    add_generate(root)
    edited = configuration(root)
    hooks = edited["repos"][0]["hooks"]
    next(hook for hook in hooks if hook["id"] == INSTALL).pop("args")
    (root / CONFIG).write_text(json.dumps(edited))
    assert refused(lock.load, root, preparation(root)).code == "ownership_conflict"
