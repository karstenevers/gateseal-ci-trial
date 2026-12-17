"""The cleaned process environments that gateseal starts Git, uv and mise in.

A variable of the user's shell, such as a uv override, then cannot change
what gateseal reads or installs. pre-commit and its hooks do not get one:
they run in the caller's environment, as they do at git commit.

A CI job gets its own environment first, from one list that both the
generated preparation and gateseal itself apply.
"""

import os
from collections.abc import Mapping
from pathlib import Path

JOB_HOME = "gateseal-home"
"""The job's home folder, in the folder that lasts one job."""

JOB_FOLDERS = {
    "USERPROFILE": "",
    "XDG_CONFIG_HOME": ".config",
    "XDG_CACHE_HOME": ".cache",
    "XDG_DATA_HOME": ".local/share",
    "XDG_STATE_HOME": ".local/state",
    "APPDATA": "AppData/Roaming",
    "LOCALAPPDATA": "AppData/Local",
    "TEMP": "tmp",
    "TMP": "tmp",
    "TMPDIR": "tmp",
    "MISE_SYSTEM_DATA_DIR": "mise-system",
}
"""The variables that name a folder in the job's home, besides HOME, and each
folder's path below it.

Tools on Windows read USERPROFILE, APPDATA, LOCALAPPDATA and TEMP where tools
on Linux read HOME and TMPDIR, and mise reads the XDG variables on both. A job sets them
all on every machine, so pre-commit, uv, mise and npm store nothing in the
agent's home. mise's system folder moves into the home too, so a tool installed
for every user of the agent never stands in for the job's own.
"""

JOB_DROPPED = (
    "GIT_CONFIG_GLOBAL",
    "GIT_TEMPLATE_DIR",
    "PRE_COMMIT_HOME",
    "SKIP",
    "UV_CACHE_DIR",
    "UV_PYTHON_CACHE_DIR",
    "UV_PYTHON_INSTALL_DIR",
    "UV_CONFIG_FILE",
    "UV_PROJECT_ENVIRONMENT",
    "PIP_CACHE_DIR",
    "VIRTUALENV_OVERRIDE_APP_DATA",
)
"""The agent's variables that a CI job drops, besides every variable whose
name starts with JOB_DROPPED_PREFIX.

The agent's own storage variables, its environment for uv projects and its
template folder would each take precedence over the job's home. A mise setting
could turn auto-install off and let mise start an unchecked program from PATH.
The agent's SKIP would stop pre-commit from running every selected hook.
"""

JOB_DROPPED_PREFIX = "MISE_"


def job_environment(environment: Mapping[str, str], temporary: str) -> dict[str, str]:
    """Return environment as a CI job runs: its home in temporary, with
    JOB_FOLDERS in it, and without JOB_DROPPED and the variables of
    JOB_DROPPED_PREFIX."""
    home = Path(temporary) / JOB_HOME
    kept = {
        key: value
        for key, value in environment.items()
        if key not in JOB_DROPPED and not key.startswith(JOB_DROPPED_PREFIX)
    }
    folders = {name: str(home / folder) for name, folder in JOB_FOLDERS.items()}
    return kept | {"HOME": str(home)} | folders


def clean_environment() -> dict[str, str]:
    return {
        key: value
        for key, value in os.environ.items()
        if not key.startswith(
            (
                "PYTHON",
                "UV_",
                "PIP_",
                "VIRTUALENV_",
                "CONDA",
                "DYLD_",
                "MISE_",
            )
        )
        and key
        not in ("VIRTUAL_ENV", "__PYVENV_LAUNCHER__", "LD_PRELOAD", "LD_LIBRARY_PATH")
    }


def tool_environment() -> dict[str, str]:
    """Return the cleaned environment.

    GIT_CONFIG makes git config, and no other command, read only the file it
    names, so with it gateseal would miss settings that a commit obeys.
    """
    return {
        key: value for key, value in clean_environment().items() if key != "GIT_CONFIG"
    }


def uv_environment() -> dict[str, str]:
    env = tool_environment()
    for name in ("UV_CACHE_DIR", "UV_PYTHON_CACHE_DIR"):
        if name in os.environ:
            env[name] = os.environ[name]
    env.update(
        {
            "UV_PYTHON_PREFERENCE": "only-managed",
            "UV_HTTP_CONNECT_TIMEOUT": "10",
            "UV_HTTP_TIMEOUT": "30",
            "UV_HTTP_RETRIES": "1",
            "UV_NO_PROGRESS": "1",
        }
    )
    return env
