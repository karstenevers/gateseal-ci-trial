"""What a test needs to start gateseal's hook of a tool from npm by hand.

pre-commit starts gateseal-npm-tool from its own environment. A test starts
the same module with this test's Python, in the repository and with the
environment of the commit.
"""

import json
import sys
from pathlib import Path

from gateseal.validation import sha
from installation import process, success

HOOK = [sys.executable, "-m", "gateseal.npm_tool"]
"""The words that start the hook's program."""

ASK_NODE = (
    "from gateseal import npm_tool\n"
    "print(npm_tool.pinned_node(*npm_tool.locked_node()))"
)


def hook_entries(root):
    """Return each hook of root's native configuration, by the ID a user names."""
    config = json.loads((root / ".pre-commit-config.yaml").read_bytes())
    hooks = [hook for repo in config["repos"] for hook in repo["hooks"]]
    return {hook.get("alias", hook["id"]): hook for hook in hooks}


def hook_command(root, hook):
    """Return the words that start the hook of a tool from npm in root."""
    return [*HOOK, *hook_entries(root)[hook]["args"]]


def pinned_node(root, env):
    """Return the program of the Node that root's Lock pins."""
    node = success([sys.executable, "-c", ASK_NODE], root, env).stdout.strip()
    return f"{node}/node"


def on_node(root, env, *arguments):
    """Return what node prints for arguments on the Node that root's Lock pins."""
    return success([pinned_node(root, env), *arguments], root, env).stdout.strip()


def install_of(root, env, tool):
    """Return the folder in env's cache that holds the packages of tool in root."""
    cache = Path(env["HOME"]) / ".cache"
    lock = json.loads((root / "gateseal.lock").read_bytes())
    recorded = lock["components"][tool]["lockfile_sha256"]
    node = lock["native_artifacts"]["node"]["version"]
    [folder] = [
        path.parent
        for path in cache.glob(f"gateseal/npm/*/node-{node}/*/package-lock.json")
        if sha(path.read_bytes()) == recorded
    ]
    return folder


INSTALL = (
    "import sys\n"
    "from gateseal import npm_tool\n"
    "version, archives = npm_tool.locked_node()\n"
    "node = npm_tool.pinned_node(version, archives)\n"
    "with open(sys.argv[2], encoding='utf-8') as file:\n"
    "    try:\n"
    "        print(npm_tool.install(node, version, sys.argv[1], file.read()))\n"
    "    except npm_tool.Stopped as stopped:\n"
    "        sys.exit(str(stopped))\n"
)


def install(root, env, tool, lockfile):
    """Install the lockfile in the file lockfile as tool's on root's Node.

    The hook installs a lockfile of the policy in the same way, so a test can
    try a lockfile that no policy holds.
    """
    code = [sys.executable, "-c", INSTALL, tool, lockfile]
    return process(code, root, env)
