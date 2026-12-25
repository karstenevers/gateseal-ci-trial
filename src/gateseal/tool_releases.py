"""Find newer releases of a policy's tools: gateseal policy outdated.

The newest release of a tool is the highest major.minor.patch version that its
upstream lists, so a pre-release never counts. A tool is behind when that
release is newer than every version the policy reviews, whatever its pin is.
"""

import textwrap
from collections.abc import Mapping
from dataclasses import dataclass, replace
from pathlib import Path

from gateseal import authoring, pull_requests
from gateseal.ci_providers.model import Follower, PullRequest
from gateseal.diagnostics import GatesealError, Note, Result, redact
from gateseal.policy import review_policy
from gateseal.tools.model import Catalog, MissingUpstream, Source, Upstream
from gateseal.validation import STABLE, version_key
from gateseal.worktree import locate_worktree

BRANCH = "gateseal/tools/"
"""The start of the branch that gateseal owns for the releases of each base branch."""


@dataclass(frozen=True)
class NewestRelease:
    """A tool's newest release, beside its pin and its newest Reviewed Version."""

    tool: str
    pin: str
    reviewed: str
    version: str
    notes_url: str

    @property
    def behind(self) -> bool:
        return version_key(self.version) > version_key(self.reviewed)

    @property
    def message(self) -> str:
        return f"{self.tool}: pin {self.pin}, newest {self.version}, {self.notes_url}"

    def entry(self) -> dict[str, object]:
        return {
            "severity": "info",
            "category": "release",
            "target": self.tool,
            "state": "behind" if self.behind else "current",
            "pin": self.pin,
            "newest": self.version,
            "release_notes": self.notes_url,
            "message": self.message,
        }


Refused = list[tuple[NewestRelease, GatesealError]]
"""The releases that gateseal policy add refused, each with its refusal."""


def outdated(root: Path) -> Result:
    """Report each tool's newest release, and write nothing."""
    return _report(_newest_releases(root))


def _newest_releases(root: Path) -> list[NewestRelease]:
    review = review_policy(authoring.Snapshot(root).read)
    with authoring.open_upstream("gateseal policy outdated") as upstream:
        return [
            _newest(tool, review.definitions[tool].source, catalog, upstream)
            for tool, catalog in review.catalogs.items()
        ]


def _newest(
    tool: str, source: Source, catalog: Catalog, upstream: Upstream
) -> NewestRelease:
    stable = [v for v in source.released(upstream) if STABLE.fullmatch(v)]
    if not stable:
        raise MissingUpstream(
            "upstream_release_missing",
            f"Upstream lists no stable release of {tool}.",
            tool,
            catalog.pin,
        )
    version = max(stable, key=version_key)
    reviewed = max(catalog.requires, key=version_key)
    return NewestRelease(
        tool, catalog.pin, reviewed, version, source.release_notes_url(version)
    )


def _report(releases: list[NewestRelease]) -> Result:
    behind = [release for release in releases if release.behind]
    entries = tuple(release.entry() for release in releases)
    if not behind:
        return Result(
            "policy outdated",
            "current",
            "Every tool is current. No tool has a newer stable release than the "
            "policy reviews.",
            entries=entries,
        )
    first = behind[0]
    return Result(
        "policy outdated",
        "outdated",
        "Tools with a newer release than the policy reviews: "
        f"{len(behind)} of {len(releases)}.",
        next_steps=(
            "Read the release notes. To review a release, run gateseal policy add "
            f"in the policy directory, such as gateseal policy add {first.tool} "
            f"{first.version}.",
        ),
        details="\n".join(release.message for release in behind),
        entries=entries,
    )


def offer(root: Path, follower: Follower, environment: Mapping[str, str]) -> Result:
    """Review each newer release, and offer the files as one pull request.

    Every pin stays. A release that gateseal policy add refuses stays out, and
    the pull request gives the reason. The job fails when none is left. The
    job can push, so gateseal policy add runs no code of a release in it.
    """
    # A job that cannot open the pull request fails before it reads upstream.
    access = follower.access(environment)
    worktree = locate_worktree(root)
    releases = _newest_releases(root)
    added: list[NewestRelease] = []
    refused: Refused = []
    changed: set[str] = set()
    for release in releases:
        if not release.behind:
            continue
        try:
            review = authoring.add(root, release.tool, release.version, run_code=False)
            changed.update(review.changed)
            added.append(release)
        except GatesealError as exc:
            refused.append((release, exc))
    result = _report(releases)
    if not added:
        if refused:
            raise _nothing_added(refused)
        return result
    title = f"Review {len(added)} new tool releases"
    if len(added) == 1:
        title = f"Review {added[0].tool} {added[0].version}"
    body = _body(added, refused)
    change = PullRequest(BRANCH + access.base, access.base, title, body)
    folder = root.relative_to(worktree.root)
    files = [(folder / name).as_posix() for name in sorted(changed)]
    url = pull_requests.deliver(worktree, follower, access, change, files, environment)
    return replace(
        result,
        message=f"Added the new tool releases in pull request {url}.",
        changed=tuple(sorted(changed)),
        next_steps=("Read the release notes, then merge the pull request.",),
        notes=tuple(
            Note("warning", exc.code, f"{r.tool} {r.version} was not added: {exc}")
            for r, exc in refused
        ),
    )


def _nothing_added(refused: Refused) -> GatesealError:
    """Return the first refusal's failure, whose details hold every refusal."""
    lines = [f"{r.tool} {r.version}: {exc} Next: {exc.next_step}" for r, exc in refused]
    first = refused[0][1]
    return GatesealError(
        first.code,
        "No new tool release could be added.",
        first.exit_code,
        first.next_step,
        "\n".join(lines),
    )


def _body(added: list[NewestRelease], refused: Refused) -> str:
    """Return the pull request's Markdown text.

    A refusal is a code block, so it keeps the lines of npm's output, and the
    @scope of a package in it mentions no one.
    """
    table = [
        "| Tool | Newest reviewed version | New version | Release notes |",
        "| --- | --- | --- | --- |",
        *(
            f"| {r.tool} | {r.reviewed} | {r.version} | [{r.version}]({r.notes_url}) |"
            for r in added
        ),
    ]
    sections = ["\n".join(table)]
    if refused:
        sections.append("Not added:")
    for release, exc in refused:
        block = textwrap.indent(f"```text\n{redact(str(exc))}\n```", "  ")
        sections.append(f"- {release.tool} {release.version}\n\n{block}")
    sections.append(
        "gateseal opened this pull request from a scheduled job. It adds each new "
        "version to the reviewed versions and changes no pin. Read the release "
        "notes, then merge it. To make a version the default, run `gateseal policy "
        "pin`. gateseal owns this branch, and each run replaces its commit."
    )
    return "\n\n".join(sections)
