"""Run one test with gateseal in this process and with the installed command."""

import contextlib
import io
import json
import os

import pytest
from conftest import on_machine, with_git_config
from gateseal.cli import main

BOTH = ["in process", pytest.param("installed", marks=pytest.mark.integration)]
"""The params of a fixture that yields command's result."""


@contextlib.contextmanager
def command(request, settings):
    """Yield a function that runs gateseal --json and returns its result.

    settings is Git configuration for every run. The function takes the
    repository, the arguments, the exit code it requires, and env with further
    variables for that run.
    """
    if request.param == "installed":
        installed = request.getfixturevalue("installed")
        base = with_git_config(installed.environment, settings)
        with on_machine(installed):
            yield lambda root, *arguments, code=0, env=None: installed.cli(
                root, *arguments, code=code, env=base | (env or {})
            )
        return

    def run(root, *arguments, code=0, env=None):
        variables = with_git_config(dict(os.environ), settings) | (env or {})
        output = io.StringIO()
        with pytest.MonkeyPatch.context() as patch:
            for name, value in variables.items():
                patch.setenv(name, value)
            with contextlib.redirect_stdout(output):
                exit_code = main(["--repo", str(root), "--json", *arguments])
        result = json.loads(output.getvalue())
        assert exit_code == code, result
        return result

    yield run
