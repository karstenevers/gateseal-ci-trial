"""What a stand-in program starts with: its arguments and byte-exact output.

program writes each stand-in as a Python program that imports this module,
so a stand-in runs the same on every system and prints LF line ends.
"""

import os
import sys
from pathlib import Path

__all__ = ["Path", "append", "args", "os", "say", "sys", "warn"]

args = sys.argv[1:]


def say(*lines):
    """Print each line to standard output with LF."""
    sys.stdout.buffer.write("".join(f"{line}\n" for line in lines).encode())
    sys.stdout.flush()


def warn(*lines):
    """Print each line to standard error with LF."""
    sys.stderr.buffer.write("".join(f"{line}\n" for line in lines).encode())
    sys.stderr.flush()


def append(path, *lines):
    """Append each line to the file at path with LF."""
    with open(path, "a", encoding="utf-8", newline="\n") as file:
        file.write("".join(f"{line}\n" for line in lines))
