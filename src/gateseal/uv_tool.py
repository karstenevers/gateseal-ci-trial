"""The gateseal-uv-tool hook: start a tool in its own environment of the uv project.

A hook of a tool that runs in the repository's uv project is gateseal-uv-tool
TOOL ARGS. It starts uv run with ARGS and sets UV_PROJECT_ENVIRONMENT over the
caller's to the tool's folder under ENVIRONMENTS, so the tool never reads or
changes the developer's .venv. Every other variable of the caller passes on.

The hook stops with status 127 when uv cannot start, so the tool's own exit
codes keep their meaning.

Each start of a hook loads this module, so it imports only the standard
library.
"""

import os
import shutil
import subprocess
import sys

ENVIRONMENTS = ".gateseal/environments"
"""The folder of each tool's environment, relative to the project root."""

UV_RUN = ("run", "--locked", "--exact", "--all-packages", "--no-active")
"""uv's arguments that start a program in the project, with exactly what
uv.lock pins.

--exact removes every package that uv.lock does not pin from the environment.
--all-packages installs every member of a uv workspace with its dependencies.
Without it, uv installs only the root project's, and a tool that reads the
whole repository misses what a member alone depends on. --no-active keeps uv
quiet about the VIRTUAL_ENV of pre-commit's own environment.
"""

STOPPED = 127
"""The status of a hook that could not start its tool."""


def run(arguments: list[str]) -> int:
    """Start uv run for the tool that arguments name, and return its status."""
    if not arguments:
        print(
            "gateseal-uv-tool needs a tool's name. Run gateseal configure.",
            file=sys.stderr,
        )
        return STOPPED
    name, *args = arguments
    env = os.environ | {"UV_PROJECT_ENVIRONMENT": f"{ENVIRONMENTS}/{name}"}
    # Windows starts a bare name only if it ends in .exe; which finds any.
    uv = shutil.which("uv") or "uv"  # pytestmut: skip -- only Windows tells
    try:
        return subprocess.run([uv, *UV_RUN, *args], env=env).returncode
    except OSError as error:
        print(
            f"The tool {name} runs with uv, and uv cannot start: {error.strerror}. "
            "Install uv, or put it on PATH.",
            file=sys.stderr,
        )
        return STOPPED


if __name__ == "__main__":
    sys.exit(run(sys.argv[1:]))
