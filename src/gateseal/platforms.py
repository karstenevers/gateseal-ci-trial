"""The machines gateseal supports, one row each, named as mise names them.

A row holds every fact that differs between machines. Code reads the rows and
names no system and no architecture, so a new machine is one new row.
"""

import platform
from dataclasses import dataclass


@dataclass(frozen=True)
class Download:
    """A file that the generated CI job downloads, and its SHA-256."""

    url: str
    sha256: str


@dataclass(frozen=True)
class GateDownloads:
    """The uv and mise builds that the generated CI job installs on a machine."""

    uv: Download
    mise: Download


@dataclass(frozen=True)
class Machine:
    """One supported machine.

    name is mise's name for it, which a release-binary definition maps.
    system and architecture are what Python's platform module and uname -s -m
    report. program is the ending of a program's file name. node is the name
    of the Node archive, with {version} in it, and node_program the node
    program in it. gate is None on a machine that the generated CI job does
    not run on.
    """

    name: str
    system: str
    architecture: str
    program: str
    node: str
    node_program: str
    gate: GateDownloads | None


UV = "https://github.com/astral-sh/uv/releases/download/0.13.6"
MISE = "https://github.com/jdx/mise/releases/download/v2026.10.19"

MACHINES: tuple[Machine, ...] = (
    Machine(
        "linux-x64",
        "Linux",
        "x86_64",
        "",
        "node-v{version}-linux-x64.tar.gz",
        "bin/node",
        GateDownloads(
            Download(
                f"{UV}/uv-x86_64-unknown-linux-gnu.tar.gz",
                "f29c3e94ffabd7e6f3ba521dba169a9b7ec12100bf3257087f0f24f6123f3645",
            ),
            Download(
                f"{MISE}/mise-v2026.10.19-linux-x64",
                "3162760f40b6b5f706c60641e4ef5ee7322bc6c54f72fc26a7111b337aa18d9d",
            ),
        ),
    ),
    Machine(
        "linux-arm64",
        "Linux",
        "aarch64",
        "",
        "node-v{version}-linux-arm64.tar.gz",
        "bin/node",
        GateDownloads(
            Download(
                f"{UV}/uv-aarch64-unknown-linux-gnu.tar.gz",
                "229e194255c7958d86d56e8790d969a6f74736592133f0dfd0076f754c642c1d",
            ),
            Download(
                f"{MISE}/mise-v2026.10.19-linux-arm64",
                "4a4ca53b28e5433c527f4f73fac1f98f992a17cf32ca136a58e2e375f790f627",
            ),
        ),
    ),
    Machine(
        "macos-arm64",
        "Darwin",
        "arm64",
        "",
        "node-v{version}-darwin-arm64.tar.gz",
        "bin/node",
        None,
    ),
    Machine(
        "windows-x64",
        "Windows",
        "AMD64",
        ".exe",
        "node-v{version}-win-x64.zip",
        "node.exe",
        None,
    ),
)


def names() -> list[str]:
    """Return mise's name of each supported machine, in the rows' order."""
    return [row.name for row in MACHINES]


def row(name: str) -> Machine:
    """Return the row that mise's name names."""
    return next(found for found in MACHINES if found.name == name)


def machine() -> str | None:
    """Return mise's name for this machine, or None if gateseal does not support it."""
    here = (platform.system(), platform.machine())
    return next(
        (
            found.name
            for found in MACHINES
            if (found.system, found.architecture) == here
        ),
        None,
    )
