"""Each supported machine is one row of platforms.MACHINES.

A made-up row shows that a new machine needs no other change: the commit
check and gateseal fetch name it, a release-binary definition and Node record
it, and the generated CI job installs its downloads. The CI job's first step
runs in bash with a stand-in uname. test_ci_agent runs that step for the real
rows through each provider's file.
"""

import subprocess

import pytest
from conftest import LINUX_CI
from gateseal import platforms
from gateseal.ci_providers.model import pick_downloads
from gateseal.tools.node import lock_node, read_node
from gateseal.tools.release_binary import parse_source
from node_policy import VERSION, Releases, node_files, sha
from stand_ins import executable

ROW = platforms.Machine(
    "plan9-mips",
    "Plan9",
    "mips",
    ".out",
    "node-v{version}-plan9-mips.tar.gz",
    "node.out",
    platforms.GateDownloads(
        "Plan9 mips",
        False,
        "untar",
        platforms.Download("https://example.test/uv.tar.gz", "a" * 64, 1),
        platforms.Download("https://example.test/mise.zip", "b" * 64, 2),
    ),
)


@pytest.fixture
def made_up(monkeypatch):
    """Add ROW and make this machine report it."""
    monkeypatch.setattr(platforms, "MACHINES", (*platforms.MACHINES, ROW))
    monkeypatch.setattr(platforms.platform, "system", lambda: ROW.system)
    monkeypatch.setattr(platforms.platform, "machine", lambda: ROW.architecture)


def test_the_commit_check_and_fetch_name_a_new_row(made_up):
    assert platforms.machine() == "plan9-mips"


def test_an_unknown_machine_has_no_name(monkeypatch):
    monkeypatch.setattr(platforms.platform, "system", lambda: "Plan9")
    assert platforms.machine() is None


def test_a_release_binary_definition_may_map_a_new_row(made_up):
    source = {
        "repository": "https://github.com/example/tool",
        "tag": "v{version}",
        "archive": "tool_{platform}.tar.gz",
        "checksums": "checksums.txt",
        "platforms": {"plan9-mips": "plan9_mips"},
    }
    assert parse_source(source, "source").platforms == {"plan9-mips": "plan9_mips"}


def test_node_records_and_reads_a_new_row(made_up):
    base = f"https://nodejs.org/dist/v{VERSION}/"
    name = f"node-v{VERSION}-plan9-mips.tar.gz"
    files = node_files()
    files[base + "SHASUMS256.txt"] += f"{sha(b'plan9')}  {name}\n".encode()
    files[base + name] = b"plan9"
    record = lock_node(VERSION, None, Releases(files))
    assert record["platforms"]["plan9-mips"] == {
        "sha256": sha(b"plan9"),
        "url": base + name,
    }
    assert read_node(VERSION, record).platforms["plan9-mips"].url == base + name


def run_pick_downloads(tmp_path, system, architecture):
    """Run the CI job's first step on a glibc machine that uname describes."""
    bin = tmp_path / "bin"
    bin.mkdir()
    executable(bin / "uname", f"#!/bin/sh\necho {system} {architecture}\n")
    executable(bin / "getconf", "#!/bin/sh\n")
    lines = pick_downloads() + 'echo "$tar ${uv[*]} ${mise[*]}"\n'
    return subprocess.run(
        ["/bin/bash", "-c", f'PATH="{bin}:$PATH"\n{lines}'],
        capture_output=True,
        text=True,
    )


@LINUX_CI
def test_the_ci_job_installs_the_downloads_of_a_new_row(made_up, tmp_path):
    result = run_pick_downloads(tmp_path, "Plan9", "mips")
    gate = ROW.gate
    assert gate is not None
    assert result.stdout.split() == [
        "untar",
        gate.uv.url,
        gate.uv.sha256,
        "1",
        gate.mise.url,
        gate.mise.sha256,
        "2",
    ]
