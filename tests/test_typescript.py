"""ESLint and Prettier check TypeScript on the policy's Node: typescript.

A consumer selects the bundled policy's typescript capability and commits.
The first commit of a TypeScript file installs Node from nodejs.org and the
pinned packages from the npm registry. Every commit runs with a node and an
npm first on PATH that fail, so a hook passes only on the pinned Node.
"""

import json
import os
import shutil
import tomllib
from pathlib import Path

import pytest
from conftest import native, on_machine
from gateseal import npm_tool
from gateseal.policy import bundled_root
from gateseal.validation import canonical
from installation import clone, process, success
from node_policy import lockfile_path
from npm_tools import hook_command, install, install_of, on_node, pinned_node
from team_policy import URL, environment, git, publish
from typescript_policy import (
    BAD,
    CLEAN,
    DEFECT,
    FORMATTED,
    NODE,
    OTHER_NODE,
    name_strict,
    pin_other_node,
    widen_prettier,
    wrong_path,
)

pytestmark = pytest.mark.integration


def untracked(root):
    """Return each file that Git does not track yet, by name, with its bytes."""
    names = success(["git", "ls-files", "-o", "--exclude-standard"], root).stdout
    return {name: (root / name).read_bytes() for name in names.split()}


def notes(result):
    return [d["message"] for d in result["diagnostics"]]


def started_node(root, env):
    """Return the version of the Node that starts each tool from npm in root."""
    return on_node(root, env, "--version")


def stage(root, name, text):
    (root / name).parent.mkdir(parents=True, exist_ok=True)
    (root / name).write_text(text)
    success(["git", "add", "--", name], root)


def commit(root, env):
    result = process(["git", "commit", "-m", "Change"], root, env)
    return result, result.stdout + result.stderr


def commit_fixed(root, env, *names):
    """Commit: the hooks fix names, which the second commit takes unchanged."""
    result, output = commit(root, env)
    assert result.returncode == 1, output
    assert "files were modified by this hook" in output, output
    success(["git", "add", "--", *names], root)
    result, output = commit(root, env)
    assert result.returncode == 0, output
    return output


def adopt(installed, consumer, env, *flags):
    flags += ("--capability", "hygiene", "--capability", "typescript")
    installed.cli(consumer, "configure", *flags, env=env)
    (consumer / "src").mkdir()
    (consumer / "src/app.ts").write_text(CLEAN)
    success(["git", "add", "-A"], consumer)
    success(["git", "commit", "-m", "Check TypeScript"], consumer, env)
    success(["git", "tag", "adopted"], consumer)
    return consumer


def npm_cache(home):
    """Return each path in the npm cache of the user whose home is home."""
    return sorted(path.relative_to(home) for path in (home / ".npm").rglob("*"))


@pytest.fixture(scope="module")
def user_npm_cache(installed):
    """The user's npm cache before the adoption, which a Node project's hook in
    another module may have filled on the same test worker."""
    return npm_cache(Path(installed.environment["HOME"]))


@pytest.fixture(scope="module")
def module_adopted(installed, user_npm_cache, tmp_path_factory):
    """A consumer of the bundled typescript capability, and its environment."""
    root = tmp_path_factory.mktemp("typescript consumer ü").resolve()
    with on_machine(installed):
        env = dict(os.environ, PATH=wrong_path(root / "wrong node"))
        consumer = adopt(installed, clone(root / "origin", root / "consumer"), env)
    return consumer, env


@pytest.fixture
def adopted(module_adopted):
    """The adopted consumer, reset to its adoption after each test."""
    yield module_adopted
    consumer, _ = module_adopted
    success(["git", "reset", "-q", "--hard", "adopted"], consumer)
    success(["git", "clean", "-fdqx"], consumer)


def test_configure_writes_the_policy_s_eslint_data(adopted):
    consumer, _ = adopted
    rules = tomllib.loads((bundled_root() / "rules/eslint.toml").read_text())
    text = (consumer / ".gateseal/eslint.json").read_text()
    data = json.loads(text)
    assert "presets" not in data and "recommended" not in text
    assert {key: data[key] for key in ("files", "parser", "plugins")} == {
        key: rules[key] for key in ("files", "parser", "plugins")
    }
    assert data["layers"][-1] == {"files": rules["files"], "rules": rules["rules"]}
    assert data["layers"][2]["rules"]["@typescript-eslint/no-explicit-any"] == "error"
    committed = success(["git", "ls-files", ".gateseal"], consumer).stdout.split()
    assert committed == [
        ".gateseal/eslint-loader.mjs",
        ".gateseal/eslint-suppressions.json",
        ".gateseal/eslint.json",
        ".gateseal/prettier-ignore.txt",
        ".gateseal/prettier.toml",
    ]


def test_a_commit_runs_prettier_on_the_pinned_node(adopted):
    consumer, env = adopted
    assert started_node(consumer, env) == f"v{NODE}"
    node = shutil.which("node", path=env["PATH"])
    wrong = process([node, "--version"], consumer, env)
    assert (wrong.returncode, wrong.stderr) == (97, "the PATH Node ran\n")
    stage(consumer, "src/greet.ts", BAD)
    output = commit_fixed(consumer, env, "src/greet.ts")
    assert (consumer / "src/greet.ts").read_text() == FORMATTED
    assert "the PATH Node ran" not in output


def test_skip_takes_the_own_id_of_a_hook_of_a_tool_from_npm(adopted):
    consumer, env = adopted
    stage(consumer, "src/greet.ts", BAD)
    result, output = commit(consumer, dict(env, SKIP="prettier"))
    assert result.returncode == 0, output
    assert (consumer / "src/greet.ts").read_text() == BAD
    lines = {line.partition(".")[0]: line for line in output.splitlines()}
    assert lines["prettier"].endswith("Skipped")
    assert lines["eslint"].endswith("Passed")


def test_without_the_pinned_node_and_mise_s_auto_install_a_commit_stops(
    adopted, tmp_path
):
    consumer, env = adopted
    off = dict(env, MISE_AUTO_INSTALL="0", MISE_DATA_DIR=str(tmp_path / "mise"))
    stage(consumer, "src/greet.ts", BAD)
    result, output = commit(consumer, off)
    assert result.returncode == 1, output
    assert output.count("- exit code: 127") == 2, output
    assert (
        f"mise has no install of Node {NODE}, the pinned Node. Turn the "
        "auto-install of mise on."
    ) in output
    assert "the PATH Node ran" not in output
    assert (consumer / "src/greet.ts").read_text() == BAD


def test_a_commit_fails_on_what_typescript_eslint_refuses(adopted):
    consumer, env = adopted
    stage(consumer, "src/count.ts", DEFECT)
    result, output = commit(consumer, env)
    assert result.returncode == 1, output
    assert native("src/count.ts") in output
    assert "@typescript-eslint/no-explicit-any" in output
    assert "- hook id: gateseal-npm-tool" in output
    heads = success(["git", "rev-parse", "HEAD", "adopted"], consumer).stdout.split()
    assert heads[0] == heads[1]


def test_eslint_fixes_and_prettier_formats_without_undoing_each_other(adopted):
    consumer, env = adopted
    stage(consumer, "src/total.ts", "let total = 1\nexport { total }\n")
    output = commit_fixed(consumer, env, "src/total.ts")
    assert (consumer / "src/total.ts").read_text() == (
        "const total = 1;\nexport { total };\n"
    )
    assert "eslint" in output and "prettier" in output
    assert "Failed" not in output


REPOSITORY_SETTINGS = {
    "eslint.config.js": 'throw new Error("the repository ESLint config ran");\n',
    ".prettierrc": '{"semi": false, "singleQuote": true, "tabWidth": 8}\n',
    ".prettierignore": "*.ts\n",
    ".editorconfig": "root = true\n\n[*]\nindent_style = tab\nmax_line_length = 40\n",
    "node_modules/@typescript-eslint/parser/package.json": (
        '{"name": "@typescript-eslint/parser", "version": "8.73.0"}\n'
    ),
    "node_modules/@typescript-eslint/parser/index.js": (
        'throw new Error("the repository parser ran");\n'
    ),
    "node_modules/.bin/node": "#!/bin/sh\necho 'the repository node ran'\nexit 96\n",
    "node_modules/.bin/sh": "#!/bin/sh\necho 'the repository sh ran'\nexit 95\n",
    "node_modules/.bin/eslint": "#!/bin/sh\necho 'the repository eslint ran'\n",
    "eslint-suppressions.json": json.dumps(
        {"src/count.ts": {"@typescript-eslint/no-explicit-any": {"count": 1}}}
    ),
}


def test_the_repository_s_own_settings_and_packages_change_nothing(adopted):
    consumer, env = adopted
    for name, text in REPOSITORY_SETTINGS.items():
        (consumer / name).parent.mkdir(parents=True, exist_ok=True)
        (consumer / name).write_text(text)
        (consumer / name).chmod(0o755)
    stage(consumer, "src/greet.ts", BAD)
    output = commit_fixed(consumer, env, "src/greet.ts")
    assert (consumer / "src/greet.ts").read_text() == FORMATTED
    assert "the repository" not in output, output
    stage(consumer, "src/count.ts", DEFECT)
    result, output = commit(consumer, env)
    assert result.returncode == 1, output
    assert "@typescript-eslint/no-explicit-any" in output


def test_the_loader_takes_a_package_from_the_root_of_the_install(adopted, tmp_path):
    consumer, env = adopted
    root = tmp_path.resolve()
    nested = "node_modules/eslint/node_modules"
    for folder, copy in {"node_modules": "pinned", nested: "of ESLint"}.items():
        (root / folder / "espree").mkdir(parents=True)
        (root / folder / "espree/index.js").write_text(f'module.exports = "{copy}";\n')
    data = {"files": [], "layers": [], "parser": "espree", "plugins": {}}
    (root / "eslint.json").write_text(json.dumps(data))
    loader = root / "eslint-loader.mjs"
    loader.write_bytes((consumer / ".gateseal/eslint-loader.mjs").read_bytes())
    program = root / "node_modules/eslint/bin/eslint.js"
    program.parent.mkdir(parents=True)
    program.write_text(
        f"import({json.dumps(loader.as_uri())}).then((loaded) =>"
        " console.log(loaded.default[0].languageOptions.parser));\n"
    )
    assert on_node(consumer, env, program) == "pinned"


RECOMMENDED = (
    "@typescript-eslint/ban-ts-comment",
    "@typescript-eslint/no-array-constructor",
    "@typescript-eslint/no-duplicate-enum-values",
    "@typescript-eslint/no-empty-object-type",
    "@typescript-eslint/no-explicit-any",
    "@typescript-eslint/no-extra-non-null-assertion",
    "@typescript-eslint/no-misused-new",
    "@typescript-eslint/no-namespace",
    "@typescript-eslint/no-non-null-asserted-optional-chain",
    "@typescript-eslint/no-require-imports",
    "@typescript-eslint/no-this-alias",
    "@typescript-eslint/no-unnecessary-type-constraint",
    "@typescript-eslint/no-unsafe-declaration-merging",
    "@typescript-eslint/no-unsafe-function-type",
    "@typescript-eslint/no-unused-expressions",
    "@typescript-eslint/no-unused-vars",
    "@typescript-eslint/no-wrapper-object-types",
    "@typescript-eslint/prefer-as-const",
    "@typescript-eslint/prefer-namespace-keyword",
    "@typescript-eslint/triple-slash-reference",
    "for-direction",
    "no-async-promise-executor",
    "no-case-declarations",
    "no-compare-neg-zero",
    "no-cond-assign",
    "no-constant-binary-expression",
    "no-constant-condition",
    "no-control-regex",
    "no-debugger",
    "no-delete-var",
    "no-dupe-else-if",
    "no-duplicate-case",
    "no-empty",
    "no-empty-character-class",
    "no-empty-pattern",
    "no-empty-static-block",
    "no-ex-assign",
    "no-extra-boolean-cast",
    "no-fallthrough",
    "no-global-assign",
    "no-invalid-regexp",
    "no-irregular-whitespace",
    "no-loss-of-precision",
    "no-misleading-character-class",
    "no-nonoctal-decimal-escape",
    "no-octal",
    "no-prototype-builtins",
    "no-regex-spaces",
    "no-self-assign",
    "no-shadow-restricted-names",
    "no-sparse-arrays",
    "no-unassigned-vars",
    "no-unsafe-finally",
    "no-unsafe-optional-chaining",
    "no-unused-labels",
    "no-unused-private-class-members",
    "no-useless-assignment",
    "no-useless-backreference",
    "no-useless-catch",
    "no-useless-escape",
    "no-var",
    "prefer-const",
    "prefer-rest-params",
    "prefer-spread",
    "preserve-caught-error",
    "require-yield",
    "use-isnan",
    "valid-typeof",
)
"""The rules that the bundled policy turned on for a .ts file by name, rule by
rule, before it named presets."""

PRESETS = """\
import {{ createRequire }} from "node:module";
import {{ pathToFileURL }} from "node:url";

const tool = createRequire({install});
const load = async (name) => {{
  const module = await import(pathToFileURL(tool.resolve(name)).href);
  return module.default ?? module;
}};
const {{ builtinRules }} = await load("eslint/use-at-your-own-risk");
const typescript = await load("@typescript-eslint/eslint-plugin");
const files = ["**/*.ts", "**/*.tsx"];
export default [
  {{
    files,
    rules: Object.fromEntries(
      [...builtinRules]
        .filter(([, rule]) => rule.meta.docs?.recommended)
        .map(([name]) => [name, "error"]),
    ),
  }},
  ...typescript.configs["flat/{preset}"].map((config) => ({{ files, ...config }})),
  {{ files, rules: {rules} }},
];
"""
"""ESLint's own configuration of eslint/recommended and a typescript-eslint
preset, loaded from the hook's install, then the policy's rules."""


def eslint_rules(root, env, config):
    """Return the rules that ESLint turns on for src/app.ts with config."""
    eslint = install_of(root, env, "eslint") / "node_modules/eslint/bin/eslint.js"
    out = on_node(root, env, eslint, "--config", config, "--print-config", "src/app.ts")
    rules = json.loads(out)["rules"]
    return {name: value for name, value in rules.items() if value[0] != 0}


def preset_rules(root, env, preset, tmp_path):
    """Return what eslint_rules returns with the real presets of the policy."""
    install = install_of(root, env, "eslint") / "package.json"
    rules = json.loads((root / ".gateseal/eslint.json").read_bytes())["layers"][-1]
    config = tmp_path / "presets.mjs"
    config.write_text(
        PRESETS.format(
            install=json.dumps(str(install)),
            preset=preset,
            rules=json.dumps(rules["rules"]),
        )
    )
    return eslint_rules(root, env, config)


def test_the_loader_turns_on_the_recorded_rules_of_the_presets(adopted, tmp_path):
    consumer, env = adopted
    loaded = eslint_rules(consumer, env, ".gateseal/eslint-loader.mjs")
    assert tuple(sorted(loaded)) == RECOMMENDED
    assert loaded == preset_rules(consumer, env, "recommended", tmp_path)


def test_a_commit_runs_no_code_of_a_preset(adopted):
    consumer, env = adopted
    entry = install_of(consumer, env, "eslint") / (
        "node_modules/@typescript-eslint/eslint-plugin/dist/index.js"
    )
    kept = entry.read_bytes()
    trap = (
        '\nObject.defineProperty(module.exports, "configs", { get() '
        '{ throw new Error("a preset ran"); } });\n'
    )
    entry.write_bytes(kept + trap.encode())
    node = pinned_node(consumer, env)
    read = [node, "-e", f"require({json.dumps(str(entry))}).configs"]
    try:
        assert "a preset ran" in process(read, consumer, env).stderr
        stage(consumer, "src/count.ts", DEFECT)
        result, output = commit(consumer, env)
    finally:
        entry.write_bytes(kept)
    assert result.returncode == 1, output
    assert "@typescript-eslint/no-explicit-any" in output
    assert "a preset ran" not in output


def test_each_hook_keeps_its_packages_in_a_folder_of_its_own(adopted, user_npm_cache):
    consumer, env = adopted
    eslint = install_of(consumer, env, "eslint")
    prettier = install_of(consumer, env, "prettier")
    assert eslint.parent.name == prettier.parent.name == f"node-{NODE}"
    assert eslint != prettier
    assert (prettier / "node_modules/prettier/package.json").exists()
    for package in ("eslint", "@typescript-eslint/parser", "typescript"):
        assert (eslint / "node_modules" / package / "package.json").exists()
    assert not (consumer / "node_modules").exists()
    assert all("." not in path.name for path in eslint.parent.iterdir())
    assert sorted(path.name for path in eslint.iterdir()) == [
        "node_modules",
        "package-lock.json",
        "package.json",
    ]
    assert npm_cache(Path(env["HOME"])) == user_npm_cache


def test_a_later_commit_asks_the_registry_nothing(adopted):
    consumer, env = adopted
    nowhere = "http://127.0.0.1:1/"
    away = dict(env, npm_config_registry=nowhere, npm_config_offline="false")
    stage(consumer, "src/greet.ts", BAD)
    commit_fixed(consumer, away, "src/greet.ts")
    assert (consumer / "src/greet.ts").read_text() == FORMATTED


def test_a_first_install_reads_no_npm_setting_but_a_proxy_ca_or_registry(
    adopted, tmp_path
):
    """npm installs the lockfile whole, whatever else the user's .npmrc says."""
    consumer, env = adopted
    user = Path(env["HOME"]) / ".npmrc"
    user.write_text(
        "workspace=app\nworkspaces=true\ndry-run=true\npackage-lock-only=true\n"
        "global=true\nlocation=global\nomit[]=optional\nbin-links=false\n"
        f"install-strategy=linked\nignore-scripts=false\nlogs-dir={tmp_path}/logs\n"
    )
    (tmp_path / "logs").mkdir()
    cache = tmp_path / "cache"
    fresh = dict(env, XDG_CACHE_HOME=str(cache), npm_config_workspace="app")
    try:
        stage(consumer, "src/greet.ts", BAD)
        commit_fixed(consumer, fresh, "src/greet.ts")
    finally:
        user.unlink()
    assert (consumer / "src/greet.ts").read_text() == FORMATTED
    installs = list(cache.glob("gateseal/npm/*/node-*/*/node_modules"))
    assert len(installs) == 2
    assert list((tmp_path / "logs").iterdir()) == []


BROKEN = "sha512-" + "A" * 86 + "=="
"""An integrity hash that no package has."""


def first_use(consumer, env, tmp_path, tool, lockfile):
    """Install lockfile as tool's on its first use, as the hook would."""
    (tmp_path / "lockfile.json").write_bytes(canonical(lockfile))
    fresh = dict(env, XDG_CACHE_HOME=str(tmp_path / "cache"))
    result = install(consumer, fresh, tool, tmp_path / "lockfile.json")
    assert (result.returncode, result.stdout) == (1, ""), result.stderr
    assert result.stderr.endswith(
        f"npm cannot install the locked packages of {tool}.\n"
    ), result.stderr
    assert not list((tmp_path / "cache").glob("gateseal/npm/*/node-*/*"))
    return result.stderr


def policy_lockfile(tool, version):
    return json.loads((bundled_root() / lockfile_path(tool, version)).read_bytes())


def test_a_changed_lockfile_hash_stops_the_first_install(adopted, tmp_path):
    consumer, env = adopted
    data = policy_lockfile("prettier", "3.10.1")
    data["packages"]["node_modules/prettier"]["integrity"] = BROKEN
    output = first_use(consumer, env, tmp_path, "prettier", data)
    assert "EINTEGRITY" in output
    assert "A complete log" not in output


def test_a_package_missing_from_the_lockfile_stops_the_first_install(adopted, tmp_path):
    consumer, env = adopted
    data = policy_lockfile("eslint", "10.15.0")
    del data["packages"]["node_modules/typescript"]
    first_use(consumer, env, tmp_path, "eslint", data)


def test_an_optional_package_that_npm_drops_stops_the_first_install(adopted, tmp_path):
    """npm ci leaves out an optional package whose hash differs, and exits 0."""
    consumer, env = adopted
    lockfile = policy_lockfile("tsc", "7.0.2")
    platform = on_node(consumer, env, "-p", 'process.platform+"-"+process.arch')
    native = f"node_modules/@typescript/typescript-{platform}"
    lockfile["packages"][native]["integrity"] = BROKEN
    output = first_use(consumer, env, tmp_path, "tsc", lockfile)
    assert output.endswith(
        f"npm installed no {native}.\nnpm cannot install the locked packages of tsc.\n"
    )


def test_a_lock_that_records_another_lockfile_fills_no_install(adopted, tmp_path):
    """The hook installs only the policy's lockfile whose SHA-256 the Lock records."""
    consumer, env = adopted
    lock = json.loads((consumer / "gateseal.lock").read_bytes())
    lock["components"]["prettier"]["lockfile_sha256"] = "0" * 64
    (consumer / "gateseal.lock").write_text(json.dumps(lock))
    fresh = dict(env, XDG_CACHE_HOME=str(tmp_path / "cache"))
    result = process(hook_command(consumer, "prettier"), consumer, fresh)
    assert (result.returncode, result.stdout, result.stderr) == (
        127,
        "",
        "Lock inputs or ownership disagree with the selected policy.\n"
        "Next: gateseal configure\n",
    )
    assert not list((tmp_path / "cache").glob("gateseal/npm/*/node-*/*"))


def test_an_install_without_other_platforms_packages_is_complete(adopted, tmp_path):
    """npm leaves out a portable package that only another platform's needs."""
    consumer, env = adopted
    packages = {
        "": {"dependencies": {"tool": "1.0.0"}},
        "node_modules/tool": {"version": "1.0.0"},
        "node_modules/tool-aix": {"optional": True, "os": ["aix"], "version": "1.0.0"},
        "node_modules/helper": {"optional": True, "version": "1.0.0"},
    }
    new = tmp_path / "new"
    (new / "node_modules").mkdir(parents=True)
    (new / "package-lock.json").write_bytes(canonical({"packages": packages}))
    installed = {"packages": {"": {}, "node_modules/tool": {}}}
    (new / "node_modules/.package-lock.json").write_text(json.dumps(installed))
    npm = npm_tool.npm_folder(os.path.dirname(pinned_node(consumer, env)))
    assert on_node(consumer, env, "-e", npm_tool.CHECK_INSTALL, new, npm) == ""


def test_a_file_named_like_an_option_is_checked_as_a_file(adopted):
    consumer, env = adopted
    stage(consumer, "--weird.ts", BAD.replace("const  greeting", "var greeting"))
    result, output = commit(consumer, env)
    assert result.returncode == 1, output
    assert (consumer / "--weird.ts").read_text() == FORMATTED
    stage(consumer, "--defect.ts", DEFECT)
    result, output = commit(consumer, env)
    assert result.returncode == 1, output
    assert "--defect.ts" in output and "no-explicit-any" in output, output


def test_run_gate_and_reports_name_each_tool_and_its_node(installed, adopted):
    consumer, env = adopted
    for command, stage_name in (("run", "run"), ("gate", "ci")):
        result = installed.cli(consumer, command, env=env)
        hooks = {d["hook"]: d for d in result["diagnostics"] if d["category"] == "hook"}
        for hook in ("eslint", "prettier"):
            assert hooks[hook]["status"] == "passed", (command, hooks[hook])
            assert hooks[hook]["stage"] == stage_name
            assert hooks[hook]["node"] == NODE
        assert "node" not in hooks["check-yaml"]
    for command in ("status", "check"):
        shown = notes(installed.cli(consumer, command, env=env))
        for tool, version in (("eslint", "10.15.0"), ("prettier", "3.10.1")):
            note = (
                f"Tool {tool} {version} for typescript: built-in, npm-package on "
                f"Node {NODE}."
            )
            assert note in shown, (command, shown)


def test_eslint_that_cannot_lint_stops_run_as_a_tool_failure(installed, adopted):
    consumer, env = adopted
    parser = (
        install_of(consumer, env, "eslint") / "node_modules/@typescript-eslint/parser"
    )
    aside = parser.with_name("parser-aside")
    parser.rename(aside)
    try:
        result = installed.cli(consumer, "run", code=4, env=env)
    finally:
        aside.rename(parser)
    assert result["code"] == "tool_failed"
    hooks = {d["hook"]: d for d in result["diagnostics"] if d["category"] == "hook"}
    assert (hooks["eslint"]["status"], hooks["eslint"]["exit_code"]) == ("stopped", 2)


def test_an_excluded_path_reaches_neither_tool(installed, adopted):
    consumer, env = adopted
    manifest = consumer / "gateseal.toml"
    manifest.write_text(
        manifest.read_text() + '\n[choices.typescript]\nexclude = ["vendor"]\n'
    )
    installed.cli(consumer, "configure", env=env)
    success(["git", "add", "-A"], consumer)
    stage(consumer, "vendor/legacy.ts", BAD + DEFECT)
    result, output = commit(consumer, env)
    assert result.returncode == 0, output
    assert (consumer / "vendor/legacy.ts").read_text() == BAD + DEFECT


def test_a_commit_of_only_node_modules_files_passes_both_tools(adopted):
    consumer, env = adopted
    name = "node_modules/lib/legacy.ts"
    (consumer / name).parent.mkdir(parents=True)
    (consumer / name).write_text(BAD + DEFECT)
    success(["git", "add", "-f", "--", name], consumer)
    result, output = commit(consumer, env)
    assert result.returncode == 0, output
    assert (consumer / name).read_text() == BAD + DEFECT


PNPM = {
    "package.json": json.dumps(
        {
            "name": "shop",
            "private": True,
            "devEngines": {
                "packageManager": {"name": "pnpm", "version": "10.18.0"},
            },
        },
        indent=2,
    )
    + "\n",
    "pnpm-lock.yaml": "lockfileVersion: '9.0'\n",
}


def test_both_run_in_a_pnpm_project_without_node_modules(installed, tmp_path):
    with on_machine(installed):
        env = dict(os.environ, PATH=wrong_path(tmp_path / "wrong node"))
        consumer = clone(tmp_path / "origin", tmp_path / "consumer")
        for name, text in PNPM.items():
            (consumer / name).write_text(text)
        adopt(installed, consumer, env)
        assert not (consumer / "package-lock.json").exists()
        assert not (consumer / "node_modules").exists()
        stage(consumer, "src/greet.ts", BAD)
        commit_fixed(consumer, env, "src/greet.ts")
        assert (consumer / "src/greet.ts").read_text() == FORMATTED
        stage(consumer, "src/count.ts", DEFECT)
        result, output = commit(consumer, env)
        assert result.returncode == 1, output
        assert "@typescript-eslint/no-explicit-any" in output


@pytest.fixture(scope="module")
def team(installed, tmp_path_factory):
    """A team policy whose v1 pins another Node and whose v2 widens Prettier."""
    origin = tmp_path_factory.mktemp("typescript team ü") / "gateseal-policy"
    origin.mkdir()
    git(origin, "init", "--initial-branch=main")

    def lock(data):
        installed.cli(data, "policy", "lock", str(data))

    with on_machine(installed):
        publish(origin, "v1", lambda data: pin_other_node(data, lock))
        publish(origin, "v2", widen_prettier)
        publish(origin, "v3", lambda data: name_strict(data, lock))
    return origin


def test_two_repositories_with_two_node_pins_each_run_their_own(
    installed, team, adopted, tmp_path
):
    bundled, bundled_env = adopted
    env = dict(environment(installed, team), PATH=wrong_path(tmp_path / "wrong node"))
    consumer = clone(tmp_path / "origin", tmp_path / "consumer")
    source = ("--policy", URL, "--policy-path", "policy", "--policy-tag", "v1")
    adopt(installed, consumer, dict(env, MISE_OFFLINE="0"), *source)
    assert started_node(consumer, env) == f"v{OTHER_NODE}"
    assert started_node(bundled, bundled_env) == f"v{NODE}"
    lock = json.loads((consumer / "gateseal.lock").read_bytes())
    assert lock["native_artifacts"]["node"]["version"] == OTHER_NODE
    stage(consumer, "src/greet.ts", BAD)
    commit_fixed(consumer, env, "src/greet.ts")
    assert (consumer / "src/greet.ts").read_text() == FORMATTED
    other = install_of(consumer, env, "eslint")
    own = install_of(bundled, bundled_env, "eslint")
    assert other.parent.name == f"node-{OTHER_NODE}"
    assert other.name == own.name
    assert (other / "node_modules/eslint/package.json").is_file()
    status = notes(installed.cli(consumer, "status", env=env))
    assert (
        f"Tool eslint 10.15.0 for typescript: built-in, npm-package on Node "
        f"{OTHER_NODE}." in status
    )


def test_prettier_on_json_and_yaml_leaves_every_generated_file(
    installed, team, tmp_path
):
    env = dict(environment(installed, team), PATH=wrong_path(tmp_path / "wrong node"))
    consumer = clone(tmp_path / "origin", tmp_path / "consumer")
    source = ("--policy", URL, "--policy-path", "policy", "--policy-tag", "v2")
    flags = ("--capability", "hygiene", "--capability", "typescript")
    installed.cli(consumer, "configure", *flags, *source, "--ci", "github", env=env)
    written = untracked(consumer)
    assert {".gateseal/eslint.json", ".github/workflows/gateseal.yml"} <= set(written)
    (consumer / "data.json").write_text('{"a":1,\n"b":[1,2]}\n')
    success(["git", "add", "-A"], consumer)
    commit_fixed(consumer, env, "data.json")
    assert (consumer / "data.json").read_text() == '{ "a": 1, "b": [1, 2] }\n'
    shown = success(["git", "show", "--name-only", "--format="], consumer).stdout
    assert set(shown.split()) == {*written, "data.json"}
    assert {name: (consumer / name).read_bytes() for name in written} == written
    assert installed.cli(consumer, "check", env=env)["code"] == "consistent"


def test_a_team_preset_locked_for_real_gives_its_rules_at_a_commit(
    installed, team, tmp_path
):
    env = dict(environment(installed, team), PATH=wrong_path(tmp_path / "wrong node"))
    consumer = clone(tmp_path / "origin", tmp_path / "consumer")
    source = ("--policy", URL, "--policy-path", "policy", "--policy-tag", "v3")
    adopt(installed, consumer, env, *source)
    loaded = eslint_rules(consumer, env, ".gateseal/eslint-loader.mjs")
    assert loaded == preset_rules(consumer, env, "strict", tmp_path)
    assert "@typescript-eslint/no-non-null-assertion" in loaded
    assert "@typescript-eslint/no-non-null-assertion" not in RECOMMENDED
    stage(consumer, "src/count.ts", DEFECT)
    result, output = commit(consumer, env)
    assert result.returncode == 1, output
    assert "@typescript-eslint/no-explicit-any" in output
