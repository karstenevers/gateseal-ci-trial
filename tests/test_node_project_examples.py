"""The node-project examples that the docs publish are policies that tests lock.

docs/add-a-tool.md's tsc-app definition and table are files that these tests
write into a team policy, beside a typescript-types table and a version
exception for it. A fake upstream answers where gateseal policy lock
would ask nodejs.org and npm.
"""

import json
import tomllib

from doc_examples import example
from gateseal import authoring
from gateseal.policy import load_policy_tree
from node_policy import VERSION, lock_records, lockfile
from node_project_policy import (
    HEADER,
    TYPESCRIPT,
    registry,  # noqa: F401
)
from test_npm_package import GENERATED
from test_team_tools import consumer, team

APP_DEFINITION = example("add-a-tool.md", "policy file: tools/tsc-app.toml")
APP_TABLE = example("add-a-tool.md", "policy tables: tsc-app")
TYPES_TABLE = """\
[capabilities.typescript-types.tools.tsc]
pin = "6.0.3"
reviewed = ["6.0.3", "7.0.2", "5.9.3"]
"""
EXCEPTION = """\
[exceptions.tsc]
version = "7.0.2"
reason = "Check types with the faster native compiler."
review_by = 2027-03-01
"""


def policy_root(tmp_path, table, files=None):
    """Write a team policy of HEADER and table, with only the files it names."""
    files = {
        "rules/gitleaks.toml": None,
        "tools/yamllint.toml": None,
        "tools/gitleaks.toml": None,
    } | (files or {})
    return team(tmp_path, f"{HEADER}\n{table}", files)


def app_policy(tmp_path):
    return policy_root(tmp_path, APP_TABLE, {"tools/tsc-app.toml": APP_DEFINITION})


def own_hooks(locked):
    config = json.loads(locked.snapshot.outputs[".pre-commit-config.yaml"])
    return config["repos"][0]["hooks"], {
        hook.get("alias", hook["id"]): hook
        for repo in config["repos"][1:]
        for hook in repo["hooks"]
    }


def test_the_tsc_app_example_locks_its_typescript_package(tmp_path, registry):  # noqa: F811
    root = app_policy(tmp_path)
    assert authoring.lock(root).code == "locked"
    assert authoring.check(root).code == "consistent"
    components = lock_records(root)
    compiler = {"typescript": TYPESCRIPT}
    assert components["tsc-app"] == {
        "versions": {TYPESCRIPT: {"lockfile": lockfile(compiler)}}
    }
    assert registry.resolved == [compiler]


def test_the_tsc_app_example_runs_at_a_push_after_the_install(tmp_path, registry):  # noqa: F811
    root = app_policy(tmp_path)
    authoring.lock(root)
    policy = load_policy_tree(root)
    locked, compiled = consumer(policy, ("app-types",))
    own, hooks = own_hooks(locked)
    assert own[-1] == {
        "id": "gateseal-node-packages",
        "stages": ["pre-push", "manual"],
    }
    assert hooks["tsc-app"] == {
        "id": "gateseal-npm-tool",
        "alias": "tsc-app",
        "name": "Check the types of the app with tsc",
        "stages": ["pre-push", "manual"],
        "always_run": True,
        "pass_filenames": False,
        "exclude": GENERATED,
        "args": [
            *("tsc-app", "tsc"),
            *("--noEmit", "--project", "tsconfig.app.json", "--strict"),
        ],
    }
    assert compiled["native_artifacts"]["node"]["version"] == VERSION


def test_the_tsc_exception_selects_a_version_that_the_table_reviews(
    tmp_path,
    registry,  # noqa: F811
):
    root = policy_root(tmp_path, TYPES_TABLE)
    authoring.lock(root)
    policy = load_policy_tree(root)
    _, compiled = consumer(policy, ("typescript-types",), f"\n{EXCEPTION}")
    wanted = tomllib.loads(EXCEPTION)["exceptions"]["tsc"]["version"]
    assert compiled["components"]["tsc"]["version"] == wanted
