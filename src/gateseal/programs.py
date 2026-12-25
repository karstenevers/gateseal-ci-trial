"""Find a program in the folders of PATH, and in no other folder.

Windows also starts a program that has no folder in its name from the working
folder, which is the repository when a hook runs. So gateseal starts each
program by the path that find_program returns, and a program that only the
repository holds does not start.

Each start of a hook loads this module, so it imports only the standard
library.
"""

import os


def find_program(name: str, path: str | None = None) -> str | None:
    """Return the first file that a folder of path holds as the program name.

    path defaults to PATH. An empty folder of path names the working folder,
    so it is skipped. Windows lists in PATHEXT the endings of the files that
    it starts, such as .EXE and .CMD, and name may leave its ending out.
    Without PATHEXT, a program is a file that the user may execute.
    """
    if path is None:
        path = os.environ.get("PATH", os.defpath)
    endings = [end for end in os.environ.get("PATHEXT", "").split(os.pathsep) if end]
    if name.lower().endswith(tuple(end.lower() for end in endings) or ""):
        endings = [""]
    for folder in filter(None, path.split(os.pathsep)):
        for ending in endings:
            file = os.path.join(folder, name + ending)
            if os.path.isfile(file) and os.access(file, os.X_OK):
                return file
    return None
