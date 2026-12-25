# Changelog

All notable changes to gateseal are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/). Before 1.0, a minor release may
change the manifest, policy or lock format, and its entry says how to move.

## [Unreleased]

### Added

- `gateseal policy outdated` lists the tools of a policy that have a newer
  stable release. In a CI job, `--pull-request` adds those releases to the
  reviewed versions in one pull request and changes no pin. See "Keep tool
  versions current" in the policy author's guide.
- Tested definitions for a team policy, of
  [ShellCheck, shfmt, hadolint and actionlint](docs/add-a-tool.md#lint-shell-scripts-dockerfiles-and-workflows)
  and of [codespell and yamllint](docs/add-a-tool.md#check-spelling-and-yaml-style).

### Changed

- A new docs page, "Keep CI fast", lists what makes the CI gate faster: the
  time budget, tests on all cores, a larger runner, a merge queue and the gate
  as a job of your own workflow.
- The docs show how to run `python-tests` on all cores with `pytest-xdist`.
- The docs show `pre-commit install` again as the step for a developer in a
  configured repository, who needs no gateseal. `gateseal fetch` stays an
  option, and the docs say what it adds.
- The bundled policy runs every tool from npm on Node 24.24.0, which has the
  Node security fixes of 2026-12-09. The tools keep their versions.
- The `hygiene` capability of the bundled policy runs three more checks of
  pre-commit-hooks: `mixed-line-ending`, `check-toml` and `check-symlinks`.
  A repository that selects `hygiene` gets them with
  `gateseal upgrade --policy bundled`. Before you upgrade, rename a hook of
  your own in `gateseal.toml` that has the ID or name of one of the
  [new hooks](src/gateseal/data/tools/pre-commit-hooks.tool.toml), and run
  `gateseal configure`.

## [0.4.0rc1] - 2026-12-13

This is a release candidate. Install it with `uv tool install "gateseal==0.4.0rc1"`. A plain `uv tool install gateseal` skips it.

To move a repository from 0.2.0 or 0.3.0, run `gateseal upgrade` with this
release, or `gateseal upgrade --policy bundled` if the repository uses the
bundled policy. A team policy from Git moves first: set `schema = 6` in
`policy.toml`, run `gateseal policy lock` with this release and tag the
result as a new release. Then move each repository with
`gateseal upgrade --policy-tag <new tag>`. Review the changed files and commit
them together. Each developer then installs this release and runs
`gateseal fetch` once in each clone.

### Added

- A repository can follow the releases of its team policy. `gateseal upgrade
  --newest-policy` adopts the newest release tag of the selected Git policy
  without naming it. `follow_policy = true` in `[ci]` adds a daily job that
  opens a pull request for each new release. On GitHub Actions it is a
  workflow with the token in the secret `GATESEAL_UPGRADE_TOKEN`. On Azure
  Pipelines it is a second pipeline that uses the job's own token. See
  "Follow policy releases automatically" in the upgrade guide.
- A commit and a push run on Windows on x86-64, from Git Bash, PowerShell and
  cmd. A `release-binary` definition may map `windows-x64`, and a checked
  program may come in a zip archive. The bundled policy records the Windows
  archives of Betterleaks, OSV-Scanner and Node. A team policy locked before
  this release keeps loading; run `gateseal policy lock` in it to add the
  Windows archives. On Windows, a command that installs the hooks changes a
  kept hook that starts with `#!/bin/sh`, such as the push hook of Git LFS,
  into one that pre-commit can start. The bundled policy pins the CRAP hooks at
  0.1.4, which match a `.crap-baseline.toml` entry to a Python file in a
  folder on Windows. The install page lists what is tested on Windows. The
  generated CI job still runs on Linux.
- The CI gate checks every tracked file when a pull request, merge group or
  push changes the Lock, a file that gateseal generates, such as a tool's
  configuration, or a start file of a selected tool, such as `uv.lock` or
  `package.json`. Before, it checked only the changed files, so a green gate
  could hide a failure in a file that the change did not touch. The result
  names the file. A tool definition lists its start files in the new
  `start_files` field.
- gateseal runs on Linux on arm64 with glibc. A commit, `gateseal fetch` and
  the CI gate work there, and a `release-binary` definition may map
  `linux-arm64`. To run the gate on an arm64 runner, name it with the
  existing `runs_on` or `pool` key. The bundled policy records the arm64
  archives of Betterleaks, OSV-Scanner and Node. A team policy locked before
  this release keeps loading; run `gateseal policy lock` in it to add the
  arm64 archives.
- A Node project can generate code before its checks, such as a Prisma
  client or GraphQL types, without a commit of the generated files. Set
  `generate = ["prisma", "generate"]` in a `[node]` table of the Manifest.
  The hook that installs the packages then runs the program from a package
  that the lockfile pins, on the pinned Node, before `tsc`, type-aware ESLint
  rules, knip and the test tools. It runs at a push, in the CI gate, and at a
  commit only when such a check runs there. A failed step stops the push, and
  its message names the command.
- `gateseal upgrade` moves gateseal and a team's Git policy in one call, such
  as `gateseal upgrade --policy-tag team-2027.01` with the new gateseal. A
  repository on a policy tag that the new gateseal cannot read moves to a tag
  in the new policy layout this way, and keeps its Lock. Without a policy
  tag, the move stops and its message names `--policy-tag` and
  `--policy-commit`.

### Changed

- gateseal no longer sets Git's global `init.templateDir`, so a clone without
  `gateseal.lock` runs no hook of gateseal at `git commit` and prints nothing.
  `gateseal setup` and its `--refresh` flag are gone. In a clone with
  `gateseal.lock`, `gateseal configure`, `upgrade`, `run`, `fetch` and `gate`
  install pre-commit, the commit launcher, and the push launcher where the
  configuration asks for one, so a teammate runs `gateseal fetch` once in a
  new clone. `run` and `gate` install pre-commit on first need instead of
  stopping with `needs_setup`. A command leaves a launcher it cannot replace
  safely, such as a link or another tool's hook beside a `.legacy` file, and
  names it, and it leaves the launchers alone where `core.hooksPath` is set.
  The first such command on a machine that ran the earlier setup unsets
  `init.templateDir` and deletes gateseal's `git-template` folder. A clone
  made before keeps the launcher that Git copied into it; remove it with
  `pre-commit uninstall` where there is no `gateseal.lock`.
- The built-in test checks, `python-tests`, `typescript-vitest` and
  `typescript-jest`, run at every push and in every CI gate, whatever changed.
  A change to a file that the tests read, such as a YAML file, a template or
  a lockfile, now runs them, so a repository needs no test job of its own. A
  push that changes only docs also waits for the tests. The CRAP checks still
  run only when a code file changed.
- Each npm lockfile of a policy moves out of `policy.lock` into a file of its
  own, `locks/<tool>-<version>.package-lock.json`. `policy.lock` records the
  SHA-256 of each lockfile and keeps the rules of the ESLint presets, so a
  person can review it: the bundled `policy.lock` goes from 13,692 lines to
  443. The policy digest covers each lockfile that `policy.lock` names, and
  gateseal refuses a policy whose lockfile is missing or has another SHA-256.
  This is policy schema 6, and gateseal refuses a policy of schema 5 with
  `unsupported_schema`. To move a policy, set `schema = 6` in `policy.toml`
  and run `gateseal policy lock`. The command resolves each npm lockfile
  again, so a package deep in a tree can move to a newer version. Review the
  diff before you release the policy.
- A repository commits no npm lockfile. `gateseal configure` no longer writes
  `.gateseal/<tool>.package-lock.json`. The record of each tool from npm in
  `gateseal.lock` holds the SHA-256 of the tool's lockfile, which the policy
  holds. A repository that adopts the bundled policy with every capability
  commits 1,674 lines in place of 14,576. The first commit with a tool from
  npm in a clone reads the lockfile from the pinned policy. It already needed
  the npm registry. With a policy from Git, it now also fetches the policy's
  commit with your Git, as `gateseal check` does. Later commits read nothing.
  `gateseal upgrade` deletes the lockfiles that an earlier release wrote.
- The generated CI file is shorter. Only the step after the checkout is a
  bash script, which checks the machine, downloads uv and mise, and installs
  gateseal.
  Each later step runs one command: `gateseal fetch`, then `gateseal gate`.
  In a GitHub Actions or Azure Pipelines job, `gateseal gate` without
  revision flags reads the commits from the job's event, and checks the same
  files and commits as before. For an event that it does not handle, it stops
  with `unsupported_event`, exit code 2, and a message that names the event.
  In a CI job, `gateseal fetch` installs pre-commit first. In the generated
  job, each command keeps its home folder in the job's temporary folder.
- Each hook entry of a bundled tool starts a program directly, with no `env`
  and no `/dev/null`, as a step to run on Windows. A tool of the uv project,
  such as Pyright, starts through gateseal's own hook `gateseal-uv-tool`
  under its own hook ID, as a tool from npm does. `SKIP=pyright` still works,
  and a failed hook shows `hook id: gateseal-uv-tool`. A repository that
  selects Betterleaks gets one more file, `.gateseal/betterleaks-ignore.txt`,
  which lists no finding. The next `gateseal upgrade` writes the new entries
  and the file.
- A policy's `minimum_compiler` may name a release candidate of gateseal,
  such as `0.4.0rc1`. A release candidate comes before its release, so
  0.4.0rc1 meets a minimum of 0.4.0rc1 but not 0.4.0.

### Fixed

- gateseal keeps a newer pre-commit than its release names, and each release
  accepts its own pre-commit or a newer one. A developer with repositories on
  two releases that name different pre-commit versions no longer alternates
  between their installs. The commands of gateseal 0.3.0 and older still
  accept only their own pre-commit. When the installed pre-commit is too old,
  `gateseal status` names the version found and the version needed.
- A committed `.gitleaksignore` or `.betterleaksignore` no longer hides a
  finding from the history scan of Betterleaks in the CI gate. The scan reads
  the worktree's Git directory, which a definition's `history.args` name as
  `{git-dir}`.
- The bundled `secrets` capability no longer reports a dependency's version
  in a lockfile as a password, such as `"@inquirer/password": "^5.3.1"` in the
  npm tree of StrykerJS. The finding stopped the commit that adopted
  `typescript-mutation`, a commit of a repository's own `package-lock.json`,
  and the CI gate's history scan. The bundled `rules/betterleaks.toml` now
  drops a finding whose secret is a version, and still scans every file. A
  team policy that copied the bundled rule file adds this pattern to the list
  in its top-level `filter`:
  `` `^[\^~]?\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?$` ``.

## [0.3.0] - 2026-11-28

To move a repository from 0.2.0, run `gateseal upgrade` with 0.3.0, or
`gateseal upgrade --policy bundled` if the repository uses the bundled policy.
It rewrites the generated CI file, which names the pinned release and no
longer holds a weekly run unless the Manifest sets `schedule = true`. Review
the changed files and commit them together. A team policy started from the 0.3.0 bundled policy
with `gateseal policy init` requires 0.3.0, so an older gateseal stops on it
with `incompatible_compiler`.

### Added

- The built-in `eslint-typed` tool, which runs ESLint with the rules that
  need type information at `git push` and in the CI gate. It is a
  `node-project` tool, so it runs after gateseal's hook has installed the
  project's packages. Its loader gives the parser the `tsconfig.json` at the
  repository root, and ESLint checks only the files that `tsconfig.json`
  includes. The bundled policy's new `typescript-typed-lint` capability runs
  it with the preset `@typescript-eslint/recommended-type-checked-only`, at
  the pins of `eslint`. A repository that does not select it gets no new
  check.
- `gateseal fetch` downloads each selected release binary, and the pinned Node
  of a tool from npm, with mise and builds the hook environments with
  pre-commit, before any hook runs. It tries
  a download three times. A download that still fails ends with
  `download_failed` and exit 4. The message names the archive or the hook
  repository and says that the code was not checked, and the result shows the
  output of mise or pre-commit.
- New keys in `[ci]` adjust the generated CI file. `branches` adds branches
  whose pushes the gate checks, such as `"release/*"`. `schedule = true` adds
  the weekly run. `timeout_minutes` sets the job's time limit. `pool` (Azure
  Pipelines) and `runs_on` (GitHub) run the job on your own agents or
  runners. `standalone = false` writes only the job, so that your own
  pipeline or workflow includes it and decides when it runs.
- The first step of the CI job stops with a clear message on a machine that
  is not Linux on x86-64 with glibc.
- The `uv-project` tool kind. A tool of this kind runs in the repository's own
  uv project, so a type checker reads the packages that the project installs.
  Its hook starts the program with `uv run --locked --exact --all-packages
  --with <package>==<version>`: the policy pins the tool, and the repository's
  `uv.lock` pins what the tool reads. Each tool has its own environment,
  `.gateseal/environments/<name>`, which holds exactly what `uv.lock` pins,
  so a commit and the CI gate read the same packages. The hook does not read
  or change `.venv`. A definition can list the project's `extras` and
  dependency `groups` that the tool needs, and `default_groups = false`
  leaves out the default groups. `gateseal configure` and `gateseal check`
  stop with `missing_project` in a repository without `pyproject.toml` or
  `uv.lock`, or with `tool.uv.managed = false`. The commit check and every
  command that reads the Lock stop with `shadowed_tool` when `uv.lock`
  installs a package with a tool's name and pinned version from the project's
  own source, such as a path. The commit check also stops a commit that does
  not hold `uv.lock` as a regular TOML file.
- The `project` scope of a tool definition. Its hooks get no file names and
  check the whole project. A hook runs at every commit, or, when it lists
  `types_or`, only when a file of those types changed.
- `scope = "project"` in a repository hook. The script gets no file names and
  runs once, so a code generator no longer runs several times at once on a
  long list of files. With `files`, it runs only when a file that it checks
  matches, such as a staged file at a commit. Without `files`, it runs every
  time.
- Reports. A hook of a tool definition lists in `writes` each file that it
  leaves for a later hook, and in `reads` each one that it takes. A report is
  `.gateseal/reports/<name>`, and an argument names it as `{<name>}`. A policy
  whose hook reads a report that no earlier hook writes stops with
  `missing_report`, and so does a Manifest that selects the reading hook
  without the writing one. A selection with a writing hook owns
  `.gateseal/reports/.gitignore`, so Git ignores the reports. `gateseal gate`
  deletes the reports of an earlier run first, and exits 2 with
  `missing_report` when a hook ran without a report that it reads, unless
  the writing hook failed. `check`,
  `status` and `doctor` name each report and the hook that writes it.
- The bundled policy's `python-types` capability, which runs Pyright in strict
  mode as a built-in `uv-project` tool. A repository that selects `python`
  alone gets no new check.
- Python test checks at a push and in the CI gate, as three opt-in
  capabilities of the bundled policy. `python-tests` runs the tests once under
  coverage.py 7.17.3 and writes coverage.py's JSON report. `python-crap` reads
  that report and fails a function in a changed Python file whose CRAP score
  is over 10, unless `.crap-baseline.toml` lists it. A change may lower or
  remove a baseline entry, but not add or raise one. At a push, an entry that
  a rebase or a merge brings from a fetched branch of the remote is not new.
  `python-mutation` runs
  pytestmut 0.1.0 on the lines that a push or a ranged gate changes, and fails
  on any mutant that no test kills. Each starts only when a Python file
  changed. A repository that selects none of them gets no new check.
- TypeScript test checks at a push and in the CI gate, as four opt-in
  capabilities of the bundled policy for an npm or pnpm project.
  `typescript-vitest` runs the project's tests once with Vitest 5.1.1, and
  `typescript-jest` with the project's own Jest, or else Jest 30.5.2, and
  each writes a coverage report.
  `typescript-crap` reads that report and fails a function in a changed file
  whose CRAP score is over 10, unless `.crap-baseline.toml` lists it. A change
  may not add a baseline entry. At a push, an entry that a rebase or a merge
  brings from a fetched branch of the remote is not new. `typescript-mutation`
  runs StrykerJS 10.1.1 on
  the lines that a push or a ranged gate changes, and fails on any change to
  the code that no test catches. The policy owns the limit and the mutation
  score. Each starts only when a TypeScript or JavaScript file changed. A
  repository that selects none of them gets no new check.
- `exclude` in a hook of a tool definition: a regular expression of the files
  that the hook never gets, such as test files.
- Python dependency checks, as three opt-in capabilities of the bundled
  policy. `python-lock` runs `uv lock --check` with uv 0.13.9 at each commit,
  in `gateseal run` and in the CI gate, and a stale `uv.lock` stops the commit
  with a message that names `uv lock`. `python-dependencies` runs deptry
  0.25.1 in the uv project and names each unused, missing or transitive
  dependency. The repository's `[tool.deptry]` settings apply, and deptry
  never reads `.gateseal/`, also when they set `exclude`. `python-audit` runs
  `uv audit` with uv 0.13.9 in the CI gate only. It asks `api.osv.dev` about
  each locked package, so a new advisory can fail a weekly run without a
  commit. The policy's `rules/uv-audit.toml` lists the ignored advisories, and
  a repository cannot add one. A repository that selects none of them gets no
  new check.
- `finding_exit_codes` in a hook of a tool definition: the exit codes with
  which the tool reports a finding. A hook that fails with another exit code
  is `stopped`, and `gateseal run` and `gateseal gate` report `tool_failed`
  and exit 4. An audit that cannot reach its service fails the gate this way.
- The push stage. A tool definition or a repository hook with
  `stages = ["push", "ci"]` runs at `git push` and in the CI gate, and not at
  commit or in `gateseal run`. A repository hook takes the new `stages` field.
  The generated `.pre-commit-config.yaml` of such a selection lists `pre-push`
  in `default_install_hook_types`, so `pre-commit install` and
  `gateseal setup --refresh` write a push launcher beside the commit launcher.
  `status` and `doctor` report it as the `push-launcher` check. A selection
  without a push hook compiles to the same files as before, and its clones
  get no push launcher. `gateseal setup --refresh` removes a push launcher
  that it wrote when no worktree of the clone has a push hook any more.
- The Git LFS upload hook. pre-commit's push launcher takes the place of the
  push hook of Git LFS, and runs that hook only if it was there first. So
  `gateseal setup --refresh` adds `hook.gateseal-lfs-upload` to the clone's
  Git configuration beside the push launcher, and removes it with that
  launcher, unless another push hook keeps Git LFS from writing its own.
  When it removes them in a clone that holds Git LFS objects, it runs
  `git lfs update`, so that the next push uploads through the push hook of
  Git LFS. At each push from a clone that holds Git LFS objects, it starts
  `git lfs pre-push`, on every branch and in every worktree, or stops the
  push when `git-lfs` is missing. Git LFS uploads before the checks at a
  push run, so a push that a check stops can leave its LFS objects on the
  remote, but not its branch.
- The `gateseal-lfs-check` hook, which runs at each push of a selection with
  a push hook. It stops a push from a clone that has no push hook that starts
  Git LFS, such as after a plain `pre-commit install`, when a file of its
  index or a commit that the remote lacks is of Git LFS. It names the repair:
  `gateseal setup --refresh`, or `git lfs update --force` and then
  `pre-commit install`, or a line to add to a push hook that pre-commit kept.
  It accepts any push hook of Git's configuration that runs
  `git lfs pre-push`.
- The `npm-package` tool kind. A tool of this kind installs a package from
  the npm registry once, into the user's cache folder, and runs it on the
  policy's Node, which mise installs and checks against the SHA-256 that the
  Lock records. A commit needs mise, but no Node or npm, and a later commit
  calls no npm. npm installs outside the repository's Node project and runs
  no install script, so the repository's `package.json`, `.npmrc` and
  `node_modules` do not change what runs. `gateseal policy lock` records
  npm's lockfile of each tool, and the hook installs exactly that tree,
  checking each package's integrity hash. npm reads only the user's proxy,
  CA and registry settings. Each Node version and each lockfile has its own
  install. Each hook skips every file that gateseal generates. In
  `.pre-commit-config.yaml`, each hook is gateseal's own hook
  `gateseal-npm-tool`, with the hook's own ID as its `alias` and one short
  line of arguments: the tool's name, its executable's name and the tool's
  own arguments. The hook reads the Node and the tool's lockfile from
  `gateseal.lock` and starts no shell. `SKIP` and gateseal's results name
  each hook by its own ID. For a failed hook, pre-commit prints
  `hook id: gateseal-npm-tool` below the hook's name.
- `node` in `policy.toml`, which pins one Node version for every tool from
  npm. It is required exactly when a tool runs on Node. `gateseal policy
  lock` records each Node archive's SHA-256 from the release's
  `SHASUMS256.txt` in a `node` record of `policy.lock`, and the Lock records
  the Node once in `native_artifacts`. A policy that uses `node` should set
  `minimum_compiler` to this release, because an older gateseal stops on the
  unknown field with `invalid_field`.
- `packages` in a tool's table of `policy.toml`, which pins the npm packages
  that a tool from npm installs beside itself, such as an ESLint parser.
- The `eslint` configuration format. Its rule file holds only `files`,
  `parser`, `plugins`, `presets` and `rules`, so no key loads another file.
  A parser or plugin must be a package that the tool's `packages` pin.
  `gateseal configure` writes the rules as `.gateseal/eslint.json`, and a
  loader of the ESLint definition gives them to ESLint.
- Presets in a rule file of the `eslint` format, such as
  `presets = ["eslint/recommended", "@typescript-eslint/strict"]`.
  `gateseal policy lock` reads each preset once on the policy's Node and
  records its rules in `policy.lock`. A commit gets the rules as data and runs
  no code of a preset. A rule in `rules` wins over a preset. A preset gives
  only its rules, not its other settings, such as parser options. A preset
  that the package does not have and a preset of a plugin that `packages` do
  not pin each give `invalid_field`, and the message names the preset. So
  does a preset with a rule that needs type information, unless the tool is
  of the `node-project` kind. `extends` gives `invalid_field`, and its
  message names `presets`.
- The bundled policy's `typescript` capability. It runs ESLint with the
  presets `eslint/recommended` and `@typescript-eslint/recommended` and
  applies their fixes, then formats with Prettier, on staged `.ts` and `.tsx`
  files. Its rule file turns off only `no-unexpected-multiline`, which
  conflicts with Prettier. The repository's own ESLint and Prettier settings
  do not apply. ESLint reports no unused disable comment, so its `--fix`
  keeps a comment for a rule that only `eslint-typed` runs. A rule file that
  sets Prettier's `plugins` gives `invalid_field`, because Prettier would
  load each plugin from the repository.
- `node` in each hook and finding entry of `run --json` and `gate --json`
  for a tool from npm. The `tool` diagnostic of `status`, `doctor` and
  `check` names that Node too.
- The `node-project` tool kind. A tool of this kind runs from npm on the
  policy's Node, as an `npm-package` tool does, and also reads the packages
  of the repository's own Node project. Before its hooks, gateseal's own hook
  `gateseal-node-packages` installs what `package-lock.json` or
  `pnpm-lock.yaml` pins into `node_modules`, without install scripts, in each
  stage that runs such a tool. A lockfile that does not match `package.json`
  stops the hook, and no later hook of that stage runs. The install obeys the
  npm and pnpm settings of the project and the user, such as `omit=dev`. A
  setting can make the hook fail, but no setting can make it pass with other
  packages than the lockfile pins. `gateseal configure`
  and `gateseal check` stop with `missing_project` in a repository without
  `package.json` or a lockfile, and with `ambiguous_project` in one with both
  lockfiles or with `npm-shrinkwrap.json` beside `package-lock.json`. Yarn
  and workspaces are not supported.
- The built-in `tsc` tool, which runs `tsc --noEmit` on the whole project
  with the `tsconfig.json` at the repository root, at `git push` and in the CI
  gate.
  The bundled policy's new `typescript-types` capability runs it, pinned to
  TypeScript 6.0.3, the version of its ESLint packages, and also reviews
  7.0.2 and 5.9.3. A repository that does not select it gets no new check.
- TypeScript dependency checks, as two opt-in capabilities of the bundled
  policy. `typescript-unused` runs knip 6.46.1 in the repository's npm or
  pnpm project at `git push` and in the CI gate, and names each unused file,
  export and dependency. knip reads only the policy's `rules/knip.toml`, not
  `knip.json` or the `knip` field of `package.json`. `typescript-audit` runs
  OSV-Scanner 2.7.1 on `package-lock.json` in the CI gate only. It asks
  `api.osv.dev` about each package, so a new advisory can fail a weekly run
  without a commit. It reaches the service through the machine's proxy and
  certificate settings. The policy's `rules/osv-scanner.toml` lists the
  ignored advisories, and a repository cannot add one. A repository that
  selects neither gets no new check.
- The install of a Node project's packages in `run --json` and `gate --json`,
  as a `hook` entry with the hook `gateseal-node-packages`, the tool
  `gateseal` and the origin `built-in`.
- A failed gate in GitHub Actions or Azure Pipelines shows more. The job log
  shows all the hook output, in color, and the diff of each file that a hook
  changed. Each failed hook adds an error annotation, on the file and line
  when the hook reports them. The run gets a summary of the failed checks and
  the next steps. In CI, every result shows all its output, as with
  `--verbose`.

- The CI gate lists the time of each check in its log, and names the
  slowest. The warning of a gate over its time budget names the slowest
  check and its time too.

### Changed

- When `gateseal-check` stops a commit, pre-commit runs no later hook, so no
  tool runs the files that the check refused.
- The generated CI file downloads the selected tools in a step of its own,
  before the gate. The next `gateseal upgrade` writes the file with the step.
  `gateseal gate` makes the same downloads before its first hook, so a failed
  download ends the gate with `download_failed` and no longer with
  `checks_failed`. The gate's time leaves out these downloads.
- The weekly run of the generated CI file is now off by default. The next
  `gateseal configure` or `gateseal upgrade` writes the file without it. Add
  `schedule = true` to `[ci]` to keep it.
- The CI job keeps its home folder and everything it installs in the job's
  temporary folder. It no longer changes the global Git configuration or the
  home folder of the agent's user.
- The bundled policy offers hooks with the IDs `pyright`, `uv-lock`,
  `uv-audit`, `deptry`, `eslint`, `eslint-typed`, `prettier`, `tsc`, `knip`,
  `osv-scanner`, `vitest-coverage`, `jest-coverage`, `crap-score-typescript`
  and `stryker`, and the names `pyright`, `uv lock check`, `uv audit`,
  `deptry`, `eslint`, `eslint with types`, `prettier`, `tsc`, `knip`,
  `osv-scanner`, `Vitest with coverage`, `Jest with coverage`,
  `CRAP score (TypeScript)` and `mutation tests (StrykerJS)`. A Manifest
  with a repository hook of such an ID or name stops with
  `duplicate_identifier`, also when it does not select the hook's capability.
  Rename the repository hook.
- gateseal reserves the hook IDs `gateseal-node-packages` and
  `gateseal-npm-tool` and their names `Install the Node project's packages
  from its lockfile` and `Start a tool from npm on the pinned Node` in every
  Manifest. A repository hook with any of them stops with
  `duplicate_identifier`. Rename the repository hook.
- A policy whose tool has a hook with the ID or name of one of gateseal's own
  hooks, such as `gateseal-check`, stops with `duplicate_identifier`. Rename
  the tool's hook.
- Two tools of a policy may take hooks from the same hook repository. Their
  hook IDs, hook names and outputs stay distinct.
- The bundled policy pins Ruff 0.17.5 and Betterleaks 1.10.1. It still reviews
  Ruff 0.17.1 and Betterleaks 1.9.0 and 1.8.0, so a Version Exception can keep
  one of them. The policy keeps its label `2026.11-team-tools`, so
  `gateseal upgrade` to this release stops with `bundled_policy_moves` until
  you add `--policy bundled`. A repository that moves and does not select
  `typescript` gets no new check and needs no Node.
- `gateseal status` exits 3 when a check fails, no longer 0. A script that
  expects exit 0 from `status` with a failed check must handle exit 3.
  `status` also warns when `core.hooksPath`
  is set or mise's install at first use is off, and names the fix. It still
  uses no network: in a clone that has not stored its policy, the `lock` check
  fails and names `gateseal check`, which fetches it.
- A Manifest may leave out `[choices]` and `[exceptions]`. A missing table
  has the same effect as an empty one. `gateseal configure` no longer writes
  them empty into a new Manifest, and a Manifest that has them stays valid.
  A gateseal before 0.3.0 stops on a Manifest without them with
  `invalid_field`.

### Removed

- `gateseal doctor`. Run `gateseal status`, which now reports the same checks
  and warnings and exits 3 when a check fails.

### Fixed

- The `command` of a failed result names the command that you gave, also
  when an option value such as `--repo check` names another command. It is
  `null` when gateseal cannot tell the command from the arguments, such as
  for an unknown command. The message of wrong arguments names the help of
  that command, such as `gateseal run --help`.

### Security

- `gateseal policy lock` and `gateseal policy add` need a Python release
  that blocks the compromised eMudhra intermediate certificates
  (CVE-2026-115557): 3.11.18, 3.12.16, 3.13.18, 3.14.10, 3.15.2 or a later
  release of the same line. On an earlier release, someone on the network path
  could change the checksums that they read over HTTPS, so they stop with
  `untrusted_python` before they read anything from upstream. Commits and the
  other commands still run on Python 3.11 and later.
- `gateseal setup` installs pre-commit on Python 3.14.10 or a later 3.14
  release, and reinstalls it when it runs on an earlier 3.14 release. It needs
  uv 0.13.6 or later, the first uv that downloads Python 3.14.10. The
  generated CI file asks uv for the same Python. The next `gateseal upgrade`
  writes the file with the new request.
- gateseal redacts a recognized credential in captured output even when
  terminal color codes split it or come right before it.
- In GitHub Actions and Azure Pipelines, a workflow or logging command in
  captured output, such as a hook's output, no longer runs.

## [0.2.0] - 2026-11-18

This release keeps no compatibility with 0.1.0. Every command refuses a Lock
that 0.1.0 wrote, and `gateseal activate` is gone. To move a repository from
0.1.0, delete `gateseal.lock`, `.pre-commit-config.yaml`, `.gateseal/` and
`.github/workflows/gateseal.yml`, then run `gateseal configure`.

### Added

- `gateseal setup` prepares a machine once: it installs pre-commit in a folder
  of its own and names a Git template with pre-commit's commit launcher in the
  global `init.templateDir`, so every new clone runs pre-commit at
  `git commit`. `gateseal setup --refresh` adds the launcher to an existing
  clone.
- The `gateseal-check` hook. `.pre-commit-config.yaml` lists gateseal's
  repository first, at the commit that the Lock pins, so pre-commit builds
  that gateseal and runs its hook before the tools. The hook compares the
  staged `gateseal.toml` and each staged generated file with the SHA-256 that
  the staged Lock records, with no network and no policy. A commit that stages
  an edited generated file stops and names `gateseal configure`. `gateseal
  run` skips the hook.
- `check_at_commit` in a tool definition's `[executable]`. `gateseal policy
  lock` records the SHA-256 of the program in each archive of such a tool,
  and the `gateseal-check` hook compares the program that mise starts with
  it, because mise never checks an installed tool again. Betterleaks sets it,
  so a commit on a machine with a replaced Betterleaks stops and names it. A
  team policy that reviews Betterleaks stops loading until you run `gateseal
  policy lock` on its directory again, which records these SHA-256s, and
  release it.
- Repository hooks. A `[hooks.<id>]` table in `gateseal.toml` runs a script
  of the repository after every policy hook, at a commit, in `gateseal run`
  and in the CI gate. It only adds a check: an ID or a name that a policy hook
  uses is refused.
- Optional hooks. `optional` in a capability of `policy.toml` lists hooks that
  a repository may leave out with `skip` in `[choices.<capability>]`. A
  skipped hook leaves the generated configuration, so a commit and the CI
  gate both skip it. gateseal reserves `skip` in every capability, as
  `exclude`.
- A page on how to adjust a setup, which lists each way to change the checks
  and who makes the change, and a section on hooks of your own in Work in a
  configured repository.
- A time budget for the CI gate. `time_budget_seconds` in `policy.toml` sets
  it in whole seconds. Each `gateseal gate` that checks files reports its time
  in a `duration` diagnostic. A gate over the budget also gives an
  `over_time_budget` warning and keeps the exit code that its checks decide.
- Azure Pipelines as a second CI provider. `gateseal configure --ci azure`
  writes `azure-pipelines-gateseal.yml`, which the Lock owns. Its builds run
  the CI gate on a Microsoft-hosted `ubuntu-24.04` agent for pull request
  validation, pushes to the default branch, a weekly schedule and manual
  runs. A Git policy on an `https://dev.azure.com/` URL gets the job's token,
  or the secret variable `GATESEAL_POLICY_TOKEN`, for that repository only.
  The pipeline names that repository as a resource that its job uses, which
  the job's token needs to read it.
  With `TF_BUILD=True`, text output prints each warning as a
  `##vso[task.logissue type=warning]` logging command.
- `gateseal gate --merge COMMIT` checks what a pull request's merge commit
  adds to its first parent, for a CI provider that names no base commit.
  `gateseal gate --after COMMIT` without `--before` checks every file and
  scans every commit reachable from that commit, for a push whose event does
  not name the commit it replaced.

### Changed

- The bundled `secrets` rules start from the rules built into Betterleaks. A
  commit now also stops on an AWS secret access key, a private key, a
  password, and tokens of services such as Slack, Stripe and npm. gateseal's
  own rules for an AWS access key ID alone and for the `ghp_`, `gho_`, `ghu_`,
  `ghs_` and `ghr_` GitHub tokens stay, and Betterleaks' built-in rule finds
  fine-grained `github_pat_` tokens. A new rule finds a base64 key that
  starts with `+` or `/`, which the built-in generic rule misses. The
  placeholder filter no longer drops a secret that starts with `true`, holds
  `false` or ends with `null`. A policy's Betterleaks or Gitleaks rule file
  can use an `extend` table with `useDefault` and `disabledRules`. Any other
  `extend` is still refused.
- Every failed result names at least one next step: a command to run or a
  plain fix. In `--json`, `next_steps` is never empty when `status` is
  `failed`, and text output and the `gateseal-check` hook print a `Next:`
  line.
- With `GITHUB_ACTIONS=true`, text output prints each warning as a
  `::warning` workflow command instead of a `Warning:` line, which GitHub
  shows as an annotation. This also applies to the overdue and redundant
  Version Exception warnings of `gateseal check`.
- A commit runs pre-commit, not the installed gateseal command. pre-commit
  builds the environment of each hook repository, and mise installs each
  release binary at its first use and checks its SHA-256. A hook that starts a
  release binary names its mise request in `.pre-commit-config.yaml`, so
  `.gateseal/mise.toml` is no longer written.
- `gateseal run` and `gateseal gate` start the pre-commit that `gateseal setup`
  installed, with the caller's environment. Without it they stop with
  `needs_setup`.
- `gateseal status` and `gateseal doctor` report the same four checks: the
  Lock, the pre-commit from setup, the commit launcher and mise. `status` uses
  no network and exits 0. `doctor` exits 3 when a check fails, and warns when
  `core.hooksPath` is set or mise's install at first use is off.
- The generated GitHub workflow runs `gateseal setup`, `gateseal check` and
  `gateseal gate`.
- A new push to a pull request cancels the older run of the generated GitHub
  workflow for that pull request. Runs for pushes, merge groups, manual starts
  and the schedule never cancel each other. A repository gets the new workflow
  when it moves to this release.
- A Tool Definition's `stages` is `["commit", "run", "ci"]` or `["ci"]`.
- gateseal runs on Python 3.11 and later, the floor of the pre-commit version
  it names. It needed Python 3.14.10 or a later 3.14 release before.
- `hygiene` is optional. A policy defines at least one capability of any name,
  and a Manifest selects at least one of them, such as `secrets` alone.
- `policy.toml` writes each tool once, as a table under its capability:
  `[capabilities.<capability>.tools.<tool>]` holds its hooks, rule file, `pin`,
  `reviewed` versions and `requires`, and `[capabilities.<capability>.choices]`
  gives each exposed choice its default. This is policy schema 5, and gateseal
  refuses a policy of an older schema with `unsupported_schema`.
- Any capability can expose `exclude`, except one that holds a tool with a
  history scan, so that a commit and the CI gate check the same files. The
  bundled policy still exposes it only for `hygiene`.
- The Lock pins gateseal by its repository, its version and the commit of its
  release tag, which `gateseal configure` reads with the user's Git. The
  generated workflow installs gateseal from that commit. This is Lock format 2,
  and every command refuses a Lock of another format with
  `unsupported_schema`.
- `gateseal upgrade` run by another gateseal release moves the Lock to that
  release, newer or older. It reads only the old Lock's ownership ledger: its
  format, its gateseal pin, the Manifest's SHA-256, the policy's digest and
  the files it lists. A listed file that the release never writes stops the
  move, and so does a bundled policy with other content under the same label.
- When `gateseal.lock` pins another gateseal release, the next step of
  `selected_compiler_required` runs that release with `uvx gateseal@VERSION`
  instead of asking you to install it. After a move to another release,
  `gateseal upgrade` asks each developer to run `uvx gateseal@VERSION setup`.
- The Lock no longer records the CPython and pre-commit that gateseal runs.
- A hook repository record in the Lock no longer has `tools`.

### Removed

- `gateseal activate` and `gateseal upgrade --activate`. A clone needs no
  preparation after `gateseal setup`.
- Hook Python, the `[components.python]` table of a policy. A Python hook runs
  on the Python that `gateseal setup` installed pre-commit with.
- `--compiler-wheel`, `--compiler-source` and `--compiler-sha256` of
  `gateseal configure` and `gateseal upgrade`, and the candidate compiler that
  an upgrade installed to render a compiler move.
- The Tool Definition fields that only the removed preparation read:
  `removed_prefixes`, a hook's `probe`, and `version` and `version_output` in
  `[executable]`. A definition that still sets one stops with `invalid_field`.
  A pre-commit repository no longer takes an `[executable]` table.

## [0.1.0] - 2026-11-11

The first release.

### Added

- `gateseal configure` writes the manifest, the lock and native configuration
  for the hygiene, Python and secrets capabilities, and with `--ci github` a
  GitHub Actions workflow.
- The lock pins the compiler wheel by its file URL on PyPI, a raw GitHub URL at
  a full commit, or a local path, with its SHA-256.
- `gateseal activate` prepares the pinned compiler, Python, pre-commit and tools
  for one worktree, and every later `git commit` runs only what it prepared.
- `gateseal run`, `gateseal gate`, `gateseal check`, `gateseal status` and
  `gateseal doctor` run the checks, verify the repository against its lock and
  name the next step, each with a `--json` result.
- `gateseal upgrade` moves a policy, a tool or the compiler to a reviewed
  target, or back, and records a Version Exception with a reason and a
  review-by date.
- `gateseal policy init`, `add`, `pin`, `lock` and `check` start and maintain a
  team policy in Git, reading commits and checksums from upstream releases.
- A bundled reference policy with file hygiene, Ruff and Betterleaks.
- One sealed store per machine that every repository shares for its Python
  interpreters and pre-commit hook environments.

[Unreleased]: https://github.com/karstenevers/gateseal/compare/v0.4.0rc1...HEAD
[0.4.0rc1]: https://github.com/karstenevers/gateseal/compare/v0.3.0...v0.4.0rc1
[0.3.0]: https://github.com/karstenevers/gateseal/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/karstenevers/gateseal/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/karstenevers/gateseal/releases/tag/v0.1.0
