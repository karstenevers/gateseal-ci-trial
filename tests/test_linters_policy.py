"""A team lints scripts, Dockerfiles, workflows, spelling and YAML style.

A release of a team policy adds the linters that docs/add-a-tool.md shows:
ShellCheck, shfmt, hadolint, actionlint, codespell and yamllint. A consumer
selects them and commits a file with a defect for each, then a clean one. The
repository's own configuration files try to turn the checks off. The first
commit clones each hook repository from GitHub, and four of the builds
download the tool's release binary.
"""

import json
import os
import subprocess

import pytest
from conftest import on_machine
from installation import clone, success
from linters_policy import REVISIONS, add_linters, components
from stand_ins import program
from team_policy import URL, environment, git, publish

pytestmark = pytest.mark.integration

REPOSITORY_SETTINGS = {
    ".shellcheckrc": "disable=SC2086\n",
    ".editorconfig": "root = true\n\n[*]\nindent_style = tab\n",
    ".hadolint.yaml": "ignored:\n  - DL3006\n",
    ".github/actionlint.yaml": "paths:\n  '**':\n    ignore:\n      - '.+'\n",
    ".yamllint": "rules:\n  colons: disable\n",
}
"""Files that turn each defect below into a pass when a tool reads them."""

WORKFLOW = (
    "on: push\n"
    "jobs:\n"
    "  build:\n"
    "    runs-on: {runner}\n"
    "    steps:\n"
    "      - run: echo $GITHUB_REF\n"
)
"""A workflow whose script has an unquoted variable, which ShellCheck reports."""

CASES = {
    "shellcheck": (
        "deploy.sh",
        "#!/bin/sh\necho $1\n",
        '#!/bin/sh\necho "$1"\n',
        "SC2086",
    ),
    "shfmt": (
        "format.sh",
        "#!/bin/sh\nif true; then\n\techo yes\nfi\n",
        "#!/bin/sh\nif true; then\n  echo yes\nfi\n",
        "files were modified by this hook",
    ),
    "hadolint": (
        "Dockerfile",
        "FROM debian\n",
        "FROM debian:13.2\n",
        "DL3006",
    ),
    "actionlint": (
        ".github/workflows/build.yml",
        WORKFLOW.format(runner="ubuntu-latest-typo"),
        WORKFLOW.format(runner="ubuntu-latest"),
        '"ubuntu-latest-typo" is unknown',
    ),
    "codespell": (
        "notes.txt",
        "Teh answer is wit us.\n",
        "The answer is wit us.\n",
        "Teh ==> The",
    ),
    "yamllint": (
        "settings.yaml",
        "name:  value\n",
        f"name: value\nlong: {'a' * 150}\n",
        "too many spaces after colon (colons)",
    ),
}
"""Each tool's file, its content with a defect and without, and the report."""


@pytest.fixture(scope="module")
def linted(installed, tmp_path_factory):
    """A consumer of the how-to's linters, and its environment."""
    origin = tmp_path_factory.mktemp("linters policy") / "gateseal-policy"
    origin.mkdir()
    git(origin, "init", "--initial-branch=main")
    publish(origin, "v1", add_linters)
    root = tmp_path_factory.mktemp("linters consumer")
    env = environment(installed, origin)
    with on_machine(installed):
        consumer = clone(root / "origin", root / "consumer")
        installed.cli(
            consumer,
            "configure",
            *("--capability", "shell", "--capability", "docker"),
            *("--capability", "actions", "--capability", "spelling"),
            *("--capability", "yaml"),
            *("--policy", URL, "--policy-path", "policy", "--policy-tag", "v1"),
            env=env,
        )
        for name, text in REPOSITORY_SETTINGS.items():
            (consumer / name).parent.mkdir(exist_ok=True)
            (consumer / name).write_text(text)
        success(["git", "add", "-A"], consumer)
        success(["git", "commit", "-m", "Lint scripts and workflows"], consumer, env)
    return consumer, env


def commit(consumer, env, name, content):
    (consumer / name).parent.mkdir(parents=True, exist_ok=True)
    (consumer / name).write_text(content)
    success(["git", "add", name], consumer)
    result = subprocess.run(
        ["git", "commit", "-m", f"Add {name}"],
        cwd=consumer,
        env=env,
        capture_output=True,
        text=True,
    )
    return result, result.stdout + result.stderr


def test_status_names_each_linter_team_defined(installed, linted):
    consumer, env = linted
    result = installed.cli(consumer, "status", env=env)
    notes = [d["message"] for d in result["diagnostics"] if d["category"] == "tool"]
    assert notes == [
        f"Tool {name} {REVISIONS[name][0]} for {capability}: team-defined, "
        "pre-commit-repository; it carries the tool-specific guarantees only "
        "as far as its definition's arguments declare them."
        for capability, name in (
            ("shell", "shellcheck"),
            ("shell", "shfmt"),
            ("docker", "hadolint"),
            ("actions", "actionlint"),
            ("spelling", "codespell"),
            ("yaml", "yamllint"),
        )
    ]
    lock = json.loads((consumer / "gateseal.lock").read_bytes())
    assert {name: lock["components"][name]["revision"] for name in REVISIONS} == {
        name: revision for name, (_, revision) in REVISIONS.items()
    }


@pytest.mark.parametrize("tool", CASES)
def test_a_commit_stops_at_a_defect_and_takes_the_clean_file(linted, tool):
    consumer, env = linted
    name, defect, clean, report = CASES[tool]
    result, output = commit(consumer, env, name, defect)
    assert result.returncode == 1, output
    assert f"- hook id: {tool}\n" in output, output
    assert report in output, output
    result, output = commit(consumer, env, name, clean)
    assert result.returncode == 0, output


def test_actionlint_starts_no_shellcheck_from_path(linted, tmp_path):
    """A shellcheck first on PATH fails, so the commit passes only without it."""
    consumer, env = linted
    name, _, clean, _ = CASES["actionlint"]
    program(tmp_path / "shellcheck", "warn('the PATH shellcheck ran')\nsys.exit(97)\n")
    env = dict(env, PATH=f"{tmp_path}{os.pathsep}{env['PATH']}")
    result, output = commit(consumer, env, name, clean + "# checked again\n")
    assert result.returncode == 0, output


@pytest.mark.network
def test_policy_lock_reviews_the_linters_from_github(installed, tmp_path):
    """Lock the how-to's policy from GitHub."""
    policy = tmp_path / "policy"
    installed.cli(tmp_path, "policy", "init", str(policy))
    add_linters(policy, locked=False)
    installed.cli(tmp_path, "policy", "lock", str(policy))
    lock = json.loads((policy / "policy.lock").read_bytes())
    assert {name: lock["components"][name] for name in REVISIONS} == components()
    assert installed.cli(tmp_path, "policy", "check", str(policy))["code"] == (
        "consistent"
    )
