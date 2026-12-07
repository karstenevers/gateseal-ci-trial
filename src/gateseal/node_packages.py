"""The gateseal-node-packages hook: install a Node project's packages.

A tool of a Node project, such as tsc, reads the packages in the project's
node_modules, so this hook installs what the lockfile pins before the tool
hooks run. No install script runs, because a package's script is code that no
one reviewed. npm checks before it installs: the dry run of npm ci proves that
package-lock.json matches the versions in package.json, and npm ls
--package-lock-only that it matches their sources. npm install --no-save then
installs only what changed. pnpm's frozen install does both in one step. A
setting of the project or the user can make the hook fail, but cannot make it
pass with other packages than the lockfile pins.

The hook picks the package manager when it runs, from the lockfile that the
repository commits, because the generated configuration must be the same for an
npm and a pnpm project. It starts the package manager on the Node that the
Lock pins, as npm_tool starts every tool from npm: npm is the one of Node's
distribution, and any other package manager starts from its pinned lockfile,
which gateseal installs once into its own folder, outside the project. So npm
does not read the project's package.json there, whose devEngines field can
name another package manager and then stops npm. pre-commit builds the hook
from gateseal's repository at the commit the Lock pins.

The hook's arguments are the Manifest's generate command. After the install,
the hook runs it, so the later hooks read the files that it generates. Its
program is an executable of a package that the install just put in place:
npm and pnpm both put the project's packages at the top of node_modules, and
each package's bin field names its executables. The hook starts that script
on the pinned Node, as npm run does, and not the shim in node_modules/.bin,
which is a shell script on pnpm and on Windows.
"""

import json
import os
import posixpath
import re
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, cast

from gateseal import npm_tool
from gateseal.diagnostics import GatesealError
from gateseal.managed_files import MANIFEST
from gateseal.tools.package_managers import PackageManager, package_manager

NEEDS = "A selected check runs in the repository's Node project, but"


def on_pinned_node(manager: PackageManager) -> tuple[list[str], dict[str, str]]:
    """Return what starts manager's own executable on the Node that the Lock pins."""
    version, archives = npm_tool.locked_node()
    node = npm_tool.pinned_node(version, archives)
    if manager.tree is None:
        npm = os.path.join(npm_tool.npm_folder(node), "bin", "npm-cli.js")
        return npm_tool.on_node(node, npm)
    folder = npm_tool.install(
        node, version, manager.name, manager.tree.lockfile.decode()
    )
    return npm_tool.on_node(node, os.path.join(folder, manager.tree.program))


def install(root: Path) -> None:
    """Install the packages that the lockfile at root pins.

    Each command's output passes through, so pre-commit shows it when the hook
    fails. Each check leaves the package manager's record as it found it, also
    when the check fails or the hook is stopped.
    """
    manager = package_manager(root, NEEDS)
    command, started = on_pinned_node(manager)
    env = started | dict(manager.environment)
    record = None if manager.record is None else root / manager.record
    kept = None if record is None else _read(record)
    for check in manager.checks:
        try:
            _run(manager, [*command, *check], root, env)
        finally:
            if record is not None:
                _put_back(record, kept)
    _run(manager, [*command, *manager.install], root, env)


Kept = tuple[bytes, int, int]
"""A file's content and its access and modification times in nanoseconds."""


def _read(path: Path) -> Kept | None:
    """Return what path holds, or None when it does not exist."""
    try:
        status = path.stat()
        return path.read_bytes(), status.st_atime_ns, status.st_mtime_ns
    except FileNotFoundError:
        return None


def _put_back(path: Path, kept: Kept | None) -> None:
    """Make path hold kept again, with its times, or delete path for None.

    npm trusts its record only when no folder of node_modules is newer, so the
    record keeps its old time and npm still ignores it after a later change.
    """
    if kept is None:
        path.unlink(missing_ok=True)
        return
    content, accessed, modified = kept
    path.write_bytes(content)
    os.utime(path, ns=(accessed, modified))


def _run(
    manager: PackageManager, command: list[str], root: Path, env: Mapping[str, str]
) -> None:
    """Run command in root, or stop when it fails."""
    if npm_tool.start(command, env, cwd=str(root)):
        raise GatesealError(
            "tool_failed",
            f"{manager.name} could not install the packages that "
            f"{manager.lockfile} pins.",
            next_step=f"If {manager.lockfile} does not match package.json, run "
            f"{manager.name} install and commit {manager.lockfile}. Otherwise "
            f"read the output of {manager.name} above. Then push again.",
        )


def generate(root: Path, command: Sequence[str]) -> None:
    """Run command's program from the packages in root's node_modules.

    Its output passes through, as the install's does.
    """
    name, *args = command
    script = _executable(root / "node_modules", name)
    if script is None:
        raise GatesealError(
            "tool_failed",
            f"No package that the lockfile pins provides the program {name}.",
            next_step=f"Add the package that provides {name} to package.json, "
            "install it and commit the lockfile, or correct node.generate in "
            f"{MANIFEST} and run gateseal configure. Then push again.",
        )
    node = npm_tool.pinned_node(*npm_tool.locked_node())
    started, env = npm_tool.on_node(node, str(script), args, install=str(root))
    status = npm_tool.start(started, env, cwd=str(root))
    if status:
        raise GatesealError(
            "tool_failed",
            f"The generate step {' '.join(command)} failed with exit code {status}.",
            next_step=f"Read the output of {name} above and fix the cause. Then "
            "push again.",
        )


def _executable(modules: Path, name: str) -> Path | None:
    """Return the script of the executable name of a package in modules.

    The first package by folder name wins, so the choice does not depend on
    the order in which the file system lists the folders.
    """
    manifests = [*modules.glob("*/package.json"), *modules.glob("@*/*/package.json")]
    for manifest in sorted(manifests):
        package = json.loads(manifest.read_bytes())
        script = executables(package, manifest.parent).get(name)
        if script is not None:
            return manifest.parent / script
    return None


def executables(package: dict[str, Any], folder: Path) -> dict[str, str]:
    """Return the executables of the package in folder as npm links them.

    This follows npm's package.json rules, the whole set. As in
    npm-normalize-package-bin, each name is a file name and each script a
    path inside the package.
    """
    found: dict[str, str] = {}
    for key, script in _declared(package, folder).items():
        base = _inside(posixpath.basename(re.sub(r"[\\:]", "/", str(key)).rstrip("/")))
        if isinstance(script, str):
            target = _inside(script)
            if base and target:
                found[base] = target
    return found


def _declared(package: dict[str, Any], folder: Path) -> dict[object, object]:
    """Return the executables that package declares, by name, before npm's checks.

    One path names the executable after the package, a list names each
    after its file, and without a bin field the files in directories.bin
    are the list.
    """
    declared = package.get("bin")
    if not declared:
        return _bin_folder(package, folder)
    if isinstance(declared, str):
        return {str(package.get("name", "")): declared}
    if isinstance(declared, list):
        return {str(path): path for path in cast(list[object], declared)}
    return cast(dict[object, object], declared) if isinstance(declared, dict) else {}


def _bin_folder(package: dict[str, Any], folder: Path) -> dict[object, object]:
    """Return each file in package's directories.bin, without a hidden one, as
    npm's glob finds them, by its path."""
    directories = package.get("directories")
    if not isinstance(directories, dict):
        return {}
    scripts = cast(dict[str, object], directories).get("bin")
    if not isinstance(scripts, str):
        return {}
    bins = folder / _inside(scripts)
    paths = [
        file.relative_to(folder).as_posix()
        for file in sorted(bins.rglob("*"))
        if file.is_file()
        and not any(part.startswith(".") for part in file.relative_to(bins).parts)
    ]
    return {path: path for path in paths}


def _inside(path: str) -> str:
    """Return path as a relative path that cannot leave its folder, as npm does."""
    return posixpath.normpath("/" + path.replace("\\", "/")).lstrip("/")


def main() -> int:
    try:
        install(Path.cwd())
        if sys.argv[1:]:
            generate(Path.cwd(), sys.argv[1:])
    except GatesealError as exc:
        print(f"gateseal: {exc}\nNext: {exc.next_step}", file=sys.stderr)
        return 1
    except npm_tool.Stopped as stopped:
        print(stopped, file=sys.stderr)
        return 1
    return 0
