"""A push generates the files that tsc reads, with a program the lockfile pins.

A consumer of each package manager depends on one vendored package, money,
whose executable money-types writes src/generated/money.d.ts. src/price.ts
imports that file, and Git ignores src/generated, so tsc passes only after
the step ran. Each push is a real git push through the launcher that
pre-commit wrote, as in test_typescript_types.
"""

import json
import shutil

import pytest
from installation import process
from node_projects import NPM, PINNED
from test_typescript_types import (  # noqa: F401
    INSTALL,
    VENDORED,
    module_project,
    pack,
    project,
    status,
)

pytestmark = pytest.mark.integration

GENERATE = '\n[node]\ngenerate = ["money-types", "--out", "src/generated"]\n'
GENERATOR = """\
const fs = require("fs");
const out = process.argv[process.argv.indexOf("--out") + 1];
fs.mkdirSync(out, { recursive: true });
fs.writeFileSync(out + "/money.d.ts", "export type Cents = number;\\n");
process.exit($status);
"""
PRICE = """\
import type { Cents } from "./generated/money.js";

export const price: Cents = 5;
"""
MISSING = (
    "src/price.ts(1,28): error TS2307: Cannot find module './generated/money.js' or "
    "its corresponding type declarations."
)


def vendor_generator(consumer, exit_code=0):
    """Make money, with the executable money-types, the consumer's only package."""
    manifest = {"name": "money", "version": "1.0.0", "bin": {"money-types": "gen.js"}}
    script = GENERATOR.replace("$status", str(exit_code))
    integrity = pack(consumer, "money.tgz", manifest, {"gen.js": script})
    source = "file:vendor/money.tgz"
    package = json.loads(consumer.manager.package_json(PINNED))
    package["dependencies"] = {"money": source}
    (consumer.clone / "package.json").write_text(json.dumps(package, indent=2))
    lockfile = VENDORED[consumer.manager.name].substitute(
        source=source, integrity=integrity
    )
    (consumer.clone / consumer.manager.lockfile).write_text(lockfile)
    (consumer.clone / "src" / "shop.ts").unlink()
    ignored = "node_modules/\nsrc/generated/\n"
    consumer.commit({".gitignore": ignored, "src/price.ts": PRICE})


def add_generate(installed, consumer, command=GENERATE):
    manifest = consumer.clone / "gateseal.toml"
    manifest.write_text(manifest.read_text() + command)
    installed.cli(consumer.clone, "configure", env=consumer.env)
    consumer.commit()


def test_the_step_generates_what_tsc_reads_at_a_push_and_in_the_gate(
    installed,
    project,  # noqa: F811
):
    generated = project.clone / "src" / "generated" / "money.d.ts"
    vendor_generator(project)
    code, shown = project.push()
    assert code != 0, shown
    assert (status(INSTALL, shown), status("tsc", shown)) == ("Passed", "Failed")
    assert MISSING in shown, shown
    assert not generated.exists()
    add_generate(installed, project)
    code, shown = project.push()
    assert code == 0, shown
    assert (status(INSTALL, shown), status("tsc", shown)) == ("Passed", "Passed")
    assert generated.read_text() == "export type Cents = number;\n"
    assert project.git("status", "--porcelain") == ""
    shutil.rmtree(generated.parent)
    gated = installed.cli(project.clone, "gate", env=project.env)
    assert gated["code"] == "checks_passed"
    assert [d["hook"] for d in gated["diagnostics"] if d["category"] == "hook"] == [
        "gateseal-node-packages",
        "tsc",
    ]
    assert generated.exists()


@pytest.mark.parametrize("module_project", [NPM], ids=["npm"], indirect=True)
@pytest.mark.parametrize(
    ("status_code", "command", "message"),
    [
        (
            3,
            GENERATE,
            "gateseal: The generate step money-types --out src/generated failed with "
            "exit code 3.\nNext: Read the output of money-types above and fix the "
            "cause. Then push again.\n",
        ),
        (
            0,
            GENERATE.replace("money-types", "prisma"),
            "gateseal: No package that the lockfile pins provides the program "
            "prisma.\n",
        ),
    ],
    ids=["failed program", "absent program"],
)
def test_a_failed_step_stops_the_push_before_tsc(
    installed,
    project,  # noqa: F811
    status_code,
    command,
    message,
):
    vendor_generator(project, status_code)
    add_generate(installed, project, command)
    code, shown = project.push()
    assert code != 0, shown
    assert (status(INSTALL, shown), status("tsc", shown)) == ("Failed", None), shown
    assert message in shown


@pytest.mark.parametrize("module_project", [NPM], ids=["npm"], indirect=True)
@pytest.mark.parametrize(
    "drift", [GENERATE.replace("src/", ""), ""], ids=["changed", "removed"]
)
def test_a_generate_that_configure_did_not_compile_stops_the_commit(
    installed,
    project,  # noqa: F811
    drift,
):
    vendor_generator(project)
    add_generate(installed, project)
    manifest = project.clone / "gateseal.toml"
    manifest.write_text(manifest.read_text().replace(GENERATE, drift))
    project.git("add", "gateseal.toml")
    committed = process(["git", "commit", "-m", "Drift"], project.clone, project.env)
    shown = committed.stdout + committed.stderr
    assert committed.returncode != 0, shown
    assert (
        "The staged gateseal.toml is not the one that gateseal.lock was compiled from."
    ) in shown
