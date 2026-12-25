"""A team policy with a tool of each upstream, and those upstreams on disk.

The driver of test_policy_authoring serves them to gateseal in this process and
to the installed command. Its policy reviews the newest release of every tool.
"""

import contextlib
import io
import json
import os
import sys
import urllib.request

import pytest
from conftest import with_git_config
from gateseal import authoring
from gateseal.policy import bundled_root
from installation import process
from node_policy import VERSION, lockfile, node_files
from team_policy import git
from test_policy_authoring import OFFLINE, release

POLICY = f"""\
schema = 6
release = "team-1"
minimum_compiler = "0.1.0"
node = "{VERSION}"

[capabilities.hygiene.tools.pre-commit-hooks]
hook_ids = ["check-yaml"]
pin = "6.0.0"
reviewed = ["6.0.0", "5.0.0"]

[capabilities.hygiene.choices]
exclude = []

[capabilities.secrets.tools.betterleaks]
configuration = "rules/betterleaks.toml"
pin = "1.10.1"
reviewed = ["1.10.1"]

[capabilities.python-tests.tools.coverage]
pin = "7.17.3"
reviewed = ["7.17.3"]

[capabilities.typescript-types.tools.tsc]
pin = "6.0.3"
reviewed = ["6.0.3", "7.0.2"]
"""

ESLINT = """
[capabilities.typescript.tools.eslint]
configuration = "rules/eslint.toml"
pin = "10.15.0"
reviewed = ["10.15.0"]
"""
"""An ESLint whose rule file names a preset, which policy lock reads by running it."""

ESLINT_RULES = 'files = ["**/*.ts"]\npresets = ["eslint/recommended"]\n'

PRESETS = {"eslint": {"recommended": [{"rules": {"no-debugger": "error"}}]}}

REPOSITORIES = {
    "pre-commit-hooks": "https://github.com/pre-commit/pre-commit-hooks",
    "betterleaks": "https://github.com/betterleaks/betterleaks",
}


class Upstreams:
    """The upstreams' folder. Each method publishes versions of one tool."""

    def __init__(self, root):
        self.root = root
        self.settings = {}
        for name, url in REPOSITORIES.items():
            repository = root / name
            repository.mkdir(parents=True)
            git(repository, "init", "-q", "--initial-branch=main")
            git(repository, "commit", "-q", "--allow-empty", "-m", name)
            self.settings[f"url.{repository.as_uri()}.insteadOf"] = url
        for url, data in node_files().items():
            self.write(url, data)
        self.tag("pre-commit-hooks", "v5.0.0", "v6.0.0")
        self.betterleaks("1.10.1")
        self.pypi = {}
        self.coverage("7.17.3")
        self.npm = {}
        self.package("typescript", "6.0.3", "7.0.2")
        (root / "presets.json").write_text(json.dumps(PRESETS))

    def write(self, url, data):
        path = self.root / url.removeprefix("https://")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    def tag(self, name, *tags):
        for tag in tags:
            git(self.root / name, "tag", tag)

    def betterleaks(self, version):
        self.tag("betterleaks", f"v{version}")
        return release(self.root, version)

    def coverage(self, version, yanked=(False,)):
        """Publish version with one file for each value of yanked."""
        self.pypi[version] = [{"yanked": value} for value in yanked]
        page = json.dumps({"releases": self.pypi}).encode()
        self.write("https://pypi.org/pypi/coverage/json", page)
        self.write(f"https://pypi.org/pypi/coverage/{version}/json", b"{}")

    def package(self, name, *versions):
        """Publish versions of the npm package name, each installed alone."""
        published = self.npm.setdefault(name, [])
        published += versions
        page = json.dumps({"versions": dict.fromkeys(published, {})}).encode()
        self.write(f"https://registry.npmjs.org/{name}", page)
        packages = [
            {package: version}
            for package, listed in self.npm.items()
            for version in listed
        ]
        found = {json.dumps(package): lockfile(package) for package in packages}
        (self.root / "npm.json").write_text(json.dumps(found))


@contextlib.contextmanager
def offline(request, upstreams):
    """Yield a function that runs gateseal in a folder and returns its output.

    request.param is one of both_commands.BOTH. The function takes the folder,
    the arguments, the exit code it requires, and env with further variables.
    """

    def run(folder, *arguments, code=0, env=None):
        variables = with_git_config(base, upstreams.settings) | (env or {})
        exit_code, output = start(folder, arguments, variables)
        assert exit_code == code, output
        return output

    if request.param == "installed":
        installed = request.getfixturevalue("installed")
        base = installed.environment

        def start(folder, arguments, variables):
            command = [installed.python, "-I", "-c", OFFLINE, upstreams.root]
            result = process([*command, *arguments], folder, variables)
            return result.returncode, result.stdout + result.stderr

    else:
        base = dict(os.environ)

        def start(folder, arguments, variables):
            output = io.StringIO()
            with pytest.MonkeyPatch.context() as patch:
                for name, value in variables.items():
                    patch.setenv(name, value)
                patch.chdir(folder)
                patch.setattr(sys, "argv", ["", str(upstreams.root), *arguments])
                # The driver replaces these, and patch puts them back.
                patch.setattr(urllib.request, "_opener", None)
                for name in ("lockfile", "_evaluate"):
                    patch.setattr(
                        authoring.Releases, name, getattr(authoring.Releases, name)
                    )
                with contextlib.redirect_stdout(output):
                    with pytest.raises(SystemExit) as stopped:
                        exec(OFFLINE, {"__name__": "offline"})
            return stopped.value.code, output.getvalue()

    yield run


def write_policy(folder, gateseal, eslint=False):
    """Write the policy into folder, with ESLINT if eslint, and lock it."""
    (folder / "rules").mkdir(parents=True)
    (folder / "policy.toml").write_text(POLICY + (ESLINT if eslint else ""))
    if eslint:
        (folder / "rules" / "eslint.toml").write_text(ESLINT_RULES)
    rules = "rules/betterleaks.toml"
    (folder / rules).write_bytes((bundled_root() / rules).read_bytes())
    gateseal(folder, "policy", "lock")


def files(folder):
    """Return the bytes of every file under folder, Git's own left out."""
    return {
        path.relative_to(folder).as_posix(): path.read_bytes()
        for path in folder.rglob("*")
        if path.is_file() and ".git" not in path.parts
    }
