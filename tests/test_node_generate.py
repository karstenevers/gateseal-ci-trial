"""The gateseal-node-packages hook runs the Manifest's generate command.

The hook's arguments are the command. After the install, the hook starts the
script of the executable that a package in node_modules names, on the pinned
Node. The stand-ins of test_node_packages log each start, the script by its
file name.
"""

import json

import pytest
from conftest import NODE_ON_WINDOWS
from gateseal import node_packages
from test_node_packages import node, on_node, project, started  # noqa: F401

SHIM = "#!/bin/sh\nexit 0\n"
"""The shell script that pnpm links into node_modules/.bin for an executable."""


def installed(root, packages):
    """Put each package's package.json at node_modules/<folder>, and a shim."""
    modules = root / "node_modules"
    for folder, manifest in packages.items():
        (modules / folder).mkdir(parents=True)
        (modules / folder / "package.json").write_text(json.dumps(manifest))
    (modules / ".bin").mkdir(parents=True, exist_ok=True)
    (modules / ".bin" / "prisma").write_text(SHIM)


OTHERS = {
    "a-without-bin": {"name": "a-without-bin", "bin": None},
    "zod": {"name": "zod"},
    "@types/node": {"name": "@types/node"},
    "typescript": {"name": "typescript", "bin": {"tsc": "bin/tsc"}},
}


@NODE_ON_WINDOWS
@pytest.mark.parametrize(
    ("packages", "command", "script"),
    [
        ({"prisma": {"bin": {"prisma": "build/index.js"}}}, "prisma", "index.js"),
        (
            {"@acme/codegen": {"name": "@acme/codegen", "bin": "bin/run.js"}},
            "codegen",
            "run.js",
        ),
        ({"alias": {"name": "real-gen", "bin": "gen.js"}}, "real-gen", "gen.js"),
        ({"listed": {"name": "listed", "bin": ["bin/gen.js"]}}, "gen.js", "gen.js"),
        (
            {"@graphql-codegen/cli": {"bin": {"graphql-codegen": "esm/bin.js"}}},
            "graphql-codegen",
            "bin.js",
        ),
        (
            {"b-gen": {"bin": {"gen": "b.js"}}, "a-gen": {"bin": {"gen": "a.js"}}},
            "gen",
            "a.js",
        ),
    ],
    ids=[
        "bin object",
        "scoped bin path",
        "aliased bin path",
        "bin list",
        "scoped bin object",
        "first by name",
    ],
)
def test_the_hook_runs_a_package_s_executable_after_the_install(
    tmp_path,
    node,  # noqa: F811
    monkeypatch,
    packages,
    command,
    script,
):
    root = project(tmp_path, "package.json", "package-lock.json")
    installed(root, OTHERS | packages)
    assert on_node(monkeypatch, root, node, args=(command, "generate", "--x")) == 0
    ran = started(node)
    assert [start["arguments"][0] for start in ran] == ["npm", "npm", "npm", script]
    assert ran[-1] == {"arguments": [script, "generate", "--x"], "folder": str(root)}


@NODE_ON_WINDOWS
def test_without_a_package_that_provides_the_program_the_hook_stops(
    tmp_path,
    node,  # noqa: F811
    monkeypatch,
    capfd,
):
    root = project(tmp_path, "package.json", "pnpm-lock.yaml")
    installed(root, OTHERS)
    assert on_node(monkeypatch, root, node, args=("prisma",)) == 1
    assert [start["arguments"][0] for start in started(node)] == ["pnpm"]
    assert capfd.readouterr().err.endswith(
        "gateseal: No package that the lockfile pins provides the program prisma.\n"
        "Next: Add the package that provides prisma to package.json, install it and "
        "commit the lockfile, or correct node.generate in gateseal.toml and run "
        "gateseal configure. Then push again.\n"
    )


@NODE_ON_WINDOWS
def test_a_failed_program_stops_the_hook_and_names_the_command(
    tmp_path,
    node,  # noqa: F811
    monkeypatch,
    capfd,
):
    root = project(tmp_path, "package.json", "package-lock.json")
    installed(root, {"prisma": {"bin": {"prisma": "build/index.js"}}})
    (node / "fail").write_text("generate")
    assert on_node(monkeypatch, root, node, args=("prisma", "generate")) == 1
    shown = capfd.readouterr()
    assert "out: index.js generate\n" in shown.out
    assert shown.err.endswith(
        "err: index.js generate\n"
        "gateseal: The generate step prisma generate failed with exit code 1.\n"
        "Next: Read the output of prisma above and fix the cause. Then push again.\n"
    )


@NODE_ON_WINDOWS
def test_a_failed_install_runs_no_program(
    tmp_path,
    node,  # noqa: F811
    monkeypatch,
):
    root = project(tmp_path, "package.json", "package-lock.json")
    installed(root, {"prisma": {"bin": {"prisma": "build/index.js"}}})
    (node / "fail").write_text("ci")
    assert on_node(monkeypatch, root, node, args=("prisma", "generate")) == 1
    assert [start["arguments"][1] for start in started(node)] == ["ci"]


@pytest.mark.parametrize(
    ("package", "found"),
    [
        ({"name": "@acme/gen", "bin": "b.js"}, {"gen": "b.js"}),
        ({"bin": "b.js"}, {}),
        ({"name": "gen", "bin": None}, {}),
        ({"name": "gen", "bin": 5}, {}),
        ({"bin": ["bin/gen.js", "x/y"]}, {"gen.js": "bin/gen.js", "y": "x/y"}),
        ({"bin": {"a/b\\c:gen": "./x/../bin/gen.js"}}, {"gen": "bin/gen.js"}),
        ({"bin": {"gen": "/bin/gen.js"}}, {"gen": "bin/gen.js"}),
        ({"bin": {"gen": "//bin\\gen.js"}}, {"gen": "bin/gen.js"}),
        ({"bin": {"gen": "../../outside.js"}}, {"gen": "outside.js"}),
        ({"bin": {"a\\gen/": "gen.js"}}, {"gen": "gen.js"}),
        ({"bin": {"gen": 1, "": "x.js", "a/..": "x.js", ".": "x.js", "root": "/"}}, {}),
    ],
    ids=[
        "path",
        "path without a name",
        "null",
        "number",
        "list",
        "name with folders",
        "absolute script",
        "script with backslashes",
        "script outside the package",
        "name with a trailing slash",
        "no file name or script",
    ],
)
def test_the_bin_field_names_executables_as_npm_links_them(tmp_path, package, found):
    assert node_packages.executables(package, tmp_path) == found


@pytest.mark.parametrize(
    ("package", "found"),
    [
        (
            {"directories": {"bin": "./bin"}},
            {"dirgen": "bin/dirgen", "x.js": "bin/sub/x.js"},
        ),
        ({"bin": {"a": "a.js"}, "directories": {"bin": "bin"}}, {"a": "a.js"}),
        ({"directories": {"bin": 1}}, {}),
        ({"directories": "bin"}, {}),
    ],
    ids=["folder", "bin field first", "folder not a path", "no folders"],
)
def test_without_a_bin_field_each_file_of_the_bin_folder_is_an_executable(
    tmp_path, package, found
):
    for name in ("bin/dirgen", "bin/sub/x.js", "bin/.hidden", "bin/.cache/y.js"):
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text("")
    assert node_packages.executables(package, tmp_path) == found
