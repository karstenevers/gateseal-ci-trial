# gateseal policy

This directory is a gateseal policy, started from the recommended policy.
Repositories adopt one release of it, a tag of this repository, and their
commits run the checks it describes. gateseal reads only `policy.toml`, the
files it names under `rules/`, the definitions of the tools it adds under
`tools/`, `policy.lock`, and the npm lockfiles under `locks/` that
`policy.lock` names. It ignores this README and every other file.

## What the rules stop

| Rules | The mistake they stop |
| --- | --- |
| [Hygiene](policy.toml) | A private key, a large file, a broken symlink, mixed line endings, a script that cannot run, or JSON, YAML or TOML that does not parse. |
| [Ruff](rules/ruff.toml): ignore comments | Silencing a check with an ignore comment that names no rule, or keeping one that silences nothing. |
| Ruff: exceptions | Hiding an error: a handler that catches everything or drops the error. |
| Ruff: leftovers | Leaving work half done: commented-out code, a debugger call, a `print`, a TODO mark, an unused argument or an empty placeholder. |
| Ruff: tests | Weakening a test: a skip mark without a condition, or an expected-failure mark. |
| Ruff: size | Letting code grow: a function that is too complex, takes too many arguments or holds too many statements. |
| Ruff: docstrings | A docstring that says nothing: an empty one, or one that misses an argument. No docstring is required. |
| Ruff: common mistakes | An unchecked subprocess, a naive date, a shadowed builtin, a reach into a private member, `Any` in a signature, or an import inside a function. |
| [Pyright](rules/pyright.toml) | Dodging the types: a parameter without a type, a value of unknown type, a `# type: ignore`, an ignore comment that silences nothing, or an import cycle. Tests have exceptions. |
| [`tsc-strict`](tools/tsc-strict.toml) | Turning type checks off in `tsconfig.json`, such as `"strict": false`. |
| [Betterleaks](rules/betterleaks.toml) | A committed secret, such as a cloud key or a service token. |

Three hygiene checks act only on a commit in progress, as their project built
them: `check-merge-conflict` during a merge or rebase, and
`check-added-large-files` and `destroyed-symlinks` on staged changes. On a
clean checkout, as in CI, they find nothing. `check-case-conflict` also reads
the staged additions in excluded paths.

## Edit

- `policy.toml` holds a table for each tool, under its capability, with the
  hooks it runs, its reviewed versions and its pin. Each capability's
  `choices` gives the choices a repository may make and their defaults. Set
  `release` to a label of your own for each release.
- `tools/<name>.toml` defines a tool that gateseal does not ship, of a kind it
  implements. A tool named like one gateseal ships always runs gateseal's
  definition. To change the strict flags of `tsc`, edit `args` in
  [tsc-strict.toml](tools/tsc-strict.toml).
- `node` at the top of `policy.toml` pins the Node that every tool from npm
  runs on. The `typescript` capability runs ESLint and then Prettier on it.
  The `typescript-types` capability runs `tsc-strict` on it in the
  repository's own npm or pnpm project, whose lockfile pins the packages that
  tsc reads. The
  `typescript-unused` capability runs knip there too. The
  `typescript-vitest`, `typescript-jest` and `typescript-mutation`
  capabilities run Vitest, Jest and StrykerJS in that project the same way.
  The `typescript-typed-lint` capability runs ESLint there with the rules
  that need type information. Each tool's `packages` table pins the npm
  packages that it installs beside itself, such as the parser that the
  ESLint rules name.
- `rules/ruff.toml`, `rules/pyright.toml` and `rules/betterleaks.toml` are
  the Ruff configuration, the Pyright configuration and the Betterleaks rules
  that configure copies into each repository. Pyright reads the paths in its
  file relative to `.gateseal/`, where configure writes it. Its `venvPath`
  and `venv` name `environments/pyright`, the environment in which the
  Pyright hook runs.
  The Betterleaks rules start from the rules built into Betterleaks, and
  `disabledRules` turns some of them off.
- `rules/crap.toml` holds only `limit`, the highest CRAP score that a
  function may have. configure copies it to `.gateseal/crap.toml`, which the
  CRAP hook reads. `rules/crap-typescript.toml` holds the limit of the CRAP
  hook for TypeScript in the same way.
- `rules/eslint.toml` holds the ESLint rules: the files to check, the parser
  and plugins by package, the presets whose rules apply first, and each
  rule's severity, which wins over the presets. It holds only `files`,
  `parser`, `plugins`, `presets` and `rules`, and names only packages that the
  `packages` of `eslint` pin. Configure writes it as `.gateseal/eslint.json`.
- `rules/eslint-typed.toml` holds the ESLint rules that need type
  information, in the same format, for `eslint-typed`. Configure writes it as
  `.gateseal/eslint-typed.json`.
- `rules/prettier.toml` holds the Prettier options that configure copies
  into each repository.
- `rules/uv-audit.toml` lists the advisories that the audit ignores, under
  `[audit]` as `ignore`. Give each one's reason in a comment. configure copies
  it to `.gateseal/uv-audit.toml`, and uv reads only this file, so a
  repository cannot ignore an advisory.
- `rules/osv-scanner.toml` lists the advisories that the audit of
  `package-lock.json` ignores, each as an `[[IgnoredVulns]]` table with `id`
  and `reason`. configure copies it to `.gateseal/osv-scanner.toml`, and
  OSV-Scanner reads only this file.
- `rules/knip.toml` holds knip's settings, as keys of knip's configuration.
  configure copies it to `.gateseal/knip.toml`. knip reads no settings of
  the repository.
- `gateseal policy add <tool> <version>` reviews a new version, and
  `gateseal policy pin <tool> <version>` makes a reviewed version the pin.
  Both edit only their own lines of `policy.toml` and keep its comments.

## Generate

- `gateseal policy lock` writes `policy.lock` and `locks/`. It reads each
  reviewed version's commit from its release tag and each archive's SHA-256
  from the release's checksum file, and downloads each new archive to check
  it. It runs npm on the policy's Node to write each npm tool's lockfile to
  `locks/<tool>-<version>.package-lock.json`: every package that npm
  installs, with its integrity hash. `policy.lock` records the SHA-256 of
  each lockfile. `gateseal policy add` writes both the same way. Run lock
  after you add or remove a reviewed version by hand, and never edit
  `policy.lock` or `locks/` by hand. A repository that adopts the policy
  commits no npm lockfile: its Lock records the SHA-256 of each one, and the
  first commit with a tool from npm reads the lockfile from the policy.
- `gateseal policy check` proves offline that `policy.lock` agrees with
  `policy.toml` and the lockfiles. Run it before you commit. Configure and
  check refuse a policy that fails it.

`gateseal policy lock` never changes a fact that `policy.lock` already
records. When upstream changes one, such as a tag that moved, it stops and
names both values. To accept the new value, delete `policy.lock`, run
`gateseal policy lock`, and review every change in the diff of
`policy.lock`.

## Release

Commit the policy, then tag the commit. Repositories adopt it with
`gateseal configure --policy <repository URL> --policy-path <this directory>
--policy-tag <tag>`.
