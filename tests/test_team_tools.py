"""A team's policy defines its capabilities and adds its own tools.

Each test writes a policy directory as its authors edit it, then runs gateseal
policy lock, add, pin and check, or what a consumer's configure and commit
compile from the policy. A fake upstream serves tags and release files from
dictionaries, where gateseal policy lock and add would reach GitHub.
"""

import hashlib
import json
import subprocess
from pathlib import Path

import pytest
from conftest import PIN, stand_in_worktree
from gateseal import authoring, checks, upgrade
from gateseal.ci import Scope
from gateseal.diagnostics import GatesealError
from gateseal.hook_results import hook_results
from gateseal.lock import Locked, Snapshot, compile_lock, compile_outputs, describe
from gateseal.manifest import BundledSource, parse_manifest, render, resolve
from gateseal.policy import (
    bundled_root,
    content_stream,
    load_policy_stream,
    load_policy_tree,
)
from gateseal.processes import Timed

HOOKS = "https://github.com/pre-commit/pre-commit-hooks"
RUFF = "https://github.com/astral-sh/ruff-pre-commit"
YAMLLINT = "https://github.com/adrienverge/yamllint"
GITLEAKS = "https://github.com/gitleaks/gitleaks"
CAVEAT = (
    "; it carries the tool-specific guarantees only as far as its definition's "
    "arguments declare them."
)
COMMIT = "c0ffee" + "0" * 34

POLICY = """\
schema = 6
release = "team-1"
minimum_compiler = "0.1.0"

[capabilities.hygiene.tools.pre-commit-hooks]
hook_ids = ["check-yaml"]
pin = "6.0.0"
reviewed = ["6.0.0"]

[capabilities.hygiene.tools.yamllint]
pin = "1.37.1"
reviewed = ["1.37.1"]

[capabilities.hygiene.choices]
exclude = []

[capabilities.secrets.tools.gitleaks]
configuration = "rules/gitleaks.toml"
pin = "8.30.0"
reviewed = ["8.30.0"]
"""

YAMLLINT_TABLE = (
    '[capabilities.hygiene.tools.yamllint]\npin = "1.37.1"\nreviewed = ["1.37.1"]\n\n'
)
GITLEAKS_TABLE = (
    '[capabilities.secrets.tools.gitleaks]\nconfiguration = "rules/gitleaks.toml"\n'
    'pin = "8.30.0"\nreviewed = ["8.30.0"]\n'
)


def hook_tool(repository, hook, extra=""):
    """Return a pre-commit-repository definition with one plain hook."""
    return f"""\
kind = "pre-commit-repository"
stages = ["commit", "run", "ci"]
scope = "files"
{extra}
[source]
repository = "{repository}"
tag = "v{{version}}"

[hooks.{hook}]
name = "{hook} check"
args = ["--strict"]
output = "plain"
"""


GITLEAKS_TOOL = """\
kind = "release-binary"
stages = ["commit", "run", "ci"]
scope = "files"

[source]
repository = "https://github.com/gitleaks/gitleaks"
tag = "v{version}"
archive = "gitleaks_{version}_{platform}.tar.gz"
checksums = "gitleaks_{version}_checksums.txt"

[source.platforms]
linux-x64 = "linux_x64"
macos-arm64 = "darwin_arm64"

[configuration]
format = "toml"

[executable]
name = "gitleaks"

[files.report]
extension = "tmpl"
content = '''
{{ range . }}{{ .File }}:{{ .StartLine }}:{{ .StartColumn }}: {{ .RuleID }}
{{ end }}'''

[hooks.gitleaks]
name = "Detect secrets with Gitleaks"
args = ["dir", "--config", "{configuration}", "--redact", "--report-path", "-"]
output = "concise"

[history]
args = ["git", "--config", "{configuration}", "--redact", "--log-opts={range}"]
"""

GITLEAKS_RULES = 'title = "Team secret rules"\n'


class Upstream:
    """Tags and release files as gateseal policy lock reads them."""

    def __init__(self):
        lock = json.loads((bundled_root() / "policy.lock").read_bytes())
        hooks = lock["components"]["pre-commit-hooks"]["versions"]
        self.tags = {(HOOKS, f"v{v}"): r["revision"] for v, r in hooks.items()}
        self.tags[YAMLLINT, "v1.37.1"] = COMMIT
        self.files = {}
        self.release("8.30.0")

    def release(self, version):
        base = f"{GITLEAKS}/releases/download/v{version}/"
        lines = []
        for platform in ("linux_arm64", "linux_x64", "darwin_arm64"):
            name = f"gitleaks_{version}_{platform}.tar.gz"
            self.files[base + name] = name.encode()
            lines.append(f"{hashlib.sha256(name.encode()).hexdigest()}  {name}")
        self.files[base + f"gitleaks_{version}_checksums.txt"] = "\n".join(
            lines
        ).encode()

    def tagged(self, repository, tag):
        return self.tags.get((repository, tag))

    def download(self, url):
        return self.files.get(url)


@pytest.fixture
def upstream(monkeypatch):
    fake = Upstream()
    monkeypatch.setattr(authoring, "Releases", lambda git, scratch, rerun: fake)
    return fake


def team(tmp_path, policy=POLICY, files=None):
    """Write a team policy, with files replacing its files by name or None."""
    root = tmp_path / "policy"
    written = {
        "policy.toml": policy,
        "rules/gitleaks.toml": GITLEAKS_RULES,
        "tools/yamllint.toml": hook_tool(YAMLLINT, "yamllint"),
        "tools/gitleaks.toml": GITLEAKS_TOOL,
    } | (files or {})
    for name, text in written.items():
        if text is not None:
            (root / name).parent.mkdir(parents=True, exist_ok=True)
            (root / name).write_text(text)
    return root


def consumer(policy, capabilities, extra=""):
    """Return what configure compiles for capabilities: selection and Lock."""
    source = BundledSource(policy.release)
    manifest = render(capabilities, source) + extra.encode()
    selection = resolve(parse_manifest(manifest), policy)
    lock = compile_lock(manifest, source, policy, PIN, selection)
    outputs = compile_outputs(selection, PIN, source)
    snapshot = Snapshot(manifest, b"", outputs)
    return Locked(Path(), policy, PIN, snapshot, source, selection), lock


def test_team_tools_lock_add_pin_and_check_like_built_in_tools(tmp_path, upstream):
    root = team(tmp_path)
    locked = authoring.lock(root)
    assert (locked.code, locked.changed) == ("locked", ("policy.lock",))
    components = json.loads((root / "policy.lock").read_bytes())["components"]
    assert components["yamllint"] == {"versions": {"1.37.1": {"revision": COMMIT}}}
    archive = "gitleaks_8.30.0_darwin_arm64.tar.gz"
    assert components["gitleaks"]["versions"]["8.30.0"]["platforms"]["macos-arm64"] == {
        "executable": "gitleaks",
        "sha256": hashlib.sha256(archive.encode()).hexdigest(),
        "url": f"{GITLEAKS}/releases/download/v8.30.0/{archive}",
    }
    upstream.release("8.31.0")
    added = authoring.add(root, "gitleaks", "8.31.0")
    assert (added.code, added.changed) == ("added", ("policy.toml", "policy.lock"))
    assert "gateseal policy pin gitleaks 8.31.0" in added.next_steps[0]
    assert authoring.pin(root, "gitleaks", "8.31.0").code == "pinned"
    upstream.tags[YAMLLINT, "v1.38.0"] = "f" * 40
    assert authoring.add(root, "yamllint", "1.38.0").code == "added"
    assert authoring.check(root).code == "consistent"
    policy = load_policy_tree(root)
    assert {name: (t.pin, sorted(t.versions)) for name, t in policy.tools.items()} == {
        "pre-commit-hooks": ("6.0.0", ["6.0.0"]),
        "yamllint": ("1.37.1", ["1.37.1", "1.38.0"]),
        "gitleaks": ("8.31.0", ["8.30.0", "8.31.0"]),
    }
    assert {"tools/gitleaks.toml", "tools/yamllint.toml"} <= {
        asset.path for asset in policy.assets
    }
    assert load_policy_stream(content_stream(policy.assets)) == policy


def test_a_consumer_compiles_and_labels_team_tools(tmp_path, upstream):
    root = team(tmp_path)
    authoring.lock(root)
    policy = load_policy_tree(root)
    locked, lock = consumer(policy, ("hygiene", "secrets"))
    assert lock["components"]["yamllint"] == {
        "repository": YAMLLINT,
        "version": "1.37.1",
        "revision": COMMIT,
        "hook_ids": ["yamllint"],
    }
    assert set(lock["components"]) == {"pre-commit-hooks", "yamllint"}
    assert set(lock["native_artifacts"]) == {"gitleaks"}
    outputs = locked.snapshot.outputs
    config = json.loads(outputs[".pre-commit-config.yaml"])
    assert [repository["repo"] for repository in config["repos"]] == [
        PIN.repository,
        HOOKS,
        YAMLLINT,
        "local",
    ]
    assert outputs[".gateseal/gitleaks.toml"] == GITLEAKS_RULES.encode()
    assert ".gateseal/gitleaks-report.tmpl" in outputs
    assert [note.message for note in describe(locked) if note.category == "tool"] == [
        "Tool pre-commit-hooks 6.0.0 for hygiene: built-in, pre-commit-repository.",
        "Tool yamllint 1.37.1 for hygiene: team-defined, pre-commit-repository"
        + CAVEAT,
        "Tool gitleaks 8.30.0 for secrets: team-defined, release-binary" + CAVEAT,
    ]


RUN = """\
check yaml...............................................................Passed
yamllint check...........................................................Failed
- hook id: yamllint
- exit code: 1

config.yaml:1:1: [error] syntax error (syntax)
Detect secrets with Gitleaks.............................................Failed
- hook id: gitleaks
- exit code: 1

keys.env:2:7: team-token (A team token)
"""


def test_only_a_concise_team_hook_reports_findings(tmp_path, upstream):
    root = team(tmp_path)
    authoring.lock(root)
    locked, _ = consumer(load_policy_tree(root), ("hygiene", "secrets"))
    results = hook_results(RUN, locked.selection.hooks, "run")
    assert [
        (r["category"], r["tool"], r["origin"], r.get("status"), r.get("file"))
        for r in results
    ] == [
        ("hook", "pre-commit-hooks", "built-in", "passed", None),
        ("hook", "yamllint", "team-defined", "failed", None),
        ("hook", "gitleaks", "team-defined", "failed", None),
        ("finding", "gitleaks", "team-defined", None, "keys.env"),
    ]
    assert results[-1]["rule"] == "team-token"


def test_a_team_history_scan_names_its_origin(tmp_path, upstream, monkeypatch):
    root = team(tmp_path)
    authoring.lock(root)
    locked, _ = consumer(load_policy_tree(root), ("hygiene", "secrets"))

    def execute_timed(command, root, env):
        if command[:2] == ["mise", "--no-config"] and "gitleaks" in command:
            line = f"leak.env:3:1: team-token (A team token) in commit {'a' * 40}\n"
            found = subprocess.CompletedProcess(command, 1, line.encode(), b"")
            return Timed(found, 0, ())
        return Timed(subprocess.CompletedProcess(command, 0, b"", b""), 0, ())

    monkeypatch.setattr(checks.setup, "installed_pre_commit_python", lambda: "/python")
    monkeypatch.setattr(checks.fetch, "fetch", lambda locked, python: ())
    monkeypatch.setattr(checks, "execute_timed", execute_timed)
    result = checks.gate(
        stand_in_worktree(locked.root), locked, Scope(None, "a..b", None, "Scanned.")
    )
    assert result.code == "checks_failed"
    assert [
        (entry["category"], entry["tool"], entry["origin"], entry.get("file"))
        for entry in result.entries[1:]
    ] == [
        ("history", "gitleaks", "team-defined", None),
        ("finding", "gitleaks", "team-defined", "leak.env"),
    ]


@pytest.mark.parametrize(
    "old,new,field",
    [
        ('kind = "release-binary"', 'kind = "node-package"', "kind"),
        ('"run", "ci"]', '"run", "ci", "push"]', "stages"),
        ('scope = "files"', 'scope = "workspace"', "scope"),
        ('output = "concise"', 'output = "sarif"', "hooks.gitleaks.output"),
        ('format = "toml"', 'format = "yaml"', "configuration.format"),
    ],
)
def test_an_unknown_value_in_a_team_definition_fails_before_any_write(
    tmp_path, upstream, old, new, field
):
    assert old in GITLEAKS_TOOL
    root = team(
        tmp_path, files={"tools/gitleaks.toml": GITLEAKS_TOOL.replace(old, new)}
    )
    with pytest.raises(GatesealError) as failure:
        authoring.lock(root)
    assert failure.value.code == "unsupported_tool_definition"
    assert str(failure.value).startswith(f"tools/gitleaks.toml: tools.gitleaks.{field}")
    assert "Raise minimum_compiler in policy.toml" in failure.value.next_step
    assert not (root / "policy.lock").exists()


def test_a_built_in_name_is_reserved(tmp_path, upstream):
    copy = (bundled_root().parent / "tools/pre-commit-hooks.tool.toml").read_text()
    root = team(tmp_path, files={"tools/pre-commit-hooks.toml": copy})
    with pytest.raises(GatesealError) as failure:
        authoring.lock(root)
    assert failure.value.code == "reserved_tool_name"
    assert "copy its definition to tools/<new name>.toml" in failure.value.next_step
    assert not (root / "policy.lock").exists()


@pytest.mark.parametrize("name", ["pre-commit", "python"])
def test_the_compiler_runtimes_names_are_reserved(tmp_path, upstream, name):
    policy = POLICY.replace("tools.yamllint]", f"tools.{name}]")
    root = team(tmp_path, policy, {f"tools/{name}.toml": hook_tool(YAMLLINT, "x")})
    with pytest.raises(GatesealError) as failure:
        authoring.lock(root)
    assert failure.value.code == "reserved_tool_name"
    assert "name the Compiler Runtime" in str(failure.value)


def test_a_tool_neither_gateseal_nor_the_policy_defines_is_unknown(tmp_path):
    root = team(tmp_path, files={"tools/yamllint.toml": None})
    with pytest.raises(GatesealError) as failure:
        authoring.lock(root)
    assert failure.value.code == "unknown_tool"
    assert str(failure.value) == (
        "The policy names the tool yamllint, but gateseal has no built-in tool "
        "yamllint and the policy has no tools/yamllint.toml."
    )


@pytest.mark.parametrize(
    "old,new,claim",
    [
        ("[hooks.yamllint]", "[hooks.check-yaml]", "hook ID"),
        ('name = "yamllint check"', 'name = "check yaml"', "hook name"),
    ],
)
def test_a_policys_tools_claim_distinct_hooks(tmp_path, old, new, claim):
    definition = hook_tool(YAMLLINT, "yamllint")
    assert old in definition
    root = team(tmp_path, files={"tools/yamllint.toml": definition.replace(old, new)})
    with pytest.raises(GatesealError) as failure:
        authoring.lock(root)
    assert failure.value.code == "duplicate_identifier"
    assert f"pre-commit-hooks and yamllint both claim the {claim}" in str(failure.value)


def test_a_tool_may_take_a_hook_that_another_tool_leaves_out(tmp_path, upstream):
    """pre-commit-hooks defines check-json, but this policy runs only its check-yaml."""
    definition = hook_tool(YAMLLINT, "yamllint")
    definition = definition.replace("[hooks.yamllint]", "[hooks.check-json]")
    definition = definition.replace('name = "yamllint check"', 'name = "check json"')
    root = team(tmp_path, files={"tools/yamllint.toml": definition})
    authoring.lock(root)
    hooks = load_policy_tree(root).tools["yamllint"].use.hooks
    assert [(hook.id, hook.name) for hook in hooks] == [("check-json", "check json")]


@pytest.mark.parametrize(
    "old,new,claim",
    [
        ("[hooks.yamllint]", "[hooks.gateseal-check]", "hook ID 'gateseal-check'"),
        (
            'name = "yamllint check"',
            'name = "Install the Node project\'s packages from its lockfile"',
            'hook name "Install the Node project\'s packages from its lockfile"',
        ),
    ],
)
def test_a_policys_tools_leave_gateseals_own_hooks_alone(tmp_path, old, new, claim):
    definition = hook_tool(YAMLLINT, "yamllint")
    assert old in definition
    root = team(tmp_path, files={"tools/yamllint.toml": definition.replace(old, new)})
    with pytest.raises(GatesealError) as failure:
        authoring.lock(root)
    assert failure.value.code == "duplicate_identifier"
    assert f"gateseal's own hooks and yamllint both claim the {claim}" in str(
        failure.value
    )


@pytest.mark.parametrize(
    "old,new,code",
    [
        (
            GITLEAKS_TABLE,
            YAMLLINT_TABLE.replace("hygiene", "secrets") + GITLEAKS_TABLE,
            "duplicate_identifier",
        ),
        (GITLEAKS_TABLE, "[capabilities.secrets]\ntools = {}\n", "invalid_field"),
        (
            YAMLLINT_TABLE,
            YAMLLINT_TABLE.replace("pin", 'hook_ids = ["ruff"]\npin'),
            "unsupported_hook",
        ),
        ('hook_ids = ["check-yaml"]', 'hook_ids = ["yamllint"]', "unsupported_hook"),
    ],
    ids=[
        "tool in two capabilities",
        "no tools",
        "hook of another tool",
        "hook of another tool in hygiene",
    ],
)
def test_policy_structure_is_validated(tmp_path, upstream, old, new, code):
    assert old in POLICY
    root = team(tmp_path, POLICY.replace(old, new, 1))
    with pytest.raises(GatesealError) as failure:
        authoring.lock(root)
    assert failure.value.code == code
    assert not (root / "policy.lock").exists()


def test_a_policy_defines_at_least_one_capability(tmp_path):
    root = team(tmp_path, POLICY.split("\n\n")[0] + "\n\n[capabilities]\n")
    with pytest.raises(GatesealError) as failure:
        authoring.lock(root)
    assert failure.value.code == "invalid_field"
    assert "no capability" in str(failure.value)


def test_a_policy_without_hygiene_compiles_a_selection_of_secrets(tmp_path, upstream):
    policy = POLICY.replace("[capabilities.hygiene.choices]\nexclude = []\n\n", "")
    policy = policy.replace("[capabilities.hygiene.", "[capabilities.files.")
    root = team(tmp_path, policy)
    assert authoring.lock(root).code == "locked"
    locked, lock = consumer(load_policy_tree(root), ("secrets",))
    assert locked.policy.capabilities == ("files", "secrets")
    assert (lock["components"], set(lock["native_artifacts"])) == ({}, {"gitleaks"})
    config = json.loads(locked.snapshot.outputs[".pre-commit-config.yaml"])
    assert [repository["repo"] for repository in config["repos"]] == [
        PIN.repository,
        "local",
    ]


def test_omitted_hook_ids_run_every_hook_in_definition_order(tmp_path, upstream):
    root = team(tmp_path, POLICY.replace('hook_ids = ["check-yaml"]\n', ""))
    authoring.lock(root)
    hooks = load_policy_tree(root).tools["pre-commit-hooks"].use.hooks
    assert [hook.id for hook in hooks] == [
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


PYTHON = """
[capabilities.python.tools.strict-ruff]
hook_ids = ["ruff-check"]
configuration = "rules/ruff.toml"
pin = "0.17.1"
reviewed = ["0.17.1"]

[capabilities.python.choices]
target_version = "py311"
"""


def python_policy(tmp_path, extra=""):
    ruff = (bundled_root().parent / "tools/ruff.tool.toml").read_text()
    rules = (bundled_root() / "rules/ruff.toml").read_text()
    policy = POLICY + PYTHON + extra
    files = {"tools/strict-ruff.toml": ruff, "rules/ruff.toml": rules}
    return team(tmp_path, policy, files)


def test_a_team_definition_choice_renders_into_its_configuration(tmp_path, upstream):
    upstream.tags[RUFF, "v0.17.1"] = "e" * 40
    root = python_policy(tmp_path)
    authoring.lock(root)
    policy = load_policy_tree(root)
    choice = '\n[choices.python]\ntarget_version = "py39"\n'
    locked, lock = consumer(policy, ("hygiene", "python"), choice)
    assert lock["choices"]["python"] == {"target_version": "py39"}
    assert locked.snapshot.outputs[".gateseal/strict-ruff.toml"] == (
        b'target-version = "py39"\n' + (root / "rules/ruff.toml").read_bytes()
    )
    assert policy.tools["strict-ruff"].definition.origin == "team-defined"


@pytest.mark.parametrize("name", ["target_version", "exclude", "skip"])
def test_a_tool_cannot_declare_a_choice_its_capability_has(tmp_path, upstream, name):
    """strict-ruff declares target_version, and gateseal declares exclude and skip."""
    other = hook_tool(
        "https://github.com/team/pyfmt",
        "pyfmt",
        f'[configuration]\nformat = "toml"\n\n[choices.{name}]\n'
        'key = "target"\nsince = { py311 = "1.0.0" }\n',
    )
    extra = (
        '\n[capabilities.python.tools.pyfmt]\nconfiguration = "rules/pyfmt.toml"\n'
        'pin = "1.0.0"\nreviewed = ["1.0.0"]\n'
    )
    root = python_policy(tmp_path, extra)
    (root / "tools/pyfmt.toml").write_text(other)
    (root / "rules/pyfmt.toml").write_text("")
    with pytest.raises(GatesealError) as failure:
        authoring.lock(root)
    assert failure.value.code == "invalid_field"
    assert f"tools.pyfmt declares the choice {name}," in str(failure.value)


@pytest.mark.parametrize(
    "component,code",
    [("gitleaks", "unused_exception"), ("ruff", "unsupported_component")],
)
def test_an_exception_names_a_tool_the_policy_offers(
    tmp_path, upstream, component, code
):
    root = team(tmp_path)
    authoring.lock(root)
    exception = (
        f'\n[exceptions.{component}]\nversion = "1.0.0"\nreason = "r"\n'
        "review_by = 2026-12-31\n"
    )
    with pytest.raises(GatesealError) as failure:
        consumer(load_policy_tree(root), ("hygiene",), exception)
    assert failure.value.code == code


def test_upgrade_targets_a_tool_that_the_new_release_adds(tmp_path, upstream):
    first = POLICY.replace(YAMLLINT_TABLE, "")
    old, new = team(tmp_path / "v1", first), team(tmp_path / "v2")
    authoring.lock(old)
    authoring.lock(new)
    current, _ = consumer(load_policy_tree(old), ("hygiene",))
    request = upgrade.Request(None, {"yamllint": None}, None, None)
    assert upgrade._exception_changes(
        parse_manifest(current.snapshot.manifest),
        current,
        load_policy_tree(new),
        request,
    ) == ({}, frozenset())


def test_upgrade_names_each_lock_record_by_its_tool():
    lock = {
        "components": {
            "pre-commit-hooks": {"repository": HOOKS, "version": "6.0.0"},
            "hygiene": {"repository": HOOKS, "version": "5.0.0"},
        },
        "native_artifacts": {"gitleaks": {"version": "8.30.0"}},
    }
    assert upgrade._versions(lock) == {
        "pre-commit-hooks": "6.0.0",
        "hygiene": "5.0.0",
        "gitleaks": "8.30.0",
    }


@pytest.mark.parametrize("table", ["", "[extend]\nuseDefault = true\n"])
def test_a_team_choice_cannot_make_its_configuration_load_another(
    tmp_path, upstream, table
):
    """Also not beside the extend table that a rule file may hold."""
    choice = '[choices.base]\nkey = "extend"\n\n[choices.base.since]\nx = "8.0.0"\n'
    tool = {"tools/gitleaks.toml": GITLEAKS_TOOL + choice}
    root = team(tmp_path, files=tool | {"rules/gitleaks.toml": GITLEAKS_RULES + table})
    with pytest.raises(GatesealError) as failure:
        authoring.lock(root)
    assert failure.value.code == "invalid_field"
    assert "a key other than extend and plugins" in str(failure.value)
    assert not (root / "policy.lock").exists()


def test_a_team_tool_of_the_push_stage_asks_for_the_push_launcher(tmp_path, upstream):
    """Only a selection with the tool gets the launcher and the Git LFS check."""
    listed = 'stages = ["commit", "run", "ci"]'
    definition = hook_tool(YAMLLINT, "yamllint")
    assert listed in definition
    slow = definition.replace(listed, 'stages = ["push", "ci"]')
    root = team(tmp_path, files={"tools/yamllint.toml": slow})
    authoring.lock(root)
    policy = load_policy_tree(root)
    locked, _ = consumer(policy, ("hygiene",))
    assert locked.selection.pushes
    config = json.loads(locked.snapshot.outputs[".pre-commit-config.yaml"])
    assert config["default_install_hook_types"] == ["pre-commit", "pre-push"]
    own, hooks, yamllint = config["repos"]
    assert own["hooks"] == [{"id": "gateseal-check"}, {"id": "gateseal-lfs-check"}]
    assert [hook["stages"] for hook in hooks["hooks"]] == [["pre-commit", "manual"]]
    assert [hook["stages"] for hook in yamllint["hooks"]] == [["pre-push", "manual"]]
    locked, _ = consumer(policy, ("secrets",))
    assert not locked.selection.pushes
    config = json.loads(locked.snapshot.outputs[".pre-commit-config.yaml"])
    assert "default_install_hook_types" not in config
    assert config["repos"][0]["hooks"] == [{"id": "gateseal-check"}]
