"""An in-process gate whose pre-commit is a stand-in, for tests of its CI output.

The real pre-commit needs an install, so a shell script takes the place of its
Python. It records its arguments, which names of RECORDED are set, and the
values of SHOWN, so no inherited credential lands on disk. It prints the
output a test gives it, runs the test's edit of the worktree as a hook would,
and exits with the test's status.
The command line, the policy, the worktree and its Git are real.
"""

import contextlib
import io
import os
from dataclasses import dataclass
from pathlib import Path

from conftest import TRACKED
from gateseal import setup
from gateseal.cli import main
from gateseal.environments import JOB_DROPPED
from gateseal.worktree import locate_worktree
from installation import success
from stand_ins import INSTALLED, configure, program

EOF_FAILED = (
    "fix end of files.........................................Failed\n"
    "- hook id: end-of-file-fixer\n"
    "- exit code: 1\n"
)
YAML_PASSED = "check yaml...............................................Passed\n"
WHITESPACE_FIXED = (
    "trim trailing whitespace.................................Failed\n"
    "- hook id: trailing-whitespace\n"
    "- exit code: 1\n"
    "- files were modified by this hook\n"
    "\n"
    "Fixing notes.txt\n"
)
SHOWN = ("HOME", "MISE_SYSTEM_DATA_DIR", "KEPT", "SKIP")
RECORDED = (*SHOWN, *JOB_DROPPED, "MISE_DATA_DIR")
GITHUB = {"GITHUB_ACTIONS": "true", "GITHUB_EVENT_NAME": "workflow_dispatch"}
AZURE = {"TF_BUILD": "True", "BUILD_REASON": "Manual"}
"""A manual run of each provider, which checks every file."""


@dataclass
class StandIn:
    """A configured clone and the stand-in for its pre-commit's Python."""

    root: Path
    python: str
    state: Path

    def answer(self, output, status=0, edit=None):
        """Print output and exit with status; edit is notes.txt's new text."""
        (self.state / "output").write_text(output)
        (self.state / "status").write_text(str(status))
        edited = self.state / "edit"
        edited.unlink(missing_ok=True)
        if edit is not None:
            edited.write_text(edit)

    def use(self, monkeypatch):
        monkeypatch.setattr(setup, "installed_pre_commit_python", lambda: self.python)
        mise = self.state / "mise bin"
        monkeypatch.setenv("PATH", os.pathsep.join([str(mise), os.environ["PATH"]]))

    def arguments(self):
        return (self.state / "arguments").read_text().splitlines()

    def environment(self):
        """Return the names of RECORDED set at the last start, with SHOWN's values."""
        names = (self.state / "names").read_text().splitlines()
        lines = (self.state / "values").read_text().splitlines()
        values = dict(line.split("=", 1) for line in lines)
        return {name: values.get(name) for name in names}

    def reset(self):
        success(["git", "checkout", "--", "."], self.root)
        self.answer("")


def stand_in(directory):
    """Return a StandIn for a clone with hygiene, secrets and a tracked notes.txt."""
    root = directory / "clone"
    success(["git", "init", "--quiet", "--initial-branch=main", root], directory)
    configure(locate_worktree(root), ("hygiene", "secrets"))
    (root / "notes.txt").write_text("original\n")
    success(["git", "add", *TRACKED, "notes.txt"], root)
    state = directory / "state"
    python = program(
        state / "python",
        INSTALLED + f"state = Path({str(state)!r})\n"
        '(state / "arguments").write_text("".join(f"{a}\\n" for a in args))\n'
        f"recorded = [n for n in {RECORDED!r} if n in os.environ]\n"
        '(state / "names").write_text("".join(f"{n}\\n" for n in recorded))\n'
        f"shown = [f\"{{n}}={{os.environ.get(n, '')}}\" for n in {SHOWN!r}]\n"
        '(state / "values").write_text("".join(f"{v}\\n" for v in shown))\n'
        'sys.stdout.buffer.write((state / "output").read_bytes())\n'
        'if (state / "edit").exists():\n'
        '    Path("notes.txt").write_bytes((state / "edit").read_bytes())\n'
        'sys.exit(int((state / "status").read_text()))\n',
    )
    program(state / "mise bin" / "mise", INSTALLED)
    found = StandIn(root, str(python), state)
    found.answer("")
    return found


def gateseal(root, *arguments):
    """Return main's exit code and output for arguments in root."""
    output = io.StringIO()
    with contextlib.redirect_stdout(output):
        code = main(["--repo", str(root), *arguments])
    return code, output.getvalue()
