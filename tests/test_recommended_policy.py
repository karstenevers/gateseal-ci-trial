"""The recommended policy, which gateseal policy init copies."""

import json
import re
import tomllib

import pytest
from gateseal.policy import bundled_root, load_policy_tree, recommended_root

HYGIENE = [
    "trailing-whitespace",
    "end-of-file-fixer",
    "mixed-line-ending",
    "check-json",
    "check-yaml",
    "check-toml",
    "check-merge-conflict",
    "check-added-large-files",
    "check-case-conflict",
    "check-symlinks",
    "destroyed-symlinks",
    "detect-private-key",
    "check-executables-have-shebangs",
    "check-shebang-scripts-are-executable",
]
STRICT = {
    "--strict",
    "--noImplicitAny",
    "--noImplicitThis",
    "--strictNullChecks",
    "--strictFunctionTypes",
    "--strictBindCallApply",
    "--strictPropertyInitialization",
    "--strictBuiltinIteratorReturn",
    "--useUnknownInCatchVariables",
    "--alwaysStrict",
    "--noUncheckedIndexedAccess",
}
"""Each strict check by its own flag, because tsconfig.json can turn each off.
The hook also ends with --noCheck false, against noCheck in tsconfig.json."""


def recommended():
    return load_policy_tree(recommended_root())


def test_hygiene_runs_the_fourteen_file_checks():
    hooks = recommended().tools["pre-commit-hooks"].use.hooks
    assert [hook.id for hook in hooks] == HYGIENE


@pytest.mark.parametrize(
    "path,checked",
    [
        ("package.json", True),
        ("data/tsconfig-notes.json", True),
        ("tsconfig.json", False),
        ("web/tsconfig.build.json", False),
        ("jsconfig.json", False),
        (".vscode/settings.json", False),
        (".devcontainer/devcontainer.json", False),
        (".devcontainer.json", False),
    ],
)
def test_check_json_leaves_out_the_files_that_hold_comments(path, checked):
    hooks = {
        hook.id: hook for hook in recommended().tools["pre-commit-hooks"].use.hooks
    }
    exclude = hooks["check-json"].exclude
    assert exclude is not None
    assert (re.search(exclude, path) is None) is checked


def test_tsc_runs_with_every_strict_flag():
    [hook] = recommended().tools["tsc-strict"].use.hooks
    assert set(hook.args) >= STRICT
    assert hook.args[-2:] == ("--noCheck", "false")


def test_both_shipped_policies_review_and_lock_the_same_versions():
    """A version bump of one policy without the other fails here."""
    reviews, locks = [], []
    for root, tsc in ((recommended_root(), "tsc-strict"), (bundled_root(), "tsc")):
        policy = tomllib.loads((root / "policy.toml").read_text())
        tools = {
            name: (table["pin"], table["reviewed"], table.get("packages"))
            for capability in policy["capabilities"].values()
            for name, table in capability["tools"].items()
        }
        lock = json.loads((root / "policy.lock").read_bytes())
        tools["tsc"] = tools.pop(tsc)
        lock["components"]["tsc"] = lock["components"].pop(tsc)
        reviews.append((policy["minimum_compiler"], policy["node"], tools))
        locks.append(lock)
    assert reviews[0] == reviews[1]
    assert locks[0] == locks[1]
