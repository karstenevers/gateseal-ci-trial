# Troubleshoot gateseal

Read the error and its `Next:` instruction. For a stopped commit, also read the hook's filename and rule.

From the affected worktree, run:

```sh
gateseal status --verbose
```

The report checks the selected configuration, gateseal's pre-commit, the commit and push launchers, and mise. Follow the reported next step. See [Commands and results](commands-and-results.md#status).

## A commit runs no checks

From the clone root, run `pre-commit install`, or `gateseal fetch` if you installed gateseal. Either installs the commit hook. pre-commit keeps an existing hook as `pre-commit.legacy` and runs it first.

## A push runs no checks or stops for Git LFS

From the clone root, run `pre-commit install` or `gateseal fetch` again. Either installs the push hook if the repository has checks at a push. `gateseal fetch` also adds the hook that starts Git LFS at each push.

If a push reports that no push hook starts Git LFS, Git LFS was set up after the push hook of pre-commit. Run `gateseal fetch`, or run these commands from the clone's root, unless the message names another repair:

```sh
git lfs update --force
pre-commit install
```

On Windows, run `gateseal fetch`. There, pre-commit cannot start the push hook that Git LFS writes.

Until you repair the clone, a push from a branch without checks at a push uploads no LFS object, and nothing stops it.

In a repository with SHA-256 object names, pre-commit 4.7.0 stops the deletion of a remote branch. Add `--no-verify` to that `git push`.

## Git uses a different hooks directory

A `core.hooksPath` setting makes Git use that directory instead of the clone's hooks. gateseal then installs no hook and shows a warning. Remove the setting and run `pre-commit install` in each clone.

To keep the setting, install the launchers in that directory:

1. Run `pre-commit init-templatedir -t pre-commit -t pre-push` with a temporary directory.
2. In the configured directory, rename any existing `pre-commit` to `pre-commit.legacy`. Copy `hooks/pre-commit` from the temporary directory into it.
3. If the repository has checks at a push, do the same for `pre-push`. An existing `pre-push` is often the push hook of Git LFS.

## A command cannot install pre-commit

gateseal installs pre-commit with uv. Without uv 0.13.6 or later on `PATH`, the command stops with `missing_prerequisite` or `uv_version_mismatch`. Install uv 0.13.6 or later. Then retry. When uv fails, the command stops with `tool_failed` and shows the output of uv.

## A commit asks for a newer pre-commit

The repository's gateseal release needs a newer pre-commit than the one that runs the commit. Update your pre-commit, or run `gateseal fetch` with the release that `gateseal.lock` names, which installs the pre-commit of that release. Commits in repositories on older releases still pass with the newer pre-commit. The commands of gateseal 0.3.0 and older accept only their own pre-commit, though commits still pass. Move a repository on such a release to a newer one with [`gateseal upgrade`](upgrade.md).

## A command reports download_failed

`gateseal fetch` or `gateseal gate` could not download a release binary or build a hook environment. No check ran. Run the command again, or start the CI job again. If the download fails each time, read the output of mise or pre-commit after the first line. See [A failed download](ci-gate.md#a-failed-download).

## The CI job cannot start bash on Windows

On Azure Pipelines, the job fails with "Unable to locate executable file: 'bash'" when the `bash` of Git for Windows is not on `PATH`. It fails with "Windows Subsystem for Linux has no installed distributions" when the `bash.exe` of WSL comes first on `PATH`. Add `C:\Program Files\Git\bin` to the `PATH` of the machine, before `C:\Windows\System32`, and start the agent again. See the [machine requirements](ci-gate.md#machine-requirements).

## The first commit fails

The first commit downloads the hook environments and the selected binaries. Check network access. Then retry. To make these downloads before a commit, run `gateseal fetch`.

- **A release binary or a tool from npm.** Betterleaks, ESLint and other such tools need mise 2026.10.19 or later on `PATH`. A tool from npm downloads Node from nodejs.org and its packages from the npm registry, through your proxy, CA, and registry settings.
- **`npm cannot install the locked packages`.** Read npm's error above that line.
- **`EINTEGRITY`, or `npm installed no` and a package.** The registry sent a package whose hash differs from the policy's lockfile, or sent none. Retry. If it keeps failing, ask the policy author to investigate.
- **`Lock inputs or ownership disagree with the selected policy`.** A tool from npm reads its lockfile from the policy at its first use, and `gateseal.lock` records another lockfile than the policy holds. Run `gateseal configure`.
- **A policy from Git that the first commit cannot fetch.** A tool from npm reads its lockfile from the policy's commit at its first use, with your Git. Check your access to the policy repository as in [Adopt a team policy](adopt-a-team-policy.md).
- **mise has no install of the pinned Node.** Turn on mise's auto-install.
- **Pyright.** It needs uv on `PATH` and a current `uv.lock`. Its first run installs the project's packages.
- **An archive checksum keeps failing.** Ask the policy author to investigate the upstream release.

## A type checker does not read the project's packages

A tool that runs in the uv project reads its own environment, `.gateseal/environments/<name>`, not `.venv`. uv installs the default dependency groups into it. If the checked code imports from an extra or another group, ask the policy author to list it in the [tool's definition](tool-definitions.md#tools-in-the-uv-project).

## A command reports shadowed_tool

`uv.lock` installs a package with a tool's name and pinned version from the project's own source, such as a path or a Git repository. uv would run that package in place of the reviewed release. Install the package from a package index, or give the project's own package another version. Then run `uv lock`.

## The test hook does not find pytest

The `tests with coverage` hook runs pytest in the repository's uv project. Put pytest in a dependency group that uv installs by default, such as `dev`, or in a group that the tool's definition lists.

The hook also needs a uv cache whose path holds no space. Run `uv cache dir`. If the path holds a space, set `UV_CACHE_DIR` to a path without one. Then retry.

## A push stops at the Node project's packages

The hook `gateseal-node-packages` installs the packages that the lockfile pins, before checks such as `tsc`. If the lockfile does not match `package.json`, run `npm install` or `pnpm install`. Commit the lockfile. Then push again. If the project lacks `package.json` or a lockfile, the hook names the file to add.

If `tsc` reports missing types after the install, such as `error TS2307: Cannot find module`, check whether an install script or a code generator makes them. No install script runs. Set the generator in the Manifest, as [Manifest and Lock](policy-contract.md#node) shows. If it reports `error TS5101` or `error TS5102`, `tsconfig.json` sets an option that TypeScript 7 removed, such as `baseUrl`. Replace the option. With TypeScript 6, `"ignoreDeprecations": "6.0"` in `compilerOptions` also allows it.

If the generate step stops a push, the message names the command. If no package that the lockfile pins provides the program, add that package to `package.json`, install it, and commit the lockfile. Or correct `generate` and run `gateseal configure`. If the program fails, read its output above the message.

## A setting of npm or pnpm stops a push

The hook `gateseal-node-packages` obeys the npm and pnpm settings in `.npmrc`, `pnpm-workspace.yaml`, and the environment. Run `npm config list` or `pnpm config list` in the repository to see them.

- `tsc` reports `error TS2307: Cannot find module`: a setting leaves out a package that `tsc` needs, such as `omit=dev` or `production=true`. Remove the setting, or move the package into `dependencies`.
- pnpm reports `ERR_PNPM_ABORTED_REMOVE_MODULES_DIR_NO_TTY`: `node_modules` holds an install with other settings, such as one from `pnpm install --prod`. pnpm asks before it removes `node_modules`, and a push has no terminal for the question. Run `pnpm install` in a terminal and answer yes.

Then push again.

## A generated file differs

Do not edit generated files. To change checks, edit the Manifest, `gateseal.toml`, and run `gateseal configure`, as [Adjust a setup](adjust-a-setup.md) shows. If the Lock was deleted by mistake, restore it from Git. If `ownership_conflict` names an edited generated file, save any changes you need. Restore the generated file before retrying.

## A hook changes a file or reports a secret

Review the edits with `git diff`. Stage the intended changes. Retry the commit. For a real credential, remove it. Rotate it. For a false positive, ask the policy author to review the rule. The author can turn the rule off or skip the path in the policy's rule file. The bundled Betterleaks checks ignore repository ignore files and inline allow comments. Neither can suppress a finding.

## A commit reports a changed installed tool

Investigate what replaced the program. Remove the installation directory named in the message. Then retry the commit. mise installs the recorded archive again and checks its SHA-256.

## A command reports alternate_index

Unset `GIT_INDEX_FILE`. Retry the repository command. Policy authoring commands can run with that variable set.

## Unstaged edits are missing after a stopped commit

pre-commit saves unstaged edits in a patch before checking staged files. The patch can hold the only copy if restoration stopped. Find its path in the `[INFO] Stashing unstaged files to` line. From the worktree root, replace `/path/to/patch` with that path. Run:

```sh
git apply --whitespace=nowarn /path/to/patch
git diff
```

Confirm that the edits are back before deleting the patch. If the output is gone, look for files whose names start with `patch` in `~/.cache/pre-commit`. `PRE_COMMIT_HOME` or `XDG_CACHE_HOME` can select another cache.
