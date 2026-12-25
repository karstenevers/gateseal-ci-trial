import contextlib
import dataclasses
import json
import os
import re
import shutil
import stat
import sys
import tempfile
from pathlib import Path

import mise_cache
import pytest
from gateseal import __version__, lock, platforms, setup
from gateseal.compiler_release import REPOSITORY, GatesealPin
from gateseal.policy import load_bundled_policy
from gateseal.tools.npm_package import NpmTool
from gateseal.tools.release_binary import BinaryTool
from gateseal.worktree import Worktree
from installation import (
    clone,
    home_environment,
    install,
    next_release,
    package_version,
    process,
    share_uv_pythons,
    success,
    tag_release,
    versioned_package,
)

TRACKED = ("gateseal.toml", "gateseal.lock", ".pre-commit-config.yaml")
COMMANDS = (
    "configure",
    "check",
    "upgrade",
    "run",
    "fetch",
    "gate",
    "status",
)
"""Every command but policy, which works on a policy directory, not a worktree."""

PIN = GatesealPin(REPOSITORY, __version__, "5ea1" + "0" * 36)
"""The gateseal release that the tests run in this process pin."""
BUNDLED_MINIMUM = f'minimum_compiler = "{load_bundled_policy().minimum_compiler}"'
"""The bundled policy's minimum_compiler line, which tests edit into variants."""
BUNDLED_TOOLS = load_bundled_policy().tools
"""The bundled policy's tools by name, each with its pin and reviewed versions."""


def reviewed_line(name):
    """Return the bundled policy.toml's reviewed line of tool name."""
    return f"reviewed = {json.dumps(list(BUNDLED_TOOLS[name].versions))}"


def newer_release(name):
    """Return a release of tool name above every version the bundled policy reviews."""
    newest = max(
        BUNDLED_TOOLS[name].versions, key=lambda v: tuple(map(int, v.split(".")))
    )
    major, minor, _ = newest.split(".")
    return f"{major}.{int(minor) + 1}.0"


def overwrite(path, data, info=None):
    """Write data to path, even a read-only one, with info's mode and mtime.

    info defaults to path's own status, so only the bytes change.
    """
    info = info or path.stat()
    path.chmod(stat.S_IMODE(info.st_mode) | stat.S_IWUSR)
    path.write_bytes(data)
    path.chmod(stat.S_IMODE(info.st_mode))
    os.utime(path, ns=(info.st_atime_ns, info.st_mtime_ns))


@contextlib.contextmanager
def preserved(path):
    data, info = path.read_bytes(), path.stat()
    try:
        yield data
    finally:
        overwrite(path, data, info)


def stderr_refusal(err):
    """Return the message and next step of a commit-time refusal's two lines."""
    shown = re.fullmatch(r"gateseal: (.+)\nNext: (.+)\n", err)
    assert shown, "a refusal prints one gateseal: line and one Next: line"
    return shown.groups()


def named_flags(text):
    """Return the command-line flags that text names."""
    return {word.strip(",.;") for word in text.split() if word.startswith("--")}


def native(name):
    """Return the path name as a tool prints it, with the system's separator."""
    return os.path.normpath(name)


def without_gateseal(path):
    """Return the folders of path that hold no gateseal command."""
    return os.pathsep.join(
        entry
        for entry in path.split(os.pathsep)
        if shutil.which("gateseal", path=entry) is None
    )


def remove_tree(path):
    """Delete the tree at path, whose Git packs Windows keeps while read-only."""
    for folder, _, names in os.walk(path):
        for name in names:
            os.chmod(os.path.join(folder, name), stat.S_IREAD | stat.S_IWRITE)
    shutil.rmtree(path)


def git_path(root, name):
    """Return the path Git gives name in root's own Git directory."""
    arguments = ["git", "rev-parse", "--path-format=absolute", "--git-path", name]
    return Path(success(arguments, root).stdout.removesuffix("\n"))


def commit_hygiene(root, env=None):
    """Commit a file with trailing whitespace: the hook fixes it, the fix commits."""
    bad = root / "hygiene.txt"
    bad.write_bytes(b"trailing space  \n")
    success(["git", "add", bad.name], root)
    failed = process([SYSTEM_GIT, "commit", "-m", "Bad hygiene"], root, env)
    assert failed.returncode != 0, failed.stdout + failed.stderr
    assert bad.read_bytes() == b"trailing space\n"
    success(["git", "add", bad.name], root)
    success([SYSTEM_GIT, "commit", "-m", "Fixed hygiene"], root, env)


if os.name == "nt":
    # An install of Git for Windows puts its cmd folder on PATH. That git finds
    # the sh that starts hooks; the git of a Git Bash PATH does not.
    EXEC_PATH = success(["git", "--exec-path"], "/").stdout.strip()
    SYSTEM_PATH = [
        str(Path(EXEC_PATH).parents[2] / "cmd"),
        os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32"),
    ]
else:
    SYSTEM_PATH = ["/usr/bin", "/bin"]
"""The folders of a PATH that holds the system's programs and Git but no mise."""

SYSTEM_GIT = shutil.which("git", path=os.pathsep.join(SYSTEM_PATH))
"""The system's Git, which no test's PATH replaces."""

ON_WINDOWS = os.name == "nt"

LINUX_CI = pytest.mark.skipif(ON_WINDOWS, reason="The CI job runs bash on Linux.")
"""Skip a test that runs the generated CI job, which runs on Linux only."""

MODE_BITS = pytest.mark.skipif(ON_WINDOWS, reason="Windows keeps no Unix mode bits.")
"""Skip a test of a file mode, a guarantee that only Unix gives."""

SH_HOOK = pytest.mark.skipif(
    ON_WINDOWS,
    reason="pre-commit on Windows starts no hook that begins with #!/bin/sh.",
)
"""Skip a test in which pre-commit alone keeps the push hook of Git LFS."""

UNIX_NAMES = pytest.mark.skipif(
    ON_WINDOWS, reason='Windows takes no file name with *, " or a backslash.'
)
"""Skip a test of a file name that only Unix takes."""

MYPY_EXAMPLE = pytest.mark.skipif(
    ON_WINDOWS,
    reason="The how-to's mypy names its environment's Python by the Unix path.",
)
"""Skip a test that runs the mypy example of docs/add-a-tool.md."""

NODE_ON_WINDOWS = pytest.mark.skipif(
    ON_WINDOWS,
    reason="The stand-ins of Node, npm and mise are shell scripts, which Windows "
    "starts as no program.",
)
"""Skip a test of starting Node, whose stand-ins start JavaScript as shell."""

SCRIPTS = "Scripts" if ON_WINDOWS else "bin"
"""The folder of a Python environment that holds its programs."""

CONSUMER = "consumer space ü" + ("" if os.name == "nt" else " ")
"""A clone's folder name with a space, a non-ASCII letter and, where the system
allows one, a trailing space."""

WRITE_TEXT = Path.write_text
READ_TEXT = Path.read_text


def write_lf(path, data, encoding="utf-8", errors=None, newline="\n"):
    """Write text as Path.write_text does, in UTF-8 with LF on every system.

    On Windows Path.write_text writes CRLF in the locale's encoding, and every
    file a test writes stands for a file that Git checks out in UTF-8 with LF.
    """
    return WRITE_TEXT(path, data, encoding, errors, newline)


def read_utf_8(path, encoding="utf-8", errors=None, newline=None):
    """Read text as Path.read_text does, in UTF-8 on every system."""
    if sys.version_info >= (3, 13):
        return READ_TEXT(path, encoding, errors, newline)
    return READ_TEXT(path, encoding, errors)


Path.write_text = write_lf
Path.read_text = read_utf_8


MACHINE = tuple(home_environment(Path()))
"""The variables that name a home, its global Git configuration and its hooks."""


def pytest_configure(config):
    """Set up the environment that every test inherits.

    Every test process gets an empty home under pytest's temporary root, which
    --basetemp or PYTEST_DEBUG_TEMPROOT chooses, so no test reads or writes
    the developer's Git configuration, pre-commit or mise. gateseal installs no
    pre-commit in this home. The installed fixture makes a second home for it. uv
    keeps the developer's cache and Pythons. UV_PROJECT_ENVIRONMENT is unset,
    so uv installs each test project in its own .venv. GITHUB_ACTIONS and
    TF_BUILD are unset, so text output prints a warning as Warning: even when a
    CI provider runs the tests. GITHUB_STEP_SUMMARY and the job's folders are
    unset too, so a test never writes the summary of the job that runs it, and
    so is the job's event, which a test names itself.
    """
    root = config.option.basetemp or os.environ.get(
        "PYTEST_DEBUG_TEMPROOT", tempfile.gettempdir()
    )
    worker = os.environ.get("PYTEST_XDIST_WORKER", "main")
    home = Path(root).resolve() / f"gateseal home {worker}"
    kept = {"UV_CACHE_DIR": "cache", "UV_PYTHON_INSTALL_DIR": "python"}
    for name, command in kept.items():
        if not os.environ.get(name):
            os.environ[name] = success(
                ["uv", command, "dir"], Path.cwd()
            ).stdout.strip()
    for name in (
        "XDG_DATA_HOME",
        "XDG_CONFIG_HOME",
        "XDG_CACHE_HOME",
        "UV_PROJECT_ENVIRONMENT",
        "GITHUB_ACTIONS",
        "TF_BUILD",
        "GITHUB_STEP_SUMMARY",
        "AGENT_TEMPDIRECTORY",
        "RUNNER_TEMP",
        "GITHUB_EVENT_NAME",
        "GITHUB_EVENT_PATH",
        "BUILD_REASON",
    ):
        os.environ.pop(name, None)
    os.environ.update(home_environment(home))
    # A stand-in and the installed gateseal read and write UTF-8, as on Linux.
    os.environ["PYTHONUTF8"] = "1"


def make_home(home):
    """Make home, where Git runs no background maintenance.

    A fixture that copies a repository right after a commit then sees only
    files that stay.
    """
    home.mkdir(parents=True, exist_ok=True)
    success(["git", "config", "--global", "maintenance.auto", "false"], home)


@pytest.fixture(autouse=True)
def supported_machine(monkeypatch):
    """Report Linux on x86-64 on a machine that has no row.

    A test that commits or fetches with stand-ins then runs there as on
    Linux. A test of an unsupported machine sets its own platform.
    """
    if platforms.machine() is None:
        monkeypatch.setattr(platforms.platform, "system", lambda: "Linux")
        monkeypatch.setattr(platforms.platform, "machine", lambda: "x86_64")


@pytest.fixture(scope="session", autouse=True)
def home(tmp_path_factory, pytestconfig):
    """Make the home that pytest_configure names, once pytest emptied its root."""
    tmp_path_factory.getbasetemp()
    make_home(Path.home())
    folder = tmp_path_factory.mktemp("mise cache").resolve()
    os.environ.update(mise_cache.link(pytestconfig, folder))


@contextlib.contextmanager
def on_machine(installation):
    """Run the block in installation's home, where gateseal installed pre-commit."""
    with pytest.MonkeyPatch.context() as patch:
        for name in MACHINE:
            patch.setenv(name, installation.environment[name])
        yield


@pytest.fixture(scope="session", autouse=True)
def release_tag():
    """Let configure and upgrade in this process pin PIN without reading a tag.

    Session scope covers the fixtures of every scope that configure. The
    installed command reads its tag from gateseal_origin instead.
    """
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(lock, "release_pin", lambda git, preparation: PIN)
        yield


SET_UP = (setup.set_up, setup.installed_pre_commit_python)
"""setup's functions that install pre-commit and launchers."""


def unexpected_pre_commit():
    pytest.fail("A test in this process started setup.installed_pre_commit_python.")


@pytest.fixture(scope="session", autouse=True)
def no_setup():
    """Keep commands in this process from installing pre-commit or launchers.

    Outside CI, setup.set_up would install pre-commit with uv and the launchers
    in each clone that a test configures, also in a fixture of a wider scope.
    A test that needs pre-commit stands in for setup.installed_pre_commit_python.
    """
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(setup, "set_up", lambda worktree: ((), ()))
        patch.setattr(setup, "installed_pre_commit_python", unexpected_pre_commit)
        yield


@pytest.fixture
def own_setup(monkeypatch):
    """Give setup's own functions back, for a fixture that makes its own home.

    They install pre-commit with uv into the home that they find.
    """
    monkeypatch.setattr(setup, "set_up", SET_UP[0])
    monkeypatch.setattr(setup, "installed_pre_commit_python", SET_UP[1])


@pytest.fixture(autouse=True)
def machine_home(request):
    """Give a test of the installed command the home where gateseal installed
    pre-commit, which a commit in a clone that gateseal set up runs.
    """
    if "installed" not in request.fixturenames:
        yield
        return
    with on_machine(request.getfixturevalue("installed")):
        yield


def pytest_collection_modifyitems(items):
    for item in items:
        if "installed" in item.fixturenames:
            item.add_marker(pytest.mark.integration)


def with_git_config(environment, settings):
    """Return environment with settings after its own GIT_CONFIG_* entries."""
    count = int(environment.get("GIT_CONFIG_COUNT", "0"))
    result = dict(environment, GIT_CONFIG_COUNT=str(count + len(settings)))
    for index, (key, value) in enumerate(settings.items(), count):
        result[f"GIT_CONFIG_KEY_{index}"] = key
        result[f"GIT_CONFIG_VALUE_{index}"] = value
    return result


@pytest.fixture(scope="session")
def gateseal_origin(tmp_path_factory):
    """Return the stand-in for gateseal's repository, with this release's tag."""
    origin = tmp_path_factory.mktemp("gateseal origin").resolve() / "gateseal"
    tag_release(origin, package_version())
    return origin


@pytest.fixture(scope="session")
def release_archives(tmp_path_factory):
    reviewed = [
        tool.select(version)
        for tool in BUNDLED_TOOLS.values()
        if isinstance(tool, BinaryTool | NpmTool)
        for version in tool.versions
    ]
    mise_cache.fill(reviewed, tmp_path_factory.mktemp("mise fill"))


@pytest.fixture(scope="session")
def installed(gateseal_origin, release_archives, tmp_path_factory):
    """Install the wheel, with a home of its own that holds the owned pre-commit.

    The home's Git reaches gateseal's repository at gateseal_origin. Git
    rewrites every URL that starts with REPOSITORY, and the longest match
    wins. So every URL that starts with REPOSITORY- maps to itself, and the
    CRAP hook's repository stays on GitHub. A test's own rewrite of that
    full URL is longer, so it still wins.
    """
    base = tmp_path_factory.mktemp("installed wheel ü").resolve()
    hooks = f"{REPOSITORY}-"
    with pytest.MonkeyPatch.context() as patch:
        for name, value in home_environment(base / "home ü").items():
            patch.setenv(name, value)
        make_home(Path.home())
        share_uv_pythons(Path.home())
        for url, insteadof in ((gateseal_origin.as_uri(), REPOSITORY), (hooks, hooks)):
            success(
                ["git", "config", "--global", f"url.{url}.insteadOf", insteadof],
                Path.home(),
            )
        installation = install(base)
        installation.environment["MISE_CACHE_DIR"] = os.environ["MISE_CACHE_DIR"]
        warm = clone(base / "warm origin", base / "warm clone")
        installation.cli(warm, "configure", "--capability", "hygiene")
    return installation


@pytest.fixture(scope="session")
def next_installed(installed, gateseal_origin, tmp_path_factory):
    """Install the next release, a second gateseal sharing installed's uv cache.

    gateseal_origin gets its release tag too.
    """
    directory = tmp_path_factory.mktemp("next wheel ü").resolve()
    version = next_release(package_version())
    package = versioned_package(directory / "package", version)
    tag_release(gateseal_origin, version, package)
    return dataclasses.replace(
        install(directory, package), environment=installed.environment
    )


def adopt(installation, root):
    """Configure root with installation's gateseal and commit its files."""
    installation.cli(root, "configure", "--capability", "hygiene")
    success(["git", "add", *TRACKED], root)
    success(["git", "commit", "-m", "Adopt hygiene"], root)
    return root


@pytest.fixture
def consumer(tmp_path):
    return clone(tmp_path / "origin", tmp_path / CONSUMER)


@pytest.fixture
def configured(installed, consumer):
    installed.cli(consumer, "configure", "--capability", "hygiene")
    return consumer


@pytest.fixture(scope="module")
def prepared(installed, tmp_path_factory):
    root = tmp_path_factory.mktemp("prepared consumer ü").resolve()
    with on_machine(installed):
        return adopt(installed, clone(root / "origin", root / CONSUMER))


@pytest.fixture
def adopted(installed, configured):
    (configured / "notes.txt").write_bytes(b"original\n")
    success(["git", "add", *TRACKED, "notes.txt"], configured)
    success(["git", "commit", "-m", "Adopt hygiene"], configured)
    return configured


def published_origin(installed, tmp_path):
    origin = tmp_path / "origin.git"
    success(["git", "init", "--bare", "--initial-branch=main", origin], tmp_path)
    first = tmp_path / "first"
    success(["git", "clone", origin, first], tmp_path)
    installed.cli(first, "configure", "--capability", "hygiene")
    success(["git", "add", *TRACKED], first)
    success(
        ["git", "-c", "user.name=First", "-c", "user.email=first@example.invalid"]
        + ["commit", "-m", "Adopt hygiene"],
        first,
    )
    success(["git", "push", "origin", "main"], first)
    return origin


def stand_in_worktree(root):
    """Return a Worktree of root for a gate whose commands a test replaces."""
    return Worktree(root, root / ".git", root / ".git", "git")
