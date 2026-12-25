"""What an in-process test needs in place of downloads and installed tools.

configure writes a clone's tracked policy with conftest's PIN for gateseal,
program writes the Python program that stands in for a program, and
executable writes a shell script, such as a Git hook.
"""

import os
import sys
from pathlib import Path

from gateseal import lock


def configure(worktree, capabilities):
    """Write the tracked policy for capabilities with the bundled policy."""
    lock.configure(
        worktree.root,
        worktree.git,
        worktree.preparation,
        list(capabilities),
        lock.PolicyRequest(),
        None,
    )


INSTALLED = (
    'if "version" in args:\n'
    '    say("2026.10.19 linux-x64")\n'
    "    sys.exit(0)\n"
    'if "install" in args or "install-hooks" in args:\n'
    "    sys.exit(0)\n"
)
"""The start of a stand-in for an installed mise or pre-commit."""

HEADER = (
    "import sys\n"
    f"sys.path.insert(0, {str(Path(__file__).parent)!r})\n"
    "from stand_in_prelude import *  # noqa: F403\n"
)


def executable(path, text="#!/bin/sh\n"):
    """Write a shell script, such as a Git hook, which Git starts with its sh."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    path.chmod(0o755)
    return path


def program(path, source=""):
    """Write a Python program that stands in for the program path names.

    source runs after stand_in_prelude's names are imported. Linux and macOS
    start path by its #! line. Windows starts no #! file, so there path.py
    holds the program and path.cmd starts it, and program returns
    path.cmd, which Windows finds for the name path.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    program = HEADER + source
    if os.name == "nt":
        path.with_name(f"{path.name}.py").write_text(program)
        path = path.with_name(f"{path.name}.cmd")
        path.write_text(f'@"{sys.executable}" "%~dp0%~n0.py" %*\n')
        return path
    path.write_text(f"#!{sys.executable}\n{program}")
    path.chmod(0o755)
    return path


class Installer:
    def __init__(self, path):
        self.path = path
        state = path.parent
        state.mkdir(parents=True)
        self._calls = state / "calls"
        self._saw = state / "saw"
        self._failures = state / "failures"
        self._output = state / "output"
        self._errors = state / "errors"
        self._status = state / "status"
        self.fail(0)
        self.path = program(
            path,
            'if args[1:2] == ["version"]:\n'
            '    say("2026.10.19 linux-x64")\n'
            "    sys.exit(0)\n"
            f"state = Path({str(state)!r})\n"
            'append(state / "calls", " ".join(args))\n'
            'saw = [os.getcwd(), os.environ.get("MISE_DATA_DIR", "")]\n'
            '(state / "saw").write_text("\\n".join(saw), newline="\\n")\n'
            'left = int((state / "failures").read_text())\n'
            "if left <= 0:\n"
            "    sys.exit(0)\n"
            '(state / "failures").write_text(str(left - 1))\n'
            'sys.stdout.buffer.write((state / "output").read_bytes())\n'
            'sys.stderr.buffer.write((state / "errors").read_bytes())\n'
            'sys.exit(int((state / "status").read_text()))\n',
        )

    def fail(self, times, output="", status=1, errors=""):
        self._failures.write_text(str(times))
        self._output.write_text(output)
        self._errors.write_text(errors)
        self._status.write_text(str(status))

    def calls(self):
        return self._calls.read_text().splitlines() if self._calls.exists() else []

    def saw(self):
        return tuple(self._saw.read_text().split("\n"))
