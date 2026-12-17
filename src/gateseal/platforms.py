"""The machines gateseal supports, one row each, named as mise names them.

A row holds every fact that differs between machines. Code reads the rows and
names no system and no architecture, so a new machine is one new row.
"""

import platform
from dataclasses import dataclass


@dataclass(frozen=True)
class Download:
    """An archive that the generated CI job downloads, and its SHA-256.

    strip is the number of folders above the program in the archive.
    """

    url: str
    sha256: str
    strip: int


@dataclass(frozen=True)
class GateDownloads:
    """How the generated CI job starts on a machine.

    uname is the bash pattern for what uname -s -m prints there. glibc is true
    when the downloads need glibc. tar is the program that unpacks both
    archives, as bash names it. uv and mise are the builds that the job
    installs.
    """

    uname: str
    glibc: bool
    tar: str
    uv: Download
    mise: Download


@dataclass(frozen=True)
class Machine:
    """One supported machine.

    name is mise's name for it, which a release-binary definition maps.
    system and architecture are what Python's platform module reports. program
    is the ending of a program's file name. node is the name of the Node
    archive, with {version} in it, and node_program the node program in it.
    gate is None on a machine that the generated CI job does not run on.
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
            "Linux x86_64",
            True,
            "tar",
            Download(
                f"{UV}/uv-x86_64-unknown-linux-gnu.tar.gz",
                "f29c3e94ffabd7e6f3ba521dba169a9b7ec12100bf3257087f0f24f6123f3645",
                1,
            ),
            Download(
                f"{MISE}/mise-v2026.10.19-linux-x64.tar.gz",
                "b7ad610a39474b36663a6b1134c17086fa77e0f39b7ecce85c684165eed5f086",
                2,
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
            "Linux aarch64",
            True,
            "tar",
            Download(
                f"{UV}/uv-aarch64-unknown-linux-gnu.tar.gz",
                "229e194255c7958d86d56e8790d969a6f74736592133f0dfd0076f754c642c1d",
                1,
            ),
            Download(
                f"{MISE}/mise-v2026.10.19-linux-arm64.tar.gz",
                "f6dbd376928095d3bc8fde72eb1b27a8450d35c1795aa80c05aacf1ce42584aa",
                2,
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
        GateDownloads(
            "*_NT-* x86_64",
            False,
            "$SYSTEMROOT/System32/tar.exe",
            Download(
                f"{UV}/uv-x86_64-pc-windows-msvc.zip",
                "a2a8820d5eea32f08ef467ef3b7f66883a9b076d5737a2fc2fbb5f458d1bb50f",
                0,
            ),
            Download(
                f"{MISE}/mise-v2026.10.19-windows-x64.zip",
                "a8c7423f9a6ec4dbda2c2b9dd534827846322930e28bbfe5139f71576d470743",
                2,
            ),
        ),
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
