# How gateseal works

A team policy gives repositories a reviewed set of checks. Each repository selects a release in `gateseal.toml`, its Manifest. The generated `gateseal.lock`, or Lock, records the selection and generated files. Each repository can move to a new policy release when it is ready.

For example, this Manifest fragment selects the bundled Python checks:

```toml
capabilities = ["hygiene", "python"]
```

After an edit, `gateseal configure` writes the Lock and the pre-commit configuration. If enabled, it also writes a GitHub Actions workflow or an Azure Pipelines file. See [Adjust a setup](adjust-a-setup.md).

```mermaid
flowchart LR
    accTitle: What gateseal keeps in Git and on your machine
    accDescr: gateseal configure turns gateseal.toml and a policy into gateseal.lock and generated files, which you commit. Each commit runs the hooks that the generated files pin. pre-commit and mise install them once per machine. uv, npm or pnpm installs a project tool's packages in each clone.
    policy["Policy<br/>bundled or from Git"]
    subgraph git["Committed to Git"]
        manifest["gateseal.toml<br/>your choices"]
        lock["gateseal.lock<br/>and generated files"]
    end
    subgraph machine["On your machine only"]
        tools["Hook environments, release binaries<br/>and each clone's project packages"]
    end
    policy --> configure(["gateseal configure"])
    manifest --> configure
    configure --> lock
    lock --> commit(["git commit"])
    commit -- "pre-commit, mise and uv install and run" --> tools
```

## How the policy, Manifest and Lock connect

The policy offers capabilities and choices. The Manifest selects one release of the policy by its Git tag and commit, and picks from the offer. `gateseal configure` reads both and writes the Lock and the generated files. You write the Manifest. gateseal writes the Lock.

These excerpts show only the lines that link the three files. See [Policy format](policy-format.md#example) and [Manifest and Lock](policy-contract.md#example) for the full examples. A word in a comment names one fact that the files share.

`policy.toml`, in the team's policy repository, tagged `team-2026.11`:

```toml
release = "team-2026.11"                      # release: label of this policy version

[capabilities.hygiene]
optional = ["check-yaml"]                     # skip: a repository may skip this

[capabilities.python.tools.ruff]
pin = "0.17.5"                                # pin: tool version to use

[capabilities.python.choices]
target_version = "py311"                      # default: a repository may change it
```

`gateseal.toml`, the Manifest, in the repository that adopts the policy:

```toml
[policy]
repository = "https://github.com/team/gateseal-policy.git"
commit = "3f2a9c1d5e7b4a60918c2d4e6f8a0b1c3d5e7f90"   # commit: exact policy version
tag = "team-2026.11"                          # tag: Git tag that names the commit

[choices.hygiene]
skip = ["check-yaml"]                         # skip: allowed by the policy

[choices.python]
target_version = "py312"                      # default: replaced by this value
```

`gateseal.lock`, the Lock, which `gateseal configure` writes:

```jsonc
{
  "policy": {
    "release": "team-2026.11",                           // release
    "commit": "3f2a9c1d5e7b4a60918c2d4e6f8a0b1c3d5e7f90", // commit
    "tag": "team-2026.11",                               // tag
    "digest": "sha256:acafb1dd…"
  },
  "choices": {
    "hygiene": { "skip": ["check-yaml"] },               // skip
    "python": { "target_version": "py312" }              // default, as replaced
  },
  "components": {
    "ruff": { "version": "0.17.5", "revision": "ef6cf06c…" }  // pin
  }
}
```

The Manifest may skip only the hooks that the policy lists as optional. The tag name does not have to equal the release label. gateseal checks that the tag points to the commit when you adopt the policy.

## What the checks trust

```mermaid
flowchart TD
    accTitle: How gateseal checks a commit
    accDescr: git commit starts pre-commit. pre-commit runs gateseal-check first, which compares the staged generated files with the staged Lock. If it passes, pre-commit runs each tool's hook. A Python hook runs in the environment that pre-commit built. A release binary starts through mise, which installs it at first use and checks its archive. A project tool starts through gateseal-uv-tool, which starts uv run in the tool's own environment. uv installs the packages that the repository's uv.lock pins and the pinned tool. A tool from npm starts through gateseal-npm-tool, which reads the pinned Node and the SHA-256 of the tool's lockfile from gateseal.lock. mise installs that Node at first use and checks its archive. npm installs the locked packages once into the user's cache folder, from the lockfile of the pinned policy.
    git["git commit"] -- "starts" --> precommit["pre-commit"]
    precommit -- "1. runs first" --> check["gateseal-check<br/>staged files against the staged Lock"]
    precommit -- "2. runs each Python hook" --> python["Python hooks, such as Ruff"]
    precommit -- "2. runs each binary hook" --> mise["mise exec"]
    mise -- "installs at first use,<br/>checks the archive, starts" --> binary["Release binaries,<br/>such as Betterleaks"]
    precommit -- "2. runs each project hook" --> uv["gateseal-uv-tool<br/>uv run in the tool's environment"]
    uv -- "installs the locked packages<br/>and the pinned tool, starts" --> project["Project tools,<br/>such as Pyright"]
    precommit -- "2. runs each npm hook" --> node["gateseal-npm-tool<br/>pinned Node from mise"]
    node -- "has mise install Node at first use, checks the archive;<br/>installs the locked packages once, starts" --> npmtool["Tools from npm,<br/>such as ESLint and Prettier"]
```

The first commit hook compares staged generated files with the staged Lock. When it fails, pre-commit runs no other hook. CI checks the Lock and the generated files against the pinned policy before it runs the hooks. Hook repositories use full Git commit IDs, so a moved tag cannot change the selected commit. mise checks release archives against their SHA-256 when it downloads them.

The Lock pins each tool's direct inputs. It does not freeze every transitive dependency:

- **Release binaries,** such as Betterleaks, must match the SHA-256 that the Lock records. A policy can also check the installed executable at each commit, as the bundled Betterleaks does. `gateseal run` and the CI gate do not check a cached executable again.
- **Tools from npm,** such as ESLint, install the packages of the lockfile that `policy.lock` names, each checked against its integrity hash. They run on a Node archive whose SHA-256 the Lock records.
- **Python hooks,** such as Ruff, Pyright, coverage.py, pytestmut, deptry, and uv's lockfile check and audit, install a PyPI package at a pinned version, without a locked wheel hash.
- **Tools that read the project,** such as Pyright, deptry, `tsc` and knip, read the packages that the repository's own lockfile pins. gateseal stops when `uv.lock` replaces a tool with a package of the same name and version from the project's own source. The Node install runs no install scripts. When the Manifest sets [`generate`](policy-contract.md#node), the install hook then runs that program from a package that the lockfile pins, on the policy's Node. An npm or pnpm setting can stop the push, but it cannot make the push pass with other packages than the lockfile pins. knip also runs the configuration files of the tools that it knows, such as `vitest.config.ts`.

Tools run with the permissions of the user who starts them. You must trust Git, pre-commit, mise, uv, the host, and the policy's authors.

A local user can bypass hooks with `git commit --no-verify`. A repository administrator can require the CI check before merging. See [the CI gate](ci-gate.md) for event scopes, and [GitHub Actions](github-ci.md) or [Azure Pipelines](azure-pipelines.md) for the setup and private policy access.

## Costs

A team policy needs a policy repository, and each repository keeps a Manifest and a Lock. The bundled policy needs no policy repository. The first use of a hook needs network access to install dependencies. A private policy needs Git read access when gateseal fetches it. See [Adopt a team policy](adopt-a-team-policy.md). [Why gateseal](why-gateseal.md) compares gateseal with plain pre-commit and other options.
