"""Author a Policy: start one, review and pin versions, lock and check it.

gateseal policy lock and gateseal policy add read facts from upstream. They
resolve each reviewed version through its Tool Kind and write the Policy Lock
with the lockfiles under locks/ that it names, and delete each lockfile there
that it no longer names. gateseal policy outdated, in tool_releases, reads
only which releases upstream has. Every other command, gateseal policy check
included, loads a policy offline and refuses a lock that disagrees with
policy.toml or with its lockfiles.
"""

import contextlib
import http.client
import json
import os
import platform
import tempfile
import urllib.error
import urllib.request
from collections.abc import Callable, Collection, Generator, Iterable, Mapping
from pathlib import Path
from typing import cast

from gateseal import __version__, npm_tool, policy_toml, sources
from gateseal.diagnostics import GatesealError, Note, Result
from gateseal.directory_locks import exclusive
from gateseal.managed_files import (
    make_parents,
    read,
    read_optional,
    remove,
    write_atomic,
)
from gateseal.policy import (
    LOCK,
    LOCK_COMMAND,
    LOCKFILE_NAME,
    LOCKS,
    POLICY,
    Policy,
    Review,
    bundled_root,
    load_bundled_policy,
    load_policy,
    read_record,
    require_compatible,
    review_policy,
    split_record,
)
from gateseal.processes import execute, find_tool
from gateseal.python_releases import first_trusted, trusted
from gateseal.setup import PYTHON
from gateseal.tools.mise import archives, require_mise
from gateseal.tools.model import Catalog, MissingUpstream, Release
from gateseal.tools.node import NAME as NODE
from gateseal.tools.node import Node, lock_node, read_node
from gateseal.validation import canonical, decode_json, mapping, nested
from gateseal.validation import version as stable_version

README = "README.md"
"""The guide policy init writes beside the policy, which gateseal never reads."""

TIMEOUT = 60  # pytestmut: skip[num.shift] -- any timeout near a minute serves
"""Seconds a download may wait for the server before it fails."""


class Releases:
    """The upstream that policy commands read: Git tags and release files.

    Tags come through the user's Git, as a policy release does, so Git's
    credentials and url.<base>.insteadOf apply. Release files come over HTTPS
    with the proxy and trust settings Python reads from the environment.
    npm resolves lockfiles on node, the policy's Node, as a hook's npm installs.
    A failed read's next step is to rerun the command that started it.
    Without run_code, it runs no code of a release, so it reads no preset.
    """

    node: Node

    def __init__(
        self, git: str, scratch: Path, rerun: str, run_code: bool = True
    ) -> None:
        self.git = git
        self.scratch = scratch
        self.rerun = rerun
        self.run_code = run_code

    def tags(self, repository: str) -> Iterable[str]:
        with self._origin(repository) as origin:
            return origin.tags()

    def tagged(self, repository: str, tag: str) -> str | None:
        with self._origin(repository) as origin:
            return origin.peeled(tag)

    @contextlib.contextmanager
    def _origin(self, repository: str) -> Generator[sources.Remote]:
        try:
            with sources.remote(
                self.git, self.scratch, repository, subject="the repository"
            ) as origin:
                yield origin
        except GatesealError as exc:
            raise GatesealError(
                "upstream_unavailable",
                str(exc),
                4,
                f"Check that git ls-remote {repository} works, then rerun "
                f"{self.rerun}.",
            ) from exc

    def download(self, url: str) -> bytes | None:
        try:
            with urllib.request.urlopen(url, timeout=TIMEOUT) as response:
                return response.read()
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return None
            detail = f"HTTP {exc.code}"
        except (OSError, http.client.HTTPException) as exc:
            detail = str(exc) or type(exc).__name__
        raise GatesealError(
            "upstream_unavailable",
            f"Cannot download {url}: {detail}",
            4,
            f"Check that this machine reaches {url}, then rerun {self.rerun}.",
        )

    def lockfile(
        self, dependencies: Mapping[str, str], tool: str, version: str
    ) -> dict[str, object]:
        _, folder = self._npm(dependencies, None, "resolve", tool, version)
        lockfile = decode_json((folder / "package-lock.json").read_bytes())
        lockfile.pop("name", None)
        return lockfile

    def evaluate(
        self,
        lockfile: Mapping[str, object],
        program: Path,
        argument: object,
        tool: str,
        version: str,
    ) -> object:
        if not self.run_code:
            raise GatesealError(
                "review_by_hand",
                f"Locking {tool} {version} runs the code of its packages to read "
                "its presets, so a job that can push to this repository does not.",
                next_step=f"Review {tool} {version}, then run {self.rerun} in the "
                "policy directory.",
            )
        return self._evaluate(lockfile, program, argument, tool, version)

    def _evaluate(
        self,
        lockfile: Mapping[str, object],
        program: Path,
        argument: object,
        tool: str,
        version: str,
    ) -> object:
        dependencies = cast(
            Mapping[str, str], nested(lockfile, "packages", "", "dependencies")
        )
        node, folder = self._npm(dependencies, lockfile, "install", tool, version)
        command, env = npm_tool.on_node(
            node, str(program), [str(folder), json.dumps(argument)]
        )
        run = execute(command, folder, env, allow_failure=True)
        if run.returncode:
            detail = run.stderr.decode("utf-8", "replace").strip()
            raise GatesealError(
                "tool_failed",
                f"Node cannot run {program.name} on the packages of {tool} {version}: "
                f"{detail}",
                4,
                f"Check that the packages of {tool} {version} load on Node "
                f"{self.node.version}, then rerun {self.rerun}.",
            )
        return decode_json(run.stdout)

    def _npm(
        self,
        dependencies: Mapping[str, str],
        lockfile: Mapping[str, object] | None,
        doing: str,
        tool: str,
        version: str,
    ) -> tuple[str, Path]:
        """Run npm on the policy's Node in a new folder; return Node's and the folder.

        Without lockfile, npm resolves dependencies into package-lock.json;
        with it, npm ci installs exactly its packages. A package or version
        that the registry lacks is MissingUpstream; any other failure is
        upstream_unavailable.
        """
        require_mise(dict(os.environ))
        folder = Path(tempfile.mkdtemp(dir=self.scratch))
        (folder / "package.json").write_bytes(canonical({"dependencies": dependencies}))
        arguments = ["install", "--package-lock-only"]
        if lockfile is not None:
            (folder / "package-lock.json").write_bytes(canonical(lockfile))
            arguments = ["ci"]
        try:
            node = npm_tool.pinned_node(
                self.node.version, archives(self.node.platforms)
            )
        except npm_tool.Stopped as stopped:
            step = f"Then rerun {self.rerun}."
            raise GatesealError("upstream_unavailable", str(stopped), 4, step) from None
        command, env = npm_tool.npm_in(node, str(folder), arguments)
        run = execute(command, folder, env, allow_failure=True)
        if run.returncode:
            detail = run.stderr.decode("utf-8", "replace").strip()
            text = f"npm cannot {doing} the packages of {tool} {version}: {detail}"
            if "E404" in detail or "ETARGET" in detail:
                raise MissingUpstream("upstream_release_missing", text, tool, version)
            step = f"Check that npm reaches its registry, then rerun {self.rerun}."
            raise GatesealError("upstream_unavailable", text, 4, step)
        return node, folder


class Snapshot:
    """The policy files a command read, which must not change before it writes.

    A command reads each file once and may then wait on upstream for a minute.
    It writes only while every file it read still holds what it read, so an
    edit made meanwhile, by a person or another command, is never replaced by
    an older copy.
    """

    def __init__(self, root: Path) -> None:
        self.root = root
        self.seen: dict[str, bytes | None] = {}

    def read_optional(self, name: str) -> bytes | None:
        if name not in self.seen:
            self.seen[name] = read_optional(self.root, name, non_executable=True)
        return self.seen[name]

    def read(self, name: str) -> bytes:
        data = self.read_optional(name)
        if data is None:
            raise FileNotFoundError(name)
        return data

    def unnamed_lockfiles(self, named: Collection[str]) -> dict[str, None]:
        """Return each lockfile under locks/ that named lacks, to delete.

        Only a name that gateseal could write counts. Each is read, so a
        change to it before the write stops the write.
        """
        found = sorted((self.root / LOCKS).glob("*"))
        unnamed = [
            f"{LOCKS}/{p.name}" for p in found if LOCKFILE_NAME.fullmatch(p.name)
        ]
        unnamed = [name for name in unnamed if name not in named]
        for name in unnamed:
            self.read_optional(name)
        return dict.fromkeys(unnamed)

    def write(self, files: dict[str, bytes | None]) -> tuple[str, ...]:
        """Write each file whose content changed, in order, and return their names.

        None deletes a file. A lock on the policy directory makes the
        comparison and the writes one step for every policy command. A file
        keeps its permissions, and a new one is written as init writes it.
        """
        changed: list[str] = []
        with exclusive(self.root, wait=True):
            for name, data in self.seen.items():
                if read_optional(self.root, name, non_executable=True) != data:
                    raise GatesealError(
                        "policy_changed",
                        f"{name} changed while this command ran, so it wrote nothing.",
                        next_step="Run the command again.",
                    )
            for name, new in files.items():
                old, path = self.read_optional(name), self.root / name
                if new == old:
                    continue
                if new is None:
                    remove(self.root, name)
                else:
                    mode = 0o644
                    if old is not None:
                        # pytestmut: off[num.shift] -- reading it refused execute bits
                        mode = path.stat().st_mode & 0o666
                        # pytestmut: on
                    make_parents(self.root, name)
                    write_atomic(path, new, mode)
                changed.append(name)
        return tuple(changed)


def _note(policy: Policy) -> Note:
    return Note(
        "info",
        "policy",
        f"Policy {policy.release}, digest {policy.content_digest}.",
    )


def _notes(policy: Policy) -> tuple[Note, ...]:
    """Return the policy's note, and one for each tool whose presets give rules."""
    return (
        _note(policy),
        *(
            Note(
                "info",
                "presets",
                f"The {name} configuration takes only the rules of its presets. "
                "Its files, parser and plugins apply; a preset's other settings, "
                "such as parser options, do not.",
            )
            for name, tool in policy.tools.items()
            if tool.release.presets
        ),
    )


def init(root: Path) -> Result:
    """Write the bundled reference policy and its README into a new directory.

    The directory may exist only when it is empty, so init never replaces a
    file.
    """
    root.mkdir(parents=True, exist_ok=True)
    if any(root.iterdir()):
        raise GatesealError(
            "directory_not_empty",
            f"{root} is not empty; policy init writes only into a new or empty "
            "directory.",
            next_step="Name a new or empty directory.",
        )
    policy = load_bundled_policy()
    files = {asset.path: asset.content for asset in policy.assets}
    # pytestmut: off[bool.literal] -- the wheel's README is never executable
    files[README] = read(bundled_root(), README, non_executable=True)
    # pytestmut: on
    for name, content in files.items():
        (root / name).parent.mkdir(exist_ok=True)
        write_atomic(root / name, content, 0o644)
    return Result(
        "policy init",
        "initialized",
        f"Started a policy in {root} from the bundled policy.",
        changed=tuple(files),
        next_steps=(
            f"Read {README}, set release in policy.toml, and edit policy.toml "
            "and rules/. Then run gateseal policy lock.",
        ),
        notes=(_note(load_policy(Snapshot(root).read)),),
    )


UNKEPT = frozenset({"policy_lock_missing", "policy_lock_edited", "invalid_field"})
"""The refusals of a recorded version that its kind resolves again: a missing
or edited lockfile, or a record that is not one. A failed read still stops."""


def _recorded(
    data: bytes | None, reader: Callable[[str], bytes]
) -> tuple[dict[str, dict[str, object]], object]:
    """Return each version's record in an existing lock, by tool and version.

    The lock's node record, or None, comes second. Only the structure that
    holds the records must be intact; each kind and lock_node compare a
    record with upstream themselves. A record whose lockfile is missing or
    edited is not kept, so its kind resolves it again.
    """
    if data is None:
        return {}, None

    def kept(name: str, version: str, record: object) -> object:
        try:
            return read_record(name, version, record, reader)[0]
        except GatesealError as exc:
            if exc.code not in UNKEPT:
                raise
            return None

    try:
        document = decode_json(data)
        components = mapping(document.get("components"), "components")
        records = {
            name: mapping(
                mapping(value, f"components.{name}").get("versions"),
                f"components.{name}.versions",
            )
            for name, value in components.items()
        }
    except GatesealError as exc:
        raise GatesealError(
            "policy_lock_edited",
            f"{LOCK} cannot be read, so its facts cannot be kept: {exc}",
            next_step=f"Restore {LOCK} from Git, or delete it to resolve every "
            f"reviewed version again, then run {LOCK_COMMAND}.",
        ) from exc
    return {
        name: {
            version: kept(name, version, record) for version, record in versions.items()
        }
        for name, versions in records.items()
    }, document.get(NODE)


@contextlib.contextmanager
def open_upstream(rerun: str, *, run_code: bool = True) -> Generator[Releases]:
    """Yield the upstream for one command, which rerun names in a next step."""
    release = platform.python_version()
    if not trusted(release):
        raise GatesealError(
            "untrusted_python",
            f"Python {release} trusts compromised certificates, so gateseal "
            "reads nothing from upstream with it.",
            4,
            f"Run uv tool install --reinstall --python {first_trusted(PYTHON)} "
            f"gateseal=={__version__}, then rerun {rerun}.",
        )
    with tempfile.TemporaryDirectory(prefix="gateseal-") as scratch:
        yield Releases(find_tool("git"), Path(scratch), rerun, run_code)


def _resolve(
    reader: Callable[[str], bytes],
    existing: bytes | None,
    rerun: str,
    *,
    run_code: bool = True,
) -> tuple[dict[str, bytes], Policy]:
    """Return the Policy Lock of every version the policy reviews, and the policy.

    The files come by name: each lockfile, then policy.lock. A fact the
    existing lock records is kept and must equal upstream's; only a version
    or platform without one gets new facts. The new lock must pass the check
    every load runs.
    """
    review = review_policy(reader)
    recorded, node = _recorded(existing, reader)
    with open_upstream(rerun, run_code=run_code) as upstream:
        document: dict[str, object] = {"generated_by": LOCK_COMMAND}
        if review.node is not None:
            document[NODE] = lock_node(review.node, node, upstream)
            upstream.node = read_node(review.node, document[NODE])
        components: dict[str, object] = {}
        files: dict[str, bytes] = {}
        for name, catalog in sorted(review.catalogs.items()):
            definition, kept = review.definitions[name], recorded.get(name, {})
            versions: dict[str, object] = {}
            for version in sorted(catalog.requires):
                record = definition.source.lock(
                    definition,
                    review.uses[name],
                    catalog,
                    version,
                    kept.get(version),
                    upstream,
                )
                versions[version], lockfile = split_record(name, version, record)
                if lockfile is not None:
                    files[lockfile.path] = lockfile.content
            components[name] = {"versions": versions}
        document["components"] = components
    files[LOCK] = canonical(document)
    return files, load_policy(
        lambda name: files[name] if name in files else reader(name)
    )


def lock(root: Path) -> Result:
    """Resolve every reviewed version from upstream and write the Policy Lock.

    A refusal writes nothing, so a rerun converges.
    """
    snapshot = Snapshot(root)
    files, policy = _resolve(snapshot.read, snapshot.read_optional(LOCK), LOCK_COMMAND)
    return Result(
        "policy lock",
        "locked",
        f"{LOCK} holds the facts of every version policy.toml reviews.",
        changed=snapshot.write(files | snapshot.unnamed_lockfiles(files)),
        notes=_notes(policy),
    )


def _parse_request(review: Review, tool: str, requested: str) -> tuple[Catalog, str]:
    """Return tool's catalog and the exact version requested, a stable release."""
    catalog = review.catalogs.get(tool)
    if catalog is None:
        raise GatesealError(
            "unknown_component",
            f"{POLICY} has no tool {tool}; it lists "
            f"{', '.join(sorted(review.catalogs))}.",
        )
    try:
        return catalog, stable_version(requested, "version")
    except GatesealError:
        raise GatesealError(
            "invalid_invocation",
            f"Name an exact {tool} release as major.minor.patch, such as 1.10.0, "
            f"not {requested!r}.",
        ) from None


def _pin_step(catalog: Catalog, tool: str, exact: str) -> tuple[str, ...]:
    """Return the step that makes exact tool's pin, or none when it is."""
    if catalog.pin == exact:
        return ()
    return (
        f"Review the diff of {LOCK}. To make {tool} {exact} the pin, run "
        f"gateseal policy pin {tool} {exact} in the policy directory.",
    )


def add(root: Path, tool: str, requested: str, *, run_code: bool = True) -> Result:
    """Review an exact version of tool, and lock its facts from upstream.

    The version goes into the tool's reviewed list in policy.toml and its
    facts into the lock, resolved as gateseal policy lock resolves them. Both
    files are written only after every fact checks, policy.toml first, so an
    interrupted add leaves a stale lock that gateseal policy lock completes.
    """
    snapshot = Snapshot(root)
    catalog, exact = _parse_request(review_policy(snapshot.read), tool, requested)
    source = snapshot.read(POLICY)
    new = exact not in catalog.requires
    edited = policy_toml.reviewed(source, tool, exact) if new else source
    command = f"gateseal policy add {tool} {exact}"
    try:
        files, policy = _resolve(
            lambda name: edited if name == POLICY else snapshot.read(name),
            snapshot.read_optional(LOCK),
            command,
            run_code=run_code,
        )
    except MissingUpstream as exc:
        if not new or (exc.name, exc.version) != (tool, exact):
            raise
        raise GatesealError(
            exc.code,
            str(exc),
            next_step=f"Check that {exc.release} is released, then run "
            f"{command} again.",
        ) from None
    return Result(
        "policy add",
        "added",
        f"{POLICY} reviews {tool} {exact}, and {LOCK} holds its facts.",
        changed=snapshot.write(
            {POLICY: edited} | files | snapshot.unnamed_lockfiles(files)
        ),
        next_steps=_pin_step(catalog, tool, exact),
        notes=_notes(policy),
    )


def pin(root: Path, tool: str, requested: str) -> Result:
    """Make a reviewed version tool's pin, which every pin's requires must allow.

    The previous pin stays reviewed, so a repository may keep it through a
    Version Exception. Only policy.toml changes, since the lock records no pin.
    """
    snapshot = Snapshot(root)
    review = review_policy(snapshot.read)
    catalog, exact = _parse_request(review, tool, requested)
    if exact not in catalog.requires:
        raise GatesealError(
            "version_unreviewed",
            f"{POLICY} does not review {tool} {exact}, so it cannot be the pin.",
            next_step=f"Run gateseal policy add {tool} {exact} in the policy "
            "directory first.",
        )
    pins = {
        name: Release(other.pin, other.requires[other.pin])
        for name, other in review.catalogs.items()
    }
    require_compatible(
        pins | {tool: Release(exact, catalog.requires[exact])},
        "requires_conflict",
        "pins",
        next_step="Move the other pin first, or change requires in policy.toml.",
    )
    source, moved = snapshot.read(POLICY), catalog.pin != exact
    edited = policy_toml.pinned(source, tool, exact) if moved else source
    policy = load_policy(lambda name: edited if name == POLICY else snapshot.read(name))
    kept = (
        f" {catalog.pin} stays reviewed, so a repository may keep it through a "
        "Version Exception."
        if moved
        else ""
    )
    return Result(
        "policy pin",
        "pinned",
        f"{POLICY} pins {tool} {exact}.{kept}",
        changed=snapshot.write({POLICY: edited}),
        notes=(_note(policy),),
    )


def check(root: Path) -> Result:
    return Result(
        "policy check",
        "consistent",
        f"policy.toml, its rules and {LOCK} agree.",
        notes=(_note(load_policy(Snapshot(root).read)),),
    )
