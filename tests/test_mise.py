"""gateseal asks the mise on PATH for its version before a hook needs mise.

A Python program stands in for mise and records the environment it gets.
"""

import os
from pathlib import Path

import pytest
from conftest import SYSTEM_PATH
from gateseal.tools.mise import require_mise
from stand_ins import program
from test_lock_configure import refused

RECORD = (
    "lines = [f'{{k}}={{v}}\\n' for k, v in os.environ.items()]\n"
    'Path({seen!r}).write_text("".join(lines))\n'
)
"""A stand-in's line that writes its environment to seen."""


def path_with(tmp_path, monkeypatch, source):
    """Put a mise that runs source first on PATH, and return the environment."""
    mise = program(tmp_path / "shims" / "mise", source)
    path = os.pathsep.join([str(mise.parent), *SYSTEM_PATH])
    monkeypatch.setenv("PATH", path)
    return mise, {"PATH": path, "HOME": str(tmp_path)}


def test_mise_reports_its_version_from_a_scratch_directory(tmp_path, monkeypatch):
    seen = tmp_path / "environment"
    mise, env = path_with(
        tmp_path,
        monkeypatch,
        RECORD.format(seen=str(seen)) + 'say("2026.10.19 linux-x64")\n',
    )
    assert os.path.normcase(require_mise(env)) == os.path.normcase(mise)
    found = dict(line.split("=", 1) for line in seen.read_text().splitlines())
    scratch = Path(found["MISE_DATA_DIR"]).parent
    names = ("MISE_DATA_DIR", "MISE_STATE_DIR", "MISE_SYSTEM_DATA_DIR")
    assert [found[name] for name in names] == [
        str(scratch / "data"),
        str(scratch / "state"),
        str(scratch / "system"),
    ]
    assert (found["MISE_OFFLINE"], found["HOME"]) == ("1", str(tmp_path))
    assert not scratch.exists()


@pytest.mark.parametrize("cache", [None, "/shared/download cache"])
def test_only_the_callers_download_cache_reaches_mise(tmp_path, monkeypatch, cache):
    seen = tmp_path / "environment"
    _, env = path_with(
        tmp_path,
        monkeypatch,
        RECORD.format(seen=str(seen)) + 'say("2026.10.19 linux-x64")\n',
    )
    if cache is None:
        monkeypatch.delenv("MISE_CACHE_DIR", raising=False)
    else:
        monkeypatch.setenv("MISE_CACHE_DIR", cache)
    require_mise(env)
    found = dict(line.split("=", 1) for line in seen.read_text().splitlines())
    assert found.get("MISE_CACHE_DIR") == cache


@pytest.mark.parametrize(
    "printed", ['say("2026.10.18 linux-x64")\n', "", 'say("unknown")\n']
)
def test_an_older_or_unreadable_mise_version_is_refused(tmp_path, monkeypatch, printed):
    _, env = path_with(tmp_path, monkeypatch, printed)
    failure = refused(require_mise, env)
    assert (failure.code, failure.exit_code, str(failure)) == (
        "mise_version_mismatch",
        4,
        "gateseal requires mise 2026.10.19 or later.",
    )
