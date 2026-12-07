# Upgrade and roll back

Use `gateseal upgrade` to change a policy release, a reviewed tool version, or the gateseal release. Run it from the repository root.

To adopt a new tag of the same team policy, replace the example tag. Run:

```sh
gateseal upgrade --policy-tag team-2026.12
```

To adopt the newest release without naming its tag, run:

```sh
gateseal upgrade --newest-policy
```

gateseal reads the tags of the policy repository. It selects the tag with the same name as the current tag and the highest version, such as `team-2027.01` after `team-2026.12`. It compares the versions number by number. Tags with another name, or with text after the version, are not releases of that series. When the repository is on the newest release, the command changes nothing. A current tag without a version, such as `stable`, has no newer release, and the command says so.

To select another version that the policy reviewed, record a reason and review date. This example assumes the policy offers Betterleaks 1.8.0:

```sh
gateseal upgrade betterleaks=1.8.0 \
  --reason 'Needed for the test fixtures' --review-by 2026-12-15
```

To return to the policy's pinned version, supply its exact version. A bare component follows the pin unless the selected version is newer and still reviewed.

To move gateseal itself, run `gateseal upgrade` using the target release. A bundled policy change can require `--policy bundled`. Change tool versions afterwards.

Review the changed Manifest (`gateseal.toml`), Lock (`gateseal.lock`), and generated files, such as the CI file. Stage the files. Commit them together. A later commit builds any newly selected hook environments. If the release needs a newer pre-commit, each developer updates pre-commit or runs setup for that release. Setup keeps the newer pre-commit, so a developer's repositories on older releases still work. The commands of gateseal 0.3.0 and older, such as `gateseal run`, accept only their own pre-commit, so move those repositories too.

## Upgrade gateseal and a team policy together

Each repository upgrades on its own, because its Lock pins its own gateseal release and policy tag. When a new gateseal reads a new policy layout, the policy repository keeps its old tag for repositories on the old gateseal, and adds a tag in the new layout. One command with the new gateseal moves a repository to both:

```sh
gateseal upgrade --policy-tag team-2027.01
```

## Follow policy releases automatically

On GitHub Actions, a workflow can open a pull request for each new policy release. You review and merge it. Add this key to `[ci]` in `gateseal.toml`:

```toml
[ci]
provider = "github"
default_branch = "main"
follow_policy = true
```

Run `gateseal configure`. Commit the changed files, including `.github/workflows/gateseal-upgrade.yml`.

The workflow needs a token of its own. GitHub starts no workflow for a pull request that the job's default token opens, so the gate would not check it. Add an Actions secret named `GATESEAL_UPGRADE_TOKEN`. Use a fine-grained personal access token with read and write access to the repository's contents and pull requests.

The workflow runs each day, and you can start it by hand:

- **A newer release exists.** The job runs `gateseal upgrade --newest-policy`, commits the changed files on the branch `gateseal/upgrade/main`, named after the branch the job runs on, and opens a pull request named for the release, such as `Upgrade policy to team-2027.01`. The gate runs on it.
- **A pull request is already open.** The job replaces its commit and updates its title. gateseal owns the branch, so do not add commits to it.
- **The repository is on the newest release.** The job changes nothing.
- **The upgrade fails.** The job fails, and its log shows the message and the next step. For example, a release that needs a newer gateseal names that gateseal.

To skip a release, leave its pull request open. A [private policy](github-ci.md#private-policy-access) uses the same `GATESEAL_POLICY_TOKEN` as the gate.

## Recover from an interrupted upgrade

If the Manifest still matches the old Lock, retry the upgrade. If a policy or tool upgrade wrote the Manifest but not the Lock, run `gateseal configure` to finish it. If a gateseal release change stopped after writing the Manifest, save any changes you need. Restore the Manifest and affected generated files to their pre-upgrade contents. Then retry.

To roll back a committed upgrade, revert its commit. To select another policy source, see [Adopt a team policy](adopt-a-team-policy.md). Run `gateseal upgrade --help` for all options and see [Commands and results](commands-and-results.md) for exit codes.

## Upgrade errors

| Code | What to check |
| --- | --- |
| `incompatible_exception`, `unknown_version`, `invalid_exception` | Check the target policy and the named exception. |
| `bundled_policy_moves` | Review the bundled policy change. Add `--policy bundled` to accept it. |
| `ownership_conflict`, `manifest_edit_unsupported`, `lock_mismatch` | Review the named files and the proposed edits. |
| `upstream_tag_missing`, `upstream_unavailable` | Check the release tag and Git access. |
| `missing_token`, `pull_request_failed` | Check the `GATESEAL_UPGRADE_TOKEN` secret and its access. See [Follow policy releases automatically](#follow-policy-releases-automatically). |
| `unsupported_schema` | Follow the reported step. For a team policy in an older layout, add `--policy-tag` with a tag in the new layout. |
