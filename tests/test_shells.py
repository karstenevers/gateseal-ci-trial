"""Git starts the hooks, so a commit runs them from each shell that starts Git."""

from pathlib import Path

import pytest
from conftest import ON_WINDOWS
from installation import process, success

pytestmark = pytest.mark.integration

if ON_WINDOWS:
    from conftest import EXEC_PATH

    SHELLS = {
        "Git Bash": [Path(EXEC_PATH).parents[2] / "bin" / "bash.exe", "-c"],
        "PowerShell": ["powershell", "-NoProfile", "-Command"],
        "cmd": ["cmd", "/d", "/c"],
    }
else:
    SHELLS = {"sh": ["sh", "-c"]}
"""The words that start a command line in each shell of this system."""


@pytest.mark.parametrize("shell", SHELLS)
def test_a_commit_from_the_shell_runs_the_hooks(installed, adopted, shell):
    """The hygiene hook stops a commit of trailing whitespace and removes it."""
    bad = adopted / "hygiene.txt"
    bad.write_bytes(b"trailing space  \n")
    success(["git", "add", bad.name], adopted)
    refused = process([*SHELLS[shell], "git commit -m Bad"], adopted)
    assert refused.returncode != 0
    assert bad.read_bytes() == b"trailing space\n"
    success(["git", "add", bad.name], adopted)
    success([*SHELLS[shell], "git commit -m Fixed"], adopted)
    assert success(["git", "log", "-1", "--format=%s"], adopted).stdout == "Fixed\n"
