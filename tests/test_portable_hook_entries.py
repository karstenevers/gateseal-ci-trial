"""Hook entries of Built-in Tools have no part that runs only on Unix.

A hook entry starts a program directly: no shell, no env and no absolute Unix
path.
"""

import shlex

import yaml
from conftest import PIN
from gateseal.lock import compile_outputs
from gateseal.manifest import BundledSource, parse_manifest, render, resolve
from gateseal.policy import load_bundled_policy, load_policy_tree, recommended_root
from gateseal.tools import built_in_tools

SHELLS = frozenset({"sh", "ash", "bash", "dash", "ksh", "zsh", "csh", "tcsh", "fish"})


def unix_only(word):
    """Return whether word is env, a shell, or an absolute Unix path."""
    path = word.startswith("/") or word.partition("=")[2].startswith("/")
    return path or word in SHELLS or word == "env"


def refusals(entries):
    """Return a message for each Unix-only word of entries.

    entries holds (tool, hook, words) for every hook, its entry's words and then
    its args.
    """
    return [
        f"The {hook} hook of {tool} names {word!r}, which runs only on Unix. A "
        "hook entry must start a program directly, with no shell, no env and no "
        "Unix path."
        for tool, hook, command in entries
        for word in filter(unix_only, command)
    ]


def built_in_entries():
    """Return (tool, hook, words) for each hook that configure writes.

    The two shipped policies' every capability together select every hook of
    every Built-in Tool. A hook of a pre-commit repository has no entry,
    because its repository holds it, but it can have args.
    """
    tools = {
        hook: name
        for name, definition in built_in_tools().items()
        for hook in definition.hooks
    }
    hooks = {}
    for policy in (load_bundled_policy(), load_policy_tree(recommended_root())):
        source = BundledSource(policy.release)
        manifest = parse_manifest(render(tuple(policy.capabilities), source))
        config = yaml.safe_load(
            compile_outputs(resolve(manifest, policy), PIN, source)[
                ".pre-commit-config.yaml"
            ]
        )
        hooks |= {
            hook.get("alias", hook["id"]): hook
            for repository in config["repos"]
            for hook in repository["hooks"]
        }
    assert set(tools) <= set(hooks), (
        "the shipped policies run every hook of every Built-in Tool"
    )
    return [
        (tools[name], name, words(hook))
        for name, hook in hooks.items()
        if name in tools
    ]


def words(hook):
    return [*shlex.split(hook.get("entry", "")), *hook.get("args", [])]


def test_built_in_hook_entries_hold_no_unix_only_word():
    assert refusals(built_in_entries()) == []


def test_each_unix_only_word_fails():
    hooks = {
        ("shellcheck", "shellcheck"): {"entry": "csh -c 'shellcheck \"$@\"' --"},
        ("ruff", "ruff-check"): {"args": ["--config=/etc/ruff.toml"]},
        ("prettier", "prettier"): {"entry": "mise exec node -- /bin/sh -c s prettier"},
        ("prettier", "prettier-check"): {"entry": "prettier --ignore-path /dev/null"},
        ("deptry", "deptry"): {"entry": "env A=1 uv run -- env B=2 deptry ."},
        ("pyright", "pyright"): {"args": ["pyright", "--with", "pyright==1.1"]},
    }
    entries = [(tool, hook, words(value)) for (tool, hook), value in hooks.items()]
    reason = (
        "which runs only on Unix. A hook entry must start a program directly, with "
        "no shell, no env and no Unix path."
    )
    assert refusals(entries) == [
        f"The shellcheck hook of shellcheck names 'csh', {reason}",
        f"The ruff-check hook of ruff names '--config=/etc/ruff.toml', {reason}",
        f"The prettier hook of prettier names '/bin/sh', {reason}",
        f"The prettier-check hook of prettier names '/dev/null', {reason}",
        f"The deptry hook of deptry names 'env', {reason}",
        f"The deptry hook of deptry names 'env', {reason}",
    ]
