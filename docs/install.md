# Install gateseal

Repository maintainers use gateseal to configure and upgrade checks. Teammates use it to install pre-commit and the commit hook in their clones, as [Work in a configured repository](work-in-a-configured-repository.md) shows.

Install [uv](https://docs.astral.sh/uv/). Then run:

```sh
uv tool install gateseal
```

In a configured repository, install the version that `gateseal.lock` names under `gateseal.version`. Replace `VERSION` with it:

```sh
uv tool install "gateseal==VERSION"
```

## Requirements

| Requirement | Version and use |
| --- | --- |
| Python | 3.11 or later. `gateseal policy lock` and `policy add` need 3.11.18, 3.12.16, 3.13.18, 3.14.10, 3.15.2 or a later release of the same line, because earlier releases trust compromised certificates. |
| Git | 2.54.0 or later for repository commands and commits. |
| uv | 0.13.6 or later is tested for installation and for the pre-commit that gateseal installs, and for commits when the policy selects a tool that runs in the uv project, such as Pyright. |
| pre-commit | 4.7.0 or later for commits when installed separately. |
| mise | 2026.10.19 or later for release binaries such as Betterleaks, and for tools from npm such as ESLint. These need no Node or npm on the machine. |

gateseal supports macOS on arm64, Linux on x86-64 or arm64 with glibc, and [Windows on x86-64](#windows) for commits and pushes. WSL, Intel Mac, and Linux with musl are not tested. Git submodules are not covered.

## Windows

On Windows, a commit and a push run the same checks as on Linux and macOS. The generated CI job runs on Linux.

| | |
| --- | --- |
| Tested | Windows Server 2025 on x86-64 with Git for Windows. A commit from Git Bash, PowerShell and cmd. `core.autocrlf` on and off. A linked worktree. A folder name with a space and a non-ASCII letter. A push with Git LFS. A Node project. |
| Not tested | Windows 10 and 11. Windows on arm64. Graphical Git clients. Antivirus software. A proxy. |

gateseal checks that no part of a path is a link before it writes one of its files. On Windows, a link that is made after this check can still move the write.

On Windows, pre-commit starts a script only when its first line names the interpreter through `env`, such as `#!/usr/bin/env sh`. Begin a repository hook that way. A gateseal command that installs the hooks changes that line in an earlier hook that pre-commit keeps, such as the push hook of Git LFS.

On Windows, Jest measures no file of a project in a folder whose name has `[` or `]`. Keep such a project in a folder without them.

## How gateseal installs pre-commit

gateseal installs pre-commit when a command first needs it. It installs the version that its release names, in `~/.local/share/gateseal`, or in `$XDG_DATA_HOME/gateseal` when that is set. It keeps a newer version that is already there. It changes no PATH and no global Git setting.

In a repository with `gateseal.lock`, the commands `configure`, `upgrade`, `run`, `fetch`, and `gate` also install the commit hook in that clone. If the repository has [checks at a push](work-in-a-configured-repository.md#checks-at-a-push), the command also installs the push hook. Other clones do not change. A CI job gets pre-commit but no hook.

An existing hook stays as `pre-commit.legacy` and runs first. If `core.hooksPath` is set, Git skips the hooks of the clone. gateseal then leaves them as they are and shows a warning. See [Troubleshoot gateseal](troubleshooting.md#git-uses-a-different-hooks-directory).

Earlier releases of gateseal named the folder `git-template` in the global `init.templateDir`, so Git copied the commit hook into every new clone. The first `configure`, `upgrade`, `run`, `fetch`, or `gate` in a configured repository that does not stop with an error removes that setting and the folder. Its result names `init.templateDir`. If Git cannot unset the setting, the result names the file that holds it.

To remove the hooks from a clone, run `uvx pre-commit uninstall --hook-type pre-commit --hook-type pre-push` in it. Where gateseal added the hook `gateseal-lfs-upload`, also run `git config --local --remove-section hook.gateseal-lfs-upload`. If the clone uses Git LFS, then run `git lfs update`, so that Git LFS writes its push hook again.

## Use your own pre-commit

You can commit with your own pre-commit 4.7.0 or later, without gateseal. Run this in each clone:

```sh
pre-commit install
```

A gateseal command in that clone replaces the hook with the hook of gateseal's pre-commit.
