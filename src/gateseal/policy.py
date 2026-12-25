"""Load a policy: policy.toml, the files it names, and its Policy Lock.

policy.lock records every fact that gateseal policy lock read from upstream
for each reviewed version. A tool from npm's facts include npm's lockfile,
which is too long to review among the others. So policy.lock keeps only its
SHA-256, and the lockfile is a file of its own under locks/, in the bytes that
configure writes into a repository. This module joins each such file into its
record on load and splits it out on write, so the kinds see one record.
"""

import hashlib
import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from importlib.resources import files
from pathlib import Path

from gateseal import __version__
from gateseal.diagnostics import GatesealError
from gateseal.managed_files import read
from gateseal.paths import resolved
from gateseal.policy_tools import (
    EXCLUDE,
    RESERVED,
    HookChoice,
    Toolset,
    read_toolset,
)
from gateseal.tools.choices import Choice
from gateseal.tools.model import (
    NAME,
    Catalog,
    Release,
    Scope,
    Tool,
    ToolDefinition,
    ToolUse,
    lock_failure,
)
from gateseal.tools.node import NAME as NODE
from gateseal.tools.node import read_node
from gateseal.validation import (
    STABLE,
    canonical,
    decode_json,
    digest,
    fields,
    gateseal_version,
    gateseal_version_key,
    mapping,
    parse_toml,
    sequence,
    string,
    version,
    version_key,
)

SCHEMAS = frozenset({6})
"""The policy schemas this compiler reads."""

INHERITANCE = frozenset({"base", "extend", "extends", "include", "inherit"})


@dataclass(frozen=True)
class Asset:
    path: str
    content: bytes


POLICY = "policy.toml"
"""The file a policy's authors edit, which names the rest of the policy."""

LOCK = "policy.lock"
"""The Policy Lock: every fact derived from upstream, which nobody edits."""

LOCK_COMMAND = "gateseal policy lock"
"""The command that writes the Policy Lock, which its generated_by names."""

LOCKS = "locks"
"""The folder beside policy.lock that holds npm's lockfile of each version."""

LOCKFILE_SUFFIX = ".package-lock.json"
"""The end of each lockfile's name."""

LOCKFILE_NAME = re.compile(
    rf"{NAME.pattern}-{STABLE.pattern}{re.escape(LOCKFILE_SUFFIX)}"
)
"""The name of a file in LOCKS that lockfile_path can give, so gateseal may
delete it. Any other file there is the author's."""

LOCKFILE = "lockfile"
"""The field of a record as the kinds read it that holds npm's lockfile."""

LOCKFILE_SHA256 = "lockfile_sha256"
"""The field of a record in policy.lock that holds the SHA-256 of its lockfile."""


def lockfile_path(tool: str, version: str) -> str:
    """Return the policy file of tool's lockfile at version.

    A version has no hyphen, so no two tools' files share a name.
    """
    return f"{LOCKS}/{tool}-{version}{LOCKFILE_SUFFIX}"


def read_record(
    tool: str, version: str, record: object, read_asset: Callable[[str], bytes]
) -> tuple[dict[str, object], Asset | None]:
    """Return a version's record from policy.lock as the kinds read it, and
    the policy file of its lockfile, if it names one.

    policy.lock names a lockfile by its SHA-256, and the kinds get the
    lockfile in its place. The file must hold exactly the bytes that
    split_record writes. A lockfile inside the record is refused, so
    policy.lock never shows a tree that the file under locks/ does not hold.
    """
    field = f"components.{tool}.versions.{version}"
    found = dict(mapping(record, field))
    path = lockfile_path(tool, version)
    if LOCKFILE in found:
        raise lock_failure(
            "policy_lock_edited",
            f"{LOCK} holds the lockfile of {tool} {version}, which belongs in {path}.",
        )
    if LOCKFILE_SHA256 not in found:
        return found, None
    sha256 = digest(found.pop(LOCKFILE_SHA256), f"{field}.{LOCKFILE_SHA256}")
    try:
        data = read_asset(path)
    except FileNotFoundError:
        raise lock_failure(
            "policy_lock_missing", f"The policy has no {path}, which {LOCK} names."
        ) from None
    try:
        lockfile: object = decode_json(data)
    except GatesealError:
        lockfile = None
    if hashlib.sha256(data).hexdigest() != sha256 or canonical(lockfile) != data:
        raise lock_failure(
            "policy_lock_edited",
            f"{path} is not the file whose SHA-256 {LOCK} records; it was edited.",
        )
    return found | {LOCKFILE: lockfile}, Asset(path, data)


def split_record(
    tool: str, version: str, record: Mapping[str, object]
) -> tuple[dict[str, object], Asset | None]:
    """Return a kind's record as policy.lock holds it, and its lockfile's file.

    It undoes read_record.
    """
    if LOCKFILE not in record:
        return dict(record), None
    found = dict(record)
    data = canonical(found.pop(LOCKFILE))
    found[LOCKFILE_SHA256] = hashlib.sha256(data).hexdigest()
    return found, Asset(lockfile_path(tool, version), data)


PATH_CHOICE = re.compile(r"[A-Za-z0-9._-]+(?:/[A-Za-z0-9._-]+)*")
"""A repository-relative path a choice may name: portable characters only, so
its rendering never depends on a regular expression library's escaping."""

ASSET = re.compile(r"[a-z0-9][a-z0-9._-]*(?:/[a-z0-9][a-z0-9._-]*)*")
"""A policy asset name: lowercase, so no two names collide on a case-insensitive
file system."""


def paths_choice(value: object, field: str) -> tuple[str, ...]:
    """Validate a list of unique repository-relative paths without a final slash."""
    names = tuple(string(item, field) for item in sequence(value, field))
    for name in names:
        if not PATH_CHOICE.fullmatch(name) or {".", ".."} & set(name.split("/")):
            raise GatesealError(
                "invalid_choice",
                f"{field} takes repository-relative paths of letters, digits, "
                f"., _ and -, such as vendor or docs/generated, without a final "
                f"slash, not {name!r}.",
            )
    if len(set(names)) != len(names):
        raise GatesealError("invalid_choice", f"{field} lists a path twice.")
    return names


ChoiceValue = str | tuple[str, ...]
"""A choice's value. A definition's choice holds one string, a path choice paths."""

ChoiceParser = Callable[[object, str], ChoiceValue]
"""Return a choice's value for its field, or fail with invalid_choice."""

CHOICES: dict[str, ChoiceParser] = {EXCLUDE: paths_choice}
"""The choices the compiler itself renders, by name.

Any capability may expose one. The definitions of a capability's tools and
its hook choices declare the others, and no definition or alternative may
declare a name of RESERVED.
"""

Declared = Choice | HookChoice
"""A choice that a tool's definition or a capability's hook choices declare."""


def declared_choices(
    tools: Iterable[tuple[str, ToolDefinition]],
    hook_choices: Mapping[tuple[str, str], HookChoice],
) -> dict[tuple[str, str], Declared]:
    """Return each choice the policy declares, by capability and name.

    tools pairs each tool's capability with its definition. A choice name of
    a capability must mean one choice, so no two of its tools and hook
    choices may declare one name, and no definition may declare a name of
    RESERVED.
    """
    declared: dict[tuple[str, str], Declared] = dict(hook_choices)
    for capability, definition in tools:
        for name, choice in definition.choices.items():
            if name in RESERVED or (capability, name) in declared:
                raise GatesealError(
                    "invalid_field",
                    f"tools.{definition.name} declares the choice {name}, which "
                    f"another tool of {capability}, its alternatives or gateseal "
                    "itself declares.",
                )
            declared[capability, name] = choice
    return declared


def choice_parser(
    declared: Mapping[tuple[str, str], Declared], capability: str, name: str
) -> ChoiceParser:
    """Return the validation of the choice name of capability.

    CHOICES comes first, then the choices of declared_choices. A choice
    neither defines fails with unsupported_choice.
    """
    if name in CHOICES:
        return CHOICES[name]
    if (capability, name) not in declared:
        raise _undefined_choice(capability, name)
    return declared[capability, name].parse


def _undefined_choice(capability: str, name: str) -> GatesealError:
    return GatesealError(
        "unsupported_choice",
        f"gateseal defines no choice {capability}.{name} for this policy's "
        "capabilities.",
    )


@dataclass(frozen=True)
class Policy:
    """One validated policy release.

    capabilities lists what the policy offers, in the order a selection
    compiles them. tools holds every tool of every capability by name, in
    capability then tool order, at the policy's pin: its reviewed versions,
    the hooks the policy runs and the configuration it copies into the tool's
    owned output.
    """

    release: str
    minimum_compiler: str
    capabilities: tuple[str, ...]
    tools: Mapping[str, Tool]
    hook_choices: Mapping[tuple[str, str], HookChoice]
    choices: Mapping[tuple[str, str], ChoiceValue]
    assets: tuple[Asset, ...]
    content_digest: str
    time_budget_seconds: int | None

    @property
    def declared(self) -> dict[tuple[str, str], Declared]:
        """Return the choices that tools and hook choices declare, by key."""
        return declared_choices(
            ((tool.use.capability, tool.definition) for tool in self.tools.values()),
            self.hook_choices,
        )


@dataclass(frozen=True)
class Review:
    """What a policy's authors edit: policy.toml and the rule files it names.

    definitions holds every tool the capabilities name, uses how the policy
    uses it, and catalogs its pin and reviewed versions, each by tool name in
    capability then tool order. The Policy Lock adds each reviewed version's
    facts. node is the Node version that policy.toml pins for the tools on
    Node, or None when no tool runs on Node.
    """

    release: str
    minimum_compiler: str
    node: str | None
    capabilities: tuple[str, ...]
    definitions: Mapping[str, ToolDefinition]
    uses: Mapping[str, ToolUse]
    hook_choices: Mapping[tuple[str, str], HookChoice]
    catalogs: Mapping[str, Catalog]
    choices: Mapping[tuple[str, str], ChoiceValue]
    assets: tuple[Asset, ...]
    time_budget_seconds: int | None


CONTENT = b"gateseal-policy-content-v1\0"


def content_stream(assets: tuple[Asset, ...]) -> bytes:
    """Return the bytes a policy's content digest covers: every asset by path."""
    records = [CONTENT]
    for asset in sorted(assets, key=lambda a: a.path.encode("utf-8")):
        path = asset.path.encode("utf-8")
        records += [len(path).to_bytes(8, "big"), path]
        records += [len(asset.content).to_bytes(8, "big"), asset.content]
    return b"".join(records)


def content_digest(assets: tuple[Asset, ...]) -> str:
    return "sha256:" + hashlib.sha256(content_stream(assets)).hexdigest()


def parse_content_stream(data: bytes) -> dict[str, bytes]:
    """Return the assets of a content stream by path, or raise ValueError."""
    if not data.startswith(CONTENT):
        raise ValueError("not a policy content stream")
    assets: dict[str, bytes] = {}
    offset = len(CONTENT)

    def take() -> bytes:
        nonlocal offset
        size = int.from_bytes(data[offset : offset + 8], "big")
        start, offset = offset + 8, offset + 8 + size
        if offset > len(data):
            raise ValueError("truncated policy content stream")
        return data[start:offset]

    while offset < len(data):
        path = take().decode("utf-8")
        assets[path] = take()
    return assets


def _compatibility(document: dict[str, object], compiler_version: str) -> str:
    """Check schema and minimum_compiler before any other field is read.

    A later schema or a newer compiler's optional field must stop here with a
    step to change compilers, not as an unknown field.
    """
    found = document.get("schema")
    if type(found) is not int:
        raise GatesealError("invalid_field", "Policy schema must be an integer.")
    supported = ", ".join(str(item) for item in sorted(SCHEMAS))
    if found not in SCHEMAS:
        raise GatesealError(
            "unsupported_schema",
            f"The policy uses schema {found}; gateseal {compiler_version} reads "
            f"policy schema {supported}.",
            next_step="Use a gateseal compiler that reads this policy's schema, "
            "or a policy release for this compiler.",
        )
    minimum = gateseal_version(document.get("minimum_compiler"), "minimum_compiler")
    if gateseal_version_key(compiler_version) < gateseal_version_key(minimum):
        raise GatesealError(
            "incompatible_compiler",
            f"The policy requires gateseal {minimum} or newer; this is "
            f"{compiler_version}.",
            next_step=f"Use gateseal {minimum} or newer.",
        )
    inherited = sorted(INHERITANCE & set(document))
    if inherited:
        raise GatesealError(
            "policy_inheritance",
            f"The policy names {', '.join(inherited)}, but a policy is one "
            "flat release.",
            next_step="Derive the policy from its base when you author it, and "
            "publish the flat result.",
        )
    return minimum


TIME_BUDGET = "time_budget_seconds"
"""The optional top-level field that sets the gate's time budget in seconds."""


def _time_budget(value: object) -> int | None:
    if value is None:
        return None
    if type(value) is not int or value < 1:
        raise GatesealError(
            "invalid_field",
            f"{TIME_BUDGET} must be a positive whole number of seconds, such as "
            "300 for five minutes.",
        )
    return value


def _require_node(node: str | None, definitions: Mapping[str, ToolDefinition]) -> None:
    """Require policy.toml's node exactly when a tool runs on Node.

    A node without such a tool is refused, so the Policy Lock never holds a
    Node that no hook starts.
    """
    tools = [name for name, item in definitions.items() if item.source.on_node]
    if tools and node is None:
        raise GatesealError(
            "invalid_field",
            f"{POLICY} needs {NODE}, the version of Node for {', '.join(tools)}.",
            next_step=f'Add {NODE} = "<major.minor.patch>" at the top of {POLICY}, '
            "then run gateseal policy lock.",
        )
    if node is not None and not tools:
        raise GatesealError(
            "invalid_field",
            f"{POLICY} pins {NODE}, but no tool of the policy runs on Node.",
            next_step=f"Remove {NODE} from {POLICY}.",
        )


def review_policy(
    read_asset: Callable[[str], bytes], *, compiler: str = __version__
) -> Review:
    """Validate the edited part of one flat policy, whose files read_asset returns.

    read_asset raises FileNotFoundError for a name the source lacks.
    """
    assets: list[Asset] = []

    def asset(value: str, field: str, extension: str) -> bytes | None:
        if not ASSET.fullmatch(value) or {".", ".."} & set(value.split("/")):
            raise GatesealError(
                "unsafe_path",
                f"{field} names {value!r}; policy files have contained relative "
                "names of lowercase letters, digits, ., _ and -.",
            )
        if not value.endswith(extension):
            raise GatesealError(
                "invalid_field",
                f"{field} names {value}, but policy data for it is a {extension} file.",
            )
        if value in {item.path for item in assets}:
            raise GatesealError(
                "duplicate_identifier", "Policy assets must have distinct names."
            )
        try:
            content = read_asset(value)
        except FileNotFoundError:
            return None
        assets.append(Asset(value, content))
        return content

    source = asset(POLICY, "policy", ".toml")
    if source is None:
        raise GatesealError("missing_policy_asset", f"The policy has no file {POLICY}.")
    document = mapping(parse_toml(source), "policy")
    minimum = _compatibility(document, gateseal_version(compiler, "compiler_version"))
    time_budget = _time_budget(document.pop(TIME_BUDGET, None))
    node = document.pop(NODE, None)
    node = None if node is None else version(node, NODE)
    required = {"schema", "release", "minimum_compiler", "capabilities"}
    extra = sorted(set(document) - required)
    if extra:
        raise GatesealError(
            "invalid_field",
            f"{POLICY} has {', '.join(extra)} at its top level, which holds only "
            "schema, release, minimum_compiler, capabilities and the optional "
            f"{TIME_BUDGET} and {NODE}.",
            next_step="Write each tool as capabilities.<capability>.tools.<tool>, "
            "with its pin and reviewed versions, and each choice in "
            "capabilities.<capability>.choices.",
        )
    document = fields(document, required, "policy")
    release = string(document["release"], "release")
    if len(release) > 128 or not release.isprintable():
        raise GatesealError(
            "invalid_field", "Policy release must be a short printable label."
        )
    toolset = read_toolset(document["capabilities"], read_asset, asset)
    _require_node(node, toolset.definitions)
    catalogs = toolset.catalogs
    require_compatible(
        {
            name: Release(catalog.pin, catalog.requires[catalog.pin])
            for name, catalog in catalogs.items()
        },
        "incompatible_policy",
        "pins",
    )
    exposed = _exposed(toolset)
    for name, use in toolset.uses.items():
        for choice_name, choice in toolset.definitions[name].choices.items():
            default = exposed.get((use.capability, choice_name))
            if isinstance(default, str):
                field = f"capabilities.{use.capability}.choices.{choice_name}"
                choice.require(default, name, catalogs[name].pin, field)
    return Review(
        release,
        minimum,
        node,
        toolset.capabilities,
        toolset.definitions,
        toolset.uses,
        toolset.hook_choices,
        catalogs,
        exposed,
        tuple(assets),
        time_budget,
    )


def load_policy(
    read_asset: Callable[[str], bytes], *, compiler: str = __version__
) -> Policy:
    """Validate one flat policy whose files read_asset returns by relative name.

    Its Policy Lock must hold exactly the facts of the versions it reviews,
    as gateseal policy lock writes them, and each lockfile it names.
    """
    review = review_policy(read_asset, compiler=compiler)
    try:
        data = read_asset(LOCK)
    except FileNotFoundError:
        raise lock_failure(
            "policy_lock_missing", f"The policy has no {LOCK}."
        ) from None
    records, recorded = _records(data, review.catalogs, review.node)
    tools: dict[str, Tool] = {}
    lockfiles: list[Asset] = []
    try:
        node = None if review.node is None else read_node(review.node, recorded)
        for name, use in review.uses.items():
            definition = review.definitions[name]
            versions: dict[str, object] = {}
            for reviewed, record in records[name].items():
                versions[reviewed], lockfile = read_record(
                    name, reviewed, record, read_asset
                )
                if lockfile is not None:
                    lockfiles.append(lockfile)
            tools[name] = definition.source.offer(
                definition, use, review.catalogs[name], versions, node
            )
    except GatesealError as exc:
        if exc.code != "invalid_field":
            raise
        raise lock_failure("policy_lock_edited", f"{LOCK}: {exc}") from exc
    assets = (*review.assets, Asset(LOCK, data), *lockfiles)
    return Policy(
        review.release,
        review.minimum_compiler,
        review.capabilities,
        tools,
        review.hook_choices,
        review.choices,
        assets,
        content_digest(assets),
        review.time_budget_seconds,
    )


def _records(
    data: bytes, catalogs: Mapping[str, Catalog], node: str | None
) -> tuple[dict[str, dict[str, object]], object]:
    """Return each reviewed version's Policy Lock record, by tool and version.

    The lock must be the canonical JSON that gateseal policy lock writes, with
    a record for exactly each version the catalogs review, and a node record
    exactly when policy.toml pins node. The node record comes second.
    """
    try:
        document = mapping(decode_json(data), LOCK)
        names = {"components", "generated_by"} | ({NODE} & set(document))
        document = fields(document, names, LOCK)
        records = {
            name: mapping(
                fields(value, {"versions"}, f"components.{name}")["versions"],
                f"components.{name}.versions",
            )
            for name, value in mapping(document["components"], "components").items()
        }
    except GatesealError as exc:
        raise lock_failure("policy_lock_edited", f"{LOCK}: {exc}") from exc
    if document["generated_by"] != LOCK_COMMAND or canonical(document) != data:
        raise lock_failure(
            "policy_lock_edited",
            f"{LOCK} is not the file {LOCK_COMMAND} writes; it was edited.",
        )
    _require_node_record(node, NODE in document)
    reviewed = {name: catalog.requires for name, catalog in catalogs.items()}
    missing = [
        f"{name} {key}"
        for name, versions in sorted(reviewed.items())
        for key in sorted(versions, key=version_key)
        if key not in records.get(name, {})
    ]
    if missing:
        raise lock_failure(
            "policy_lock_stale",
            f"{LOCK} has no facts for {', '.join(missing)}, which policy.toml reviews.",
        )
    unreviewed = [
        f"{name} {key}"
        for name, versions in sorted(records.items())
        for key in sorted(versions)
        if key not in reviewed.get(name, {})
    ]
    if unreviewed:
        raise lock_failure(
            "policy_lock_unreviewed",
            f"{LOCK} lists {', '.join(unreviewed)}, which policy.toml does not review.",
        )
    return records, document.get(NODE)


def _require_node_record(node: str | None, recorded: bool) -> None:
    """Require the lock to record a Node exactly when policy.toml pins one."""
    if node is not None and not recorded:
        raise lock_failure(
            "policy_lock_stale",
            f"{LOCK} has no facts for {NODE} {node}, which {POLICY} pins.",
        )
    if node is None and recorded:
        raise lock_failure(
            "policy_lock_unreviewed",
            f"{LOCK} records {NODE}, but {POLICY} pins none.",
        )


def require_compatible(
    selected: Mapping[str, Release],
    code: str,
    subject: str,
    next_step: str = "",
) -> None:
    """Require every selected release's requirements of the others to hold.

    selected holds the tool releases one selection uses, by tool name;
    requirements of tools it lacks, such as Betterleaks without secrets, do
    not apply. The failure names both releases.
    """
    for owner, release in sorted(selected.items()):
        for name, minimum in release.requires.items():
            if name not in selected:
                continue
            found = selected[name].version
            if version_key(found) < version_key(minimum):
                raise GatesealError(
                    code,
                    f"{owner} {release.version} needs {name} {minimum} or newer, "
                    f"but the {subject} select {name} {found}.",
                    next_step=next_step,
                )


def _exposed(toolset: Toolset) -> dict[tuple[str, str], ChoiceValue]:
    """Validate the choices a policy exposes, each with its default.

    A choice that a tool definition declares renders a key into the tool's
    configuration, so the policy's own file must not set that key too. Every
    hook choice needs a default, which says which hooks run.
    """
    declared = declared_choices(
        (
            (use.capability, toolset.definitions[name])
            for name, use in toolset.uses.items()
        ),
        toolset.hook_choices,
    )
    exposed: dict[tuple[str, str], ChoiceValue] = {}
    for (capability, name), default in toolset.defaults.items():
        parse = choice_parser(declared, capability, name)
        exposed[capability, name] = parse(
            default, f"capabilities.{capability}.choices.{name}"
        )
    for (capability, name), choice in toolset.hook_choices.items():
        if (capability, name) not in exposed:
            raise GatesealError(
                "invalid_field",
                f"{choice.field} needs capabilities.{capability}.choices.{name} "
                "with its default.",
            )
    _require_unscanned(exposed, toolset)
    _require_unset_keys(exposed, toolset)
    return exposed


def _require_unscanned(
    exposed: Mapping[tuple[str, str], ChoiceValue], toolset: Toolset
) -> None:
    """Require no capability that exposes exclude to hold a tool that reads every path.

    A commit skips the excluded paths, but the gate's history scan reads every
    path, so the two would check different files. A tool with the project
    scope gets no file names, so it reads the excluded paths at a commit too.
    """
    for tool, use in toolset.uses.items():
        if (use.capability, EXCLUDE) not in exposed:
            continue
        definition = toolset.definitions[tool]
        reads = (
            "scans history"
            if definition.history is not None
            else "checks the whole project"
            if definition.scope is Scope.PROJECT
            else None
        )
        if reads is not None:
            raise GatesealError(
                "invalid_field",
                f"capabilities.{use.capability}.choices exposes {EXCLUDE}, but "
                f"{tool} in {use.capability} {reads}, which reads every "
                "path.",
                next_step=f"Move {tool} to a capability that exposes no "
                f"{EXCLUDE}, or stop exposing {EXCLUDE} in {use.capability}.",
            )


def _require_unset_keys(
    exposed: Mapping[tuple[str, str], ChoiceValue], toolset: Toolset
) -> None:
    """Require no tool's configuration to set a key that an exposed choice renders."""
    for tool, use in toolset.uses.items():
        for name, choice in toolset.definitions[tool].choices.items():
            if (
                (use.capability, name) in exposed
                and use.configuration is not None
                and choice.key in parse_toml(use.configuration)
            ):
                raise GatesealError(
                    "invalid_field",
                    f"The {tool} configuration sets {choice.key}, which "
                    f"capabilities.{use.capability}.choices.{name} sets for each "
                    "repository.",
                )


def load_policy_stream(data: bytes) -> Policy:
    """Load a policy from its content stream, as a store keeps it."""
    try:
        assets = parse_content_stream(data)
    except (ValueError, UnicodeError) as exc:
        raise GatesealError(
            "invalid_field", f"Unreadable policy content: {exc}."
        ) from exc

    def read_asset(name: str) -> bytes:
        if name not in assets:
            raise FileNotFoundError(name)
        return assets[name]

    return load_policy(read_asset)


def load_policy_tree(root: Path, *, compiler_version: str = __version__) -> Policy:
    return load_policy(
        lambda name: read(root, name, non_executable=True), compiler=compiler_version
    )


def _shipped(name: str) -> Path:
    """Return the directory of a policy that gateseal ships under data/."""
    root = files("gateseal").joinpath("data", name)
    if not isinstance(root, Path):
        raise GatesealError(
            "unsupported_resource", "Install the wheel as filesystem-backed resources."
        )
    return resolved(root)


def bundled_root() -> Path:
    """Return the directory of the bundled policy, which configure selects."""
    return _shipped("reference")


def recommended_root() -> Path:
    """Return the directory of the recommended policy, which policy init copies."""
    return _shipped("recommended")


def load_bundled_policy() -> Policy:
    return load_policy_tree(bundled_root())
