"""Install the owned pre-commit, and the launchers that a clone asks for.

gateseal installs the pre-commit version that it names, on the Python that it
names, into a folder that it owns, when a command first needs it. A newer
pre-commit there stays, because one machine serves clones on several gateseal
releases, and each release accepts its own pre-commit or a newer one. It
changes no PATH, no global Git setting and no tool that the user installed.

A local command in a clone with a Lock also makes the clone's launchers the
ones its configuration asks for, so no other repository runs pre-commit at
git commit. It removes no launcher: the push launcher stays on a branch
without checks at a push, because another branch can need it. An earlier
gateseal named a template folder in the global init.templateDir, which Git
copied into every new clone, so such a command then deletes the launcher
there, the folder once it is empty, and that setting.
"""

import contextlib
import json
import os
import re
import shlex
import sysconfig
import tempfile
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from gateseal import __version__
from gateseal.compiler_release import MINIMUM_UV, PRE_COMMIT
from gateseal.diagnostics import GatesealError, Note
from gateseal.environments import tool_environment, uv_environment
from gateseal.lfs_check import SET_UP
from gateseal.lfs_check import UPLOAD as STARTS_UPLOAD
from gateseal.managed_files import CONFIG, read_optional, write_atomic
from gateseal.processes import execute, find_tool
from gateseal.python_releases import first_trusted, trusted
from gateseal.tools.model import LAUNCHERS
from gateseal.validation import STABLE, version_key
from gateseal.worktree import Worktree

PYTHON = "3.14"
"""The Python line that gateseal installs pre-commit on."""

TEMPLATE_SETTING = "init.templateDir"
"""The global Git setting that an earlier gateseal wrote and set_up unsets."""

UPLOAD_HOOK = "hook.gateseal-lfs-upload"
"""The push hook of Git's configuration that starts the upload of Git LFS.

The push launcher takes the push hook file of Git LFS, so Git LFS set up after
the launcher cannot write its hook there. Git starts this hook beside that
file, on every branch and in every worktree of the clone, whatever
configuration each holds.
"""

NO_GIT_LFS = (
    "gateseal: This clone holds Git LFS objects, but git-lfs is not on PATH, so "
    "a push uploads none of them.\nNext: Install Git LFS, then push again."
)

UPLOAD = (
    (
        f"{UPLOAD_HOOK}.command",
        "unset GIT_CONFIG\n"
        f"git config --get-regexp {shlex.quote(SET_UP)} >/dev/null || exit 0\n"
        'test -d "$(git rev-parse --git-common-dir)/lfs" ||'
        " git config lfs.storage >/dev/null || exit 0\n"
        "command -v git-lfs >/dev/null 2>&1 ||"
        f" {{ echo {shlex.quote(NO_GIT_LFS)} >&2; exit 1; }}\n"
        "git lfs pre-push",
    ),
    (f"{UPLOAD_HOOK}.event", "pre-push"),
)
"""The settings of UPLOAD_HOOK, in the order set_up writes them.

Git refuses to start any hook while an event names no command, so the command
comes first. Git runs the command in a shell, with the push's arguments, and
adds them to its last line. The upload has a line of its own, which the Git
LFS check counts.

The command does what the hook of Git LFS does, in the clones where Git LFS
writes that hook: Git LFS writes it, and the folder of its objects, when its
filter first runs in a clone. A user's filter of Git LFS applies to every
clone, so the folder, not the filter, tells such a clone. Where git-lfs is
gone, the command stops the push, as that hook does. It reads the settings
that the push reads: GIT_CONFIG makes git config, and no other command, read
only the file it names. Beside a kept hook of Git LFS, Git LFS starts twice,
and the second start finds nothing to upload.
"""

PROBE = (
    "import importlib.metadata, platform, pre_commit.__main__; "
    "print(platform.python_version(), importlib.metadata.version('pre-commit'))"
)
"""Print the owned install's Python and pre-commit versions, once pre-commit imports.

The import is the module that python -m pre_commit runs, because a partial
install can hold pre-commit's version without its code.
"""


UTF_8 = ["-X", "utf8"]
"""Have pre-commit write the paths in a hook as UTF-8, which Git's sh reads.

Windows writes text in its code page otherwise.
"""

AGAIN = "run the command again."

PRE_COMMIT_ID = b"# ID: 138fd403232d2ddd5efb44317e38bf03"
"""The line by which pre-commit install tells a launcher of its own.

It writes a new launcher over such a file, and moves any other file to
<launcher>.legacy.
"""


def python_request() -> str:
    """Return the uv request for a trusted release of PYTHON, such as ~=3.14.10.

    A request of the line alone could reuse an older release that uv installed.
    """
    return "~=" + first_trusted(PYTHON)


def data_root() -> Path:
    """Return the folder that holds the pre-commit that gateseal installs."""
    data = Path(os.environ.get("XDG_DATA_HOME", ""))
    base = data if data.is_absolute() else Path.home() / ".local" / "share"
    return Path(os.path.realpath(base / "gateseal"))


@dataclass(frozen=True)
class Layout:
    """The folders under data_root()."""

    root: Path

    @property
    def tools(self) -> Path:
        return self.root / "tools"

    @property
    def python(self) -> Path:
        """The Python of the owned pre-commit, which the launcher names.

        Python's own venv layout names its folder and suffix on each system.
        """
        venv = self.tools / "pre-commit"
        scripts = sysconfig.get_path("scripts", "venv", {"base": str(venv)})
        return Path(scripts) / f"python{sysconfig.get_config_var('EXE')}"

    @property
    def template(self) -> Path:
        """The template folder that an earlier gateseal named in TEMPLATE_SETTING."""
        return self.root / "git-template"


def installed_pre_commit_python() -> str:
    """Return the Python of the owned pre-commit, installing it first when needed."""
    layout = Layout(data_root())
    _install(layout)
    return str(layout.python)


def set_up(worktree: Worktree) -> tuple[tuple[str, ...], tuple[Note, ...]]:
    """Converge a clone with a Lock, and this machine, on what its commits need.

    That is the owned pre-commit, the launchers that the clone's configuration
    asks for, and no template folder from an earlier gateseal. Return what
    changed and the notes to show. A core.hooksPath keeps the launchers as they
    are, because Git would skip them. The template goes last, so a command that
    stops before it leaves the setting for the next command to remove and name.
    """
    layout = Layout(data_root())
    changed = [str(layout.tools / "pre-commit")] if _install(layout) else []
    folder = git_setting(worktree.git, worktree.root, "core.hooksPath")
    if folder is None:
        refreshed, notes = _refresh(worktree, layout)
        changed += refreshed
    else:
        shown = os.fsencode(folder).decode(errors="replace")
        notes = (
            Note(
                "warning",
                "custom_hooks_path",
                f"Git's core.hooksPath names {shown}, so Git skips the launchers "
                f"in {worktree.hooks}, and gateseal left them as they are.",
            ),
        )
    retired, note = _retire_template(worktree.git, layout)
    return (*changed, *retired), (*notes, *note)


def pre_commit_problem() -> str | None:
    """Say why the owned pre-commit cannot serve this release, or None when it can.

    It installs nothing, so gateseal status can report it.
    """
    layout = Layout(data_root())
    found = _owned_pre_commit_version(layout)
    if found is None:
        return (
            f"The pre-commit that gateseal installs under {layout.tools} is "
            "missing or does not start."
        )
    if not _serves(found):
        return (
            f"gateseal {__version__} needs pre-commit {PRE_COMMIT} or newer, but "
            f"pre-commit {found} is installed under {layout.tools}."
        )
    return None


def require_uv(uv: str, root: Path) -> None:
    """Refuse a uv that reports a release older than MINIMUM_UV, or none."""
    reported = execute([uv, "--version"], root, tool_environment())
    try:
        found = reported.stdout.decode().split()[1]
        supported = version_key(found) >= version_key(MINIMUM_UV)
    except (IndexError, GatesealError):
        supported = False
    if not supported:
        raise GatesealError(
            "uv_version_mismatch",
            f"gateseal {__version__} requires uv {MINIMUM_UV} or later.",
            4,
        )


def _find_uv(home: Path) -> str:
    """Return the uv that installs pre-commit, or refuse a missing or old one."""
    try:
        uv = find_tool("uv")
    except GatesealError as exc:
        if exc.code != "missing_prerequisite":
            raise
        raise GatesealError(
            "missing_prerequisite",
            f"gateseal needs uv {MINIMUM_UV} or later to install pre-commit, and "
            "none is on PATH.",
            4,
            f"Install uv {MINIMUM_UV} or later, then {AGAIN}",
        ) from exc
    require_uv(uv, home)
    return uv


def _retire_template(git: str, layout: Layout) -> tuple[list[str], tuple[Note, ...]]:
    """Remove the template of an earlier gateseal that the global setting names.

    Return what changed and the note to show. The launcher and the folder go
    first, so a run that stops between the steps leaves the setting, which the
    next run finds. Files that gateseal did not write stay, and keep the
    setting too. Git unsets the setting in the file that defines it, which the
    global file may include; where Git cannot, the note says where it stays.
    """
    home = Path.home()
    found = git_setting(
        git, home, "--global", "--show-origin", "-z", "--type=path", TEMPLATE_SETTING
    )
    if found is None:
        return [], ()
    origin, folder, _ = found.split("\0")
    if (
        not Path(folder).is_absolute()
        or Path(os.path.realpath(folder)) != layout.template
    ):
        return [], ()
    hooks = layout.template / "hooks"
    with contextlib.suppress(OSError):
        if PRE_COMMIT_ID in (hooks / "pre-commit").read_bytes():
            (hooks / "pre-commit").unlink()
    for empty in (hooks, layout.template):
        with contextlib.suppress(OSError):
            empty.rmdir()
    if os.path.lexists(layout.template):
        left = (
            f"{layout.template}, the template of an earlier gateseal that the "
            f"global {TEMPLATE_SETTING} names, holds files that gateseal did not "
            "write, so the setting stays. Move or delete them, then run the "
            "command again."
        )
        return [], (Note("warning", "template_kept", left),)
    defined = origin.removeprefix("file:")
    unset = execute(
        [git, "config", "--file", defined, "--unset", TEMPLATE_SETTING],
        home,
        tool_environment(),
        allow_failure=True,
    )
    if unset.returncode != 0:
        kept = (
            f"Git could not unset {TEMPLATE_SETTING} in {defined}, which names "
            f"{layout.template}, the template of an earlier gateseal. Remove the "
            "setting from that file."
        )
        return [], (Note("warning", "template_setting_kept", kept),)
    removed = (
        f"gateseal unset the global {TEMPLATE_SETTING} and deleted "
        f"{layout.template}, so new clones no longer run pre-commit at "
        "git commit. A clone of a gateseal repository gets its launcher "
        "from its first gateseal command."
    )
    return [TEMPLATE_SETTING], (Note("info", "template_removed", removed),)


def git_setting(git: str, root: Path, *options: str) -> str | None:
    """Return a setting as Git reads it from root, or None when it is unset.

    The setting's name comes last in options. The value decodes as a file name
    does, so bytes that are not UTF-8 survive a comparison with a path. Any
    failure but Git's exit code 1 for an unset setting stops the command.
    """
    found = execute(
        [git, "config", "--includes", "--get", *options],
        root,
        tool_environment(),
        allow_failure=True,
    )
    if found.returncode == 1:
        return None
    if found.returncode != 0:
        detail = (found.stdout + found.stderr).decode("utf-8", errors="replace")
        raise GatesealError(
            "tool_failed", detail, 4, f"Fix what Git reports, then {AGAIN}"
        )
    return os.fsdecode(found.stdout).removesuffix("\n")


def _owned_pre_commit_version(layout: Layout) -> str | None:
    """Return the owned install's pre-commit version, or None when it cannot run.

    It cannot run when it does not start, or when its Python is not a trusted
    release of PYTHON.
    """
    if not layout.python.exists():
        return None
    try:
        reported = execute(
            [str(layout.python), "-I", "-c", PROBE],
            Path.home(),
            tool_environment(),
            allow_failure=True,
        )
    except GatesealError as exc:
        if exc.code != "tool_unavailable":
            raise
        return None
    python, _, version = reported.stdout.decode().strip().partition(" ")
    runs = python.startswith(PYTHON + ".") and trusted(python)
    return version if runs and STABLE.fullmatch(version) else None


def _serves(found: str | None) -> bool:
    """Tell whether the owned pre-commit at version found can run this release.

    A pre-commit runs every configuration whose minimum_pre_commit_version it
    meets, so a newer one serves too.
    """
    return found is not None and version_key(found) >= version_key(PRE_COMMIT)


def _install(layout: Layout) -> bool:
    """Install PRE_COMMIT with uv unless a pre-commit that serves starts.

    --force replaces the executables of an earlier install in the bin folder,
    which uv keeps when the tools folder is gone. Return whether it installed.
    """
    if _serves(_owned_pre_commit_version(layout)):
        return False  # pytestmut: skip[return.none] -- set_up tests only its truth
    home = Path.home()
    env = dict(
        uv_environment(),
        UV_TOOL_DIR=str(layout.tools),
        UV_TOOL_BIN_DIR=str(layout.root / "bin"),
    )
    execute(
        [_find_uv(home), "tool", "install", "--reinstall", "--force", "--python"]
        + [python_request(), f"pre-commit=={PRE_COMMIT}"],
        home,
        env,
        next_step=f"Fix what uv reports, then {AGAIN}",
    )
    return True


def commit_launcher() -> bytes:
    """Return the commit launcher that the owned pre-commit writes.

    The owned pre-commit must serve, as pre_commit_problem tells. Its cache
    goes in the scratch folder too, so gateseal status changes nothing.
    """
    python = str(Layout(data_root()).python)
    with tempfile.TemporaryDirectory() as scratch:
        execute(
            [python, "-I", *UTF_8, "-m", "pre_commit", "init-templatedir"]
            + ["--hook-type", "pre-commit", scratch],
            Path.home(),
            dict(tool_environment(), PRE_COMMIT_HOME=str(Path(scratch) / "cache")),
        )
        return (Path(scratch) / "hooks" / "pre-commit").read_bytes()


def push_launcher(commit: bytes) -> bytes:
    """Return the push launcher that pre-commit writes beside the commit launcher.

    pre-commit writes one script for each hook type, and the scripts differ
    only in the type they name.
    """
    return commit.replace(b"--hook-type=pre-commit", b"--hook-type=pre-push")


INTERPRETER = re.compile(rb"#![ \t]*(?!/usr/bin/env[ \t]|\S*[\\\"'])(/\S*/)(\S+)")
"""The first line of a hook that names its interpreter by a plain path.

A line that names it through env, or with a backslash or a quote, is none.
"""


def _name_interpreter_through_env(kept: Path) -> bool:
    """Make a kept hook one that pre-commit can start, and tell whether it changed.

    Git starts a hook in its own shell, where a path such as /bin/sh is a
    program on every system. pre-commit starts the kept hook itself and stops
    where that path is no file, as on Windows. It finds on PATH an interpreter
    that env names. A kept hook that is a link stays as it is, because its
    file belongs to someone else. The hooks folder may be a link.
    """
    kept = Path(os.path.realpath(kept.parent)) / kept.name
    content = b"" if kept.is_symlink() else read_optional(kept.parent, kept.name) or b""
    named = INTERPRETER.match(content)
    if named is None or Path(os.fsdecode(named[1] + named[2])).is_file():
        return False  # pytestmut: skip[return.none] -- refresh reads only its truth
    mode = kept.stat().st_mode & 0o777
    write_atomic(kept, b"#!/usr/bin/env " + content[named.end(1) :], mode)
    return True


def _name_kept_hooks_through_env(launchers: Iterable[Path]) -> list[str]:
    """Return the kept hook of each launcher whose first line changed."""
    kept = (path.with_name(path.name + ".legacy") for path in launchers)
    return [str(hook) for hook in kept if _name_interpreter_through_env(hook)]


def _launchers(folder: Path) -> dict[Path, tuple[bytes, bool]]:
    """Return each launcher in folder with its bytes and whether Git can start it."""
    return {
        path: (path.read_bytes(), os.access(path, os.X_OK))
        for path in (folder / name for name in LAUNCHERS)
        if path.is_file()
    }


def _config_asks_for_push_launcher(root: Path) -> bool:
    """Tell whether the generated configuration in root asks for the push launcher.

    gateseal generates the configuration as JSON. A worktree with another
    configuration, or with none, asks for no push launcher.
    """
    config: object = None
    with contextlib.suppress(OSError, ValueError):
        config = json.loads((root / CONFIG).read_bytes())
    asked = (
        cast("dict[str, object]", config).get("default_install_hook_types")
        if isinstance(config, dict)
        else None
    )
    return isinstance(asked, list) and LAUNCHERS[1] in asked


def _asks_for_push_launcher(worktree: Worktree) -> bool:
    """Tell whether a worktree of the clone asks for the push launcher.

    The worktrees of a clone share its launchers, so one that runs a hook at a
    push needs the push launcher in all of them.
    """
    listed = execute(
        [worktree.git, "worktree", "list", "--porcelain", "-z"],
        worktree.root,
        tool_environment(),
    ).stdout
    return any(
        _config_asks_for_push_launcher(
            Path(os.fsdecode(line.removeprefix(b"worktree ")))
        )
        for line in listed.split(b"\0")
        if line.startswith(b"worktree ")
    )


def _refresh(worktree: Worktree, layout: Layout) -> tuple[list[str], tuple[Note, ...]]:
    """Make the launchers of an existing clone the ones its configuration asks for.

    pre-commit install writes the commit launcher, and the push launcher when a
    selected hook runs at a push. It keeps an earlier hook as <launcher>.legacy
    and runs it first, so that hook names an interpreter pre-commit can start.
    A launcher that is current stays as it is, and so does a push launcher that
    no configuration asks for any more: it runs no check, and the branch that
    asked for it may come back. A hook that pre-commit install would lose stays
    too, and a warning says how to make room for the launcher.
    """
    pre_commit = [str(layout.python), "-I", *UTF_8, "-m", "pre_commit"]
    step = f"Fix what pre-commit reports, then {AGAIN}"
    commit, push = (worktree.hooks / name for name in LAUNCHERS)
    launcher = commit_launcher()
    current = {commit: (launcher, True), push: (push_launcher(launcher), True)}
    asked = _asks_for_push_launcher(worktree)
    before = _launchers(worktree.hooks)
    stale = [
        path
        for path in ((commit, push) if asked else (commit,))
        if before.get(path) != current[path]
    ]
    blocked = {
        path: note
        for path in stale
        if (note := _lost_hook_warning(path, before.get(path))) is not None
    }
    stale = [path for path in stale if path not in blocked]
    if stale:
        execute(
            [*pre_commit, "install", "--allow-missing-config"]
            + [option for path in stale for option in ("--hook-type", path.name)],
            worktree.root,
            tool_environment(),
            next_step=step,
        )
    after = _launchers(worktree.hooks)
    changed = [path for path in (commit, push) if before.get(path) != after.get(path)]
    kept = tuple(
        Note(
            "info",
            "legacy_hook",
            f"The launcher {path} runs the earlier hook, which pre-commit keeps "
            f"as {legacy}.",
        )
        for path in changed
        if path in after and (legacy := path.with_name(path.name + ".legacy")).exists()
    )
    names = [str(path) for path in changed]
    names += _name_kept_hooks_through_env(path for path in after if path not in blocked)
    upload = _converge_upload_hook(worktree, asked, after.get(push))
    return names + upload, (*blocked.values(), *kept)


def _lost_hook_warning(path: Path, found: tuple[bytes, bool] | None) -> Note | None:
    """Return the warning for a hook that pre-commit install would lose, or None.

    found is the hook as _launchers read it. pre-commit writes a launcher
    through a link, into the file that it links to, and moves another tool's
    hook over an earlier <launcher>.legacy.
    """
    legacy = path.with_name(path.name + ".legacy")
    if path.is_symlink():
        reason = (
            "it is a link, and pre-commit install could change the file that it "
            "links to. Replace the link with a copy of that file"
        )
    elif found and PRE_COMMIT_ID not in found[0] and os.path.lexists(legacy):
        reason = (
            f"pre-commit install would move it over {legacy}. Merge the two into "
            f"{legacy.name} and delete {path.name}"
        )
    else:
        return None
    return Note(
        "warning",
        "hook_kept",
        f"gateseal left the hook {path} as it is, because {reason}, then run "
        "gateseal fetch.",
    )


def _starts_upload(hook: tuple[bytes, bool]) -> bool:
    """Tell whether Git can start a hook that _launchers read, and it starts Git LFS."""
    return hook[1] and STARTS_UPLOAD.search(hook[0]) is not None


def _upload_hook_settings(worktree: Worktree) -> list[tuple[str, ...]]:
    """Return the clone's own settings of UPLOAD_HOOK, as key and value."""
    listed = execute(
        [worktree.git, "config", "--local", "--list", "-z"],
        worktree.root,
        tool_environment(),
        next_step=f"Fix what Git reports, then {AGAIN}",
    ).stdout
    return [
        tuple(entry.split("\n", 1))
        for entry in map(os.fsdecode, listed.split(b"\0"))
        if entry.startswith(UPLOAD_HOOK + ".")
    ]


def _converge_upload_hook(
    worktree: Worktree, asked: bool, left: tuple[bytes, bool] | None
) -> list[str]:
    """Give the clone exactly the settings of UPLOAD when asked or beside a push
    launcher, and keep them until the push hook file starts Git LFS.

    left is the push hook file as _launchers read it, or None. A push launcher,
    asked for or not, keeps Git LFS from writing its own hook. A file that Git
    cannot start, or no file at all, leaves no other upload either.
    Return UPLOAD_HOOK when the clone's Git configuration changed.
    """
    git = [worktree.git, "config", "--local"]
    step = f"Fix what Git reports, then {AGAIN}"
    found = _upload_hook_settings(worktree)
    launcher = left is not None and PRE_COMMIT_ID in left[0]
    uploads = left is not None and _starts_upload(left)
    wanted = list(UPLOAD) if asked or launcher or (found and not uploads) else []
    if found == wanted:
        return []
    if found:
        execute(
            [*git, "--remove-section", UPLOAD_HOOK],
            worktree.root,
            tool_environment(),
            next_step=step,
        )
    for key, value in wanted:
        execute([*git, key, value], worktree.root, tool_environment(), next_step=step)
    return [UPLOAD_HOOK]
