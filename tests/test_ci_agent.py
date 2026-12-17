"""The preparation step on an agent: the machine it needs and the agent's Git.

The step runs here as the agent runs it. Stand-ins for uname, getconf, tar and
sha256sum describe a machine that meets the requirement, whatever runs the
tests, and a stand-in curl records what the step's Git reads, then fails the
download. So no test here downloads anything.
"""

import os
import re
import shutil

import pytest
from conftest import LINUX_CI
from gate_files import gate_file
from gateseal import platforms
from gateseal.ci_providers import PROVIDERS
from gateseal.environments import JOB_DROPPED, job_environment
from installation import process

EACH = pytest.mark.parametrize("provider", ["azure", "github"])
BASH = shutil.which("bash")
REQUIREMENT = (
    "gateseal: the gate job runs on Linux on x86_64 with glibc, "
    "Linux on aarch64 with glibc and Windows on x86_64,"
)

CURL = """#!/bin/sh
{
  echo "$HOME"
  git config --get-all gateseal.source
  git config --global gateseal.written yes
  git config --get gateseal.written
} >"$RECORD"
exit 22
"""
"""A curl that records the step's home, the gateseal.source values its Git
reads, and a global setting it writes, then fails."""

MACHINE = {
    "curl": CURL,
    "uname": '#!/bin/sh\necho "Linux x86_64"\n',
    "getconf": "#!/bin/sh\necho glibc 2.39\n",
    "tar": "#!/bin/sh\n",
    "sha256sum": "#!/bin/sh\n",
}
"""The stand-ins of a machine that meets the requirement, by name."""


def stand_ins(directory, **scripts):
    """Return directory holding MACHINE's stand-ins, each of scripts replacing one."""
    directory.mkdir(exist_ok=True)
    for name, text in (MACHINE | scripts).items():
        (directory / name).write_text(text)
        (directory / name).chmod(0o755)
    return directory


def prepare(provider, tmp_path, path=None, **agent):
    """Run provider's preparation on path, with agent's further variables.

    path defaults to MACHINE's stand-ins before the agent's own folders.
    Returns the step's exit code, its stderr, and the lines that the stand-in
    curl recorded, or None when the step started no download.
    """
    if path is None:
        path = f"{stand_ins(tmp_path / 'bin')}{os.pathsep}{os.environ['PATH']}"
    temporary = tmp_path / "agent temp"
    temporary.mkdir(exist_ok=True)
    record = tmp_path / "curl record"
    step = gate_file(provider).prepare
    environment = {
        "PATH": path,
        PROVIDERS[provider].temporary: str(temporary),
        "RECORD": str(record),
        **step.env,
        **agent,
    }
    ran = process([BASH, "-c", step.script], tmp_path, environment)
    lines = record.read_text().splitlines() if record.exists() else None
    return ran.returncode, ran.stderr, lines


def agent_home(tmp_path):
    """Return an agent home whose name Git must quote, with both global files."""
    home = tmp_path / 'agent "home" \\ ü'
    (home / ".config" / "git").mkdir(parents=True)
    (home / ".gitconfig").write_text("[gateseal]\n\tsource = home\n")
    (home / ".config" / "git" / "config").write_text("[gateseal]\n\tsource = xdg\n")
    return home


def contents(home):
    return {
        path.relative_to(home): path.read_bytes()
        for path in home.rglob("*")
        if path.is_file()
    }


@EACH
@pytest.mark.parametrize(
    "uname,machine",
    [
        ("Darwin arm64", "Darwin on arm64"),
        ("FreeBSD amd64", "FreeBSD on amd64"),
    ],
)
def test_another_system_or_architecture_stops_before_any_download(
    provider, uname, machine, tmp_path
):
    getconf = "#!/bin/sh\nexit 1\n"
    uname = f'#!/bin/sh\necho "{uname}"\n'
    bin = stand_ins(tmp_path / "bin", uname=uname, getconf=getconf)
    code, error, record = prepare(provider, tmp_path, str(bin))
    assert (code, record) == (1, None)
    assert error == f"{REQUIREMENT} and this machine is {machine}.\n"
    assert not (tmp_path / "agent temp" / "gateseal-tools").exists()


@EACH
def test_linux_without_glibc_stops_before_any_download(provider, tmp_path):
    getconf = "#!/bin/sh\necho unsupported >&2\nexit 1\n"
    bin = stand_ins(tmp_path / "bin", getconf=getconf)
    code, error, record = prepare(provider, tmp_path, str(bin))
    assert (code, record) == (1, None)
    assert error == f"{REQUIREMENT} and this machine has no glibc.\n"


LOG = '#!/bin/sh\necho "{name} $@" >>"$RECORD"\n'
"""A stand-in that records its name and its arguments."""

CHECK = '#!/bin/sh\necho "sha256sum $@ $(cat) in $PWD" >>"$RECORD"\n'
"""A sha256sum that records its arguments, its input and its folder."""


@LINUX_CI
@EACH
@pytest.mark.parametrize(
    "uname,name,tar",
    [
        ("Linux x86_64", "linux-x64", "tar"),
        ("Linux aarch64", "linux-arm64", "tar"),
        ("MINGW64_NT-10.0-26100 x86_64", "windows-x64", "System32/tar.exe"),
        ("MSYS_NT-10.0-20348 x86_64", "windows-x64", "System32/tar.exe"),
    ],
)
def test_each_machine_checks_and_unpacks_its_own_downloads(
    provider, uname, name, tar, tmp_path
):
    """Only the Windows row has no glibc and unpacks with the tar of Windows.

    The step then starts the uv of its downloads, never one of the agent."""
    gate = platforms.row(name).gate
    assert gate is not None
    bin = stand_ins(
        tmp_path / "bin",
        uname=f'#!/bin/sh\necho "{uname}"\n',
        getconf=f"#!/bin/sh\nexit {int(not gate.glibc)}\n",
        curl=LOG.format(name="curl"),
        sha256sum=CHECK,
        tar=LOG.format(name="tar"),
    )
    stand_ins(tmp_path / "System32", **{"tar.exe": LOG.format(name=tar)})
    path = f"{bin}{os.pathsep}{os.environ['PATH']}"
    agent = {"SYSTEMROOT": str(tmp_path), "GITHUB_PATH": str(tmp_path / "path")}
    code, error, record = prepare(provider, tmp_path, path, HOME=str(tmp_path), **agent)
    tools = tmp_path / "agent temp" / "gateseal-tools"
    assert code == 127, error
    assert f"{tools}/uv: No such file" in error
    fetch = "curl --fail --location --silent --show-error"
    assert record == [
        line
        for download in (gate.uv, gate.mise)
        for line in (
            f"{fetch} {download.url} --output {tools}/archive",
            f"sha256sum --check - {download.sha256}  archive in {tools}",
            f"{tar} -xf {tools}/archive -C {tools} --strip-components={download.strip}",
        )
    ]


@LINUX_CI
@EACH
def test_the_jobs_git_reads_the_agents_files_and_writes_only_its_own(
    provider, tmp_path
):
    home = agent_home(tmp_path)
    before = contents(home)
    code, error, record = prepare(provider, tmp_path, HOME=str(home))
    assert code == 22, error
    job = tmp_path / "agent temp" / "gateseal-home"
    assert record == [str(job), "xdg", "home", "yes"]
    assert contents(home) == before


@LINUX_CI
@EACH
def test_the_jobs_git_reads_the_agents_xdg_folder(provider, tmp_path):
    home = agent_home(tmp_path)
    xdg = tmp_path / "agent config"
    (xdg / "git").mkdir(parents=True)
    (xdg / "git" / "config").write_text("[gateseal]\n\tsource = elsewhere\n")
    _, error, record = prepare(
        provider, tmp_path, HOME=str(home), XDG_CONFIG_HOME=str(xdg)
    )
    assert record is not None, error
    assert record[1:] == ["elsewhere", "home", "yes"]


@LINUX_CI
@EACH
def test_the_jobs_git_reads_the_file_that_git_config_global_names(provider, tmp_path):
    home = agent_home(tmp_path)
    named = tmp_path / 'named "global" \\ config'
    named.write_text("[gateseal]\n\tsource = named\n")
    before = named.read_bytes()
    _, error, record = prepare(
        provider, tmp_path, HOME=str(home), GIT_CONFIG_GLOBAL=str(named)
    )
    assert record is not None, error
    assert record[1:] == ["named", "yes"]
    assert named.read_bytes() == before


STORAGE_CURL = """#!/bin/sh
env >"$RECORD"
exit 22
"""
"""A curl that records the whole environment of the step, then fails."""

NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")
"""The start of a line that sets a variable, and not of a value's later line."""

SHELL = {"PWD", "SHLVL", "_"}
"""The variables that bash sets itself."""


@LINUX_CI
@EACH
def test_the_preparation_applies_the_job_environment_that_gateseal_applies(
    provider, tmp_path
):
    home = agent_home(tmp_path)
    agent = {name: str(tmp_path / name) for name in JOB_DROPPED}
    agent |= {"MISE_AUTO_INSTALL": "false", "MISE_DATA_DIR": "mise", "KEPT": "yes"}
    bin = stand_ins(tmp_path / "bin", curl=STORAGE_CURL)
    path = f"{bin}{os.pathsep}{os.environ['PATH']}"
    code, error, record = prepare(provider, tmp_path, path, HOME=str(home), **agent)
    assert code == 22, error
    assert record is not None
    seen = dict(line.split("=", 1) for line in record if NAME.match(line))
    temporary = tmp_path / "agent temp"
    given = {
        "PATH": path,
        PROVIDERS[provider].temporary: str(temporary),
        "RECORD": str(tmp_path / "curl record"),
        **gate_file(provider).prepare.env,
        "HOME": str(home),
        **agent,
    }
    expected = job_environment(given, str(temporary))
    assert {k: v for k, v in seen.items() if k not in SHELL} == expected
    assert expected["KEPT"] == "yes"
    assert expected["HOME"] == f"{temporary}/gateseal-home"
