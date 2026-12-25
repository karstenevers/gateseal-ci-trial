# gateseal vision

gateseal gives teams a reviewed standard for repository checks. A versioned policy records tool versions, rules, binary checksums, and CI settings. Each repository selects a policy and commits the generated configuration.

For example, an owner can select the bundled file hygiene checks:

```sh
gateseal configure --capability hygiene --ci github
```

See [Configure a repository](docs/configure-a-repository.md) for the complete steps.

## Principles

- A policy defines the shared checks and reviewed versions.
- A repository selects its checks in `gateseal.toml`, the Manifest.
- `gateseal.lock`, the Lock, records the selected inputs and generated files.
- The commit hook and CI check generated files against the Lock.
- pre-commit runs hooks, mise installs selected release binaries, uv runs selected tools in the repository's project, and CI runs the gate.
- The Lock pins direct inputs; it does not freeze every transitive dependency.

The bundled policy includes hygiene, Ruff, Pyright, Python tests with coverage, CRAP scores and mutation tests, Python dependency checks with a lockfile check, deptry and a vulnerability audit, and Betterleaks. GitHub Actions and Azure Pipelines are supported. A scheduled job [opens a pull request for each new policy release](docs/upgrade.md#follow-policy-releases-automatically), and another [for new tool releases](docs/author-a-policy.md#keep-tool-versions-current). The same for new gateseal releases, and the CI gate on Windows are planned. See [How gateseal works](docs/architecture.md) for costs and limits.
