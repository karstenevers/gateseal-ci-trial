import argparse
import contextlib
import os
import sys
from collections.abc import Generator, Mapping
from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import Any, NoReturn, cast

from gateseal import (
    __version__,
    authoring,
    checks,
    ci,
    fetch,
    health,
    lock,
    setup,
    tool_releases,
    upgrade,
)
from gateseal.ci_providers import PROVIDERS, Provider
from gateseal.diagnostics import Annotation, GatesealError, Note, Result, redact
from gateseal.environments import JOB_HOME, job_environment
from gateseal.paths import resolved
from gateseal.worktree import (
    Worktree,
    locate_worktree,
    operation_lock,
    preparation_directory,
)

POLICY = {
    "init": authoring.init,
    "lock": authoring.lock,
    "check": authoring.check,
    "outdated": tool_releases.outdated,
}
"""The gateseal policy actions, which work on a policy directory, not a worktree."""

REVIEW = {
    "add": authoring.add,
    "pin": authoring.pin,
}
"""The gateseal policy actions that also name a component and an exact version."""


class InvalidInvocation(GatesealError):
    def __init__(self, command: str | None, message: str) -> None:
        program = " ".join(filter(None, ("gateseal", command)))
        super().__init__(
            "invalid_invocation", f"{message}. Run {program} --help for examples."
        )
        self.command = command


class Parser(argparse.ArgumentParser):
    def __init__(self, *args: Any, command: str | None = None, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.command = command
        """The command this parser reads, such as run or policy lock, or None."""

    def error(self, message: str) -> NoReturn:
        raise InvalidInvocation(self.command, message)


def _options(
    parser: argparse.ArgumentParser, defaults: bool = False, repo: bool = True
) -> None:
    default = None if defaults else argparse.SUPPRESS
    if repo:
        parser.add_argument("--repo", default=default, help="Consumer repository path")
    parser.add_argument(
        "--json",
        action="store_true",
        default=False if defaults else argparse.SUPPRESS,
        help="Emit one schema-1 JSON result",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        default=False if defaults else argparse.SUPPRESS,
        help="Show complete redacted child diagnostics",
    )


def _parser() -> Parser:
    parser = Parser(
        prog="gateseal",
        description="Compile reviewed repository checks and run them.",
        epilog="Examples: gateseal status; gateseal configure --help; "
        "gateseal check --json",
    )
    _options(parser, True)
    parser.add_argument("--version", action="version", version=__version__)
    commands = parser.add_subparsers(dest="command")
    examples = {
        "configure": (
            "gateseal configure --capability hygiene --capability secrets; "
            "gateseal configure --capability python --ci github"
        ),
        "check": "gateseal check --json",
        "upgrade": (
            "gateseal upgrade --policy-tag v2026.12; gateseal upgrade "
            "--newest-policy; gateseal upgrade betterleaks=1.8.0 --reason "
            "'Upstream issue 123' --review-by 2026-12-31; gateseal upgrade "
            "betterleaks; gateseal upgrade, run by a newer gateseal"
        ),
        "run": "gateseal run; gateseal --repo '/work/team repo' run --json",
        "fetch": "gateseal fetch; gateseal fetch --json",
        "gate": "gateseal gate; gateseal gate --base BASE_SHA --head HEAD_SHA; "
        "gateseal gate --merge MERGE_SHA; gateseal gate --after AFTER_SHA; "
        "gateseal gate --before BEFORE_SHA --after AFTER_SHA --json",
        "status": "gateseal status --json; gateseal status --verbose",
    }
    for command, example in examples.items():
        child = commands.add_parser(
            command, command=command, epilog="Examples: " + example
        )
        _options(child)
        if command == "configure":
            child.add_argument("--capability", action="append")
            child.add_argument(
                "--policy", help="bundled, or a Git policy repository URL"
            )
            child.add_argument("--policy-commit", help="Full commit ID of a Git policy")
            child.add_argument("--policy-path", help="Policy directory, default .")
            child.add_argument("--policy-tag", help="Tag that must name the commit")
            child.add_argument(
                "--ci", choices=sorted(PROVIDERS), help="Write the CI provider's file"
            )
        elif command == "gate":
            child.description = (
                "Run the ci stage's checks and history scans. Without revision "
                "flags, a GitHub Actions or Azure Pipelines job checks the "
                "commits of its event, and any other run checks every file."
            )
            for flag, about in GATE_SCOPES.items():
                child.add_argument(flag, help=about)
        elif command == "upgrade":
            child.add_argument(
                "components",
                nargs="*",
                metavar="COMPONENT[=VERSION]",
                help="Component to move to the policy's pin, or to VERSION",
            )
            child.add_argument(
                "--policy", help="bundled, or the Git policy repository to adopt"
            )
            child.add_argument("--policy-commit", help="Commit the tag must name")
            child.add_argument("--policy-path", help="Policy directory")
            child.add_argument("--policy-tag", help="Release tag to adopt")
            child.add_argument(
                "--newest-policy",
                action="store_true",
                help="Adopt the newest release tag of the selected Git policy",
            )
            child.add_argument(
                "--pull-request",
                action="store_true",
                help="With --newest-policy in a CI job, offer the changed files "
                "as a pull request",
            )
            child.add_argument("--reason", help="Why a Version Exception is needed")
            child.add_argument(
                "--review-by",
                type=date.fromisoformat,
                help="Date to review a Version Exception, such as 2026-12-31",
            )
    policy = commands.add_parser(
        "policy",
        command="policy",
        help="Start a team policy, find newer tool versions, review and pin them, "
        "lock and check it",
        epilog="Examples: gateseal policy init team-policy/policy; "
        "gateseal policy outdated; "
        "gateseal policy add betterleaks 1.11.0; gateseal policy pin betterleaks "
        "1.11.0; gateseal policy lock; gateseal policy check --json",
    )
    _policy_actions(policy)
    return parser


def _policy_actions(policy: argparse.ArgumentParser) -> None:
    actions = policy.add_subparsers(dest="action", required=True)
    for action in (*POLICY, *REVIEW):
        child = actions.add_parser(action, command=f"policy {action}")
        _options(child, repo=False)
        if action in REVIEW:
            child.add_argument("tool", help="Component, such as betterleaks")
            child.add_argument("version", help="Exact version, such as 1.11.0")
        if action == "outdated":
            child.description = (
                "Report the pin and the newest stable release of each tool, and "
                "which tools have a newer release than the policy reviews."
            )
            child.add_argument(
                "--pull-request",
                action="store_true",
                help="In a CI job, add each newer release to the reviewed versions "
                "and offer the changed files as a pull request",
            )
        if action == "init":
            child.add_argument("directory", help="New or empty policy directory")
        else:
            child.add_argument(
                "directory", nargs="?", default=".", help="Policy directory, default ."
            )


GATE_SCOPES = {
    "--base": "Base commit of a pull request or merge group",
    "--head": "Head commit of a pull request or merge group",
    "--merge": "Merge commit of a pull request, whose first parent is the base",
    "--before": "Commit a push replaced, when the event names it",
    "--after": "Commit a push left its ref at",
}
"""gate's revision flags, in groups: --base and --head, or --merge, or --after
with the --before that the event names. In a CI job, no flag reads the
event."""


def _name(arguments: argparse.Namespace) -> str | None:
    """Name the command that the parser chose, such as policy lock, if any."""
    command = cast(str | None, arguments.command)
    action = cast(str | None, getattr(arguments, "action", None))
    return f"{command} {action}" if action else command


def _operation(arguments: argparse.Namespace, provider: Provider | None) -> Result:
    command = cast(str | None, arguments.command) or "status"
    if command == "policy":
        return _policy(arguments, provider)
    requested = Path(cast(str | None, arguments.repo) or ".").absolute()
    worktree = locate_worktree(requested)
    if command == "status":
        return health.status(worktree)
    if command == "configure":
        result = _configure(worktree, arguments)
    elif command == "upgrade":
        result = _upgrade(worktree, arguments, provider)
    else:
        result = _locked(command, worktree, arguments, provider)
    if command == "check" or provider is not None or result.exit_code > 1:
        return result
    return _set_up(worktree, result)


def _set_up(worktree: Worktree, result: Result) -> Result:
    """Set up a clone with a Lock for its commits, once its command has a result.

    A CI job never commits, so it needs no launcher. A command that stops, or
    whose result is worse than checks that found something, leaves the clone
    and the machine for the next one, which then says what it changed. The
    command's work is done, so a failed set-up only warns.
    """
    try:
        try:
            changed, notes = setup.set_up(worktree)
        except OSError as exc:
            raise GatesealError("filesystem_error", str(exc)) from exc
    except GatesealError as exc:
        warning = Note("warning", exc.code, str(exc))
        step = (exc.next_step,) if exc.next_step else ()
        return replace(
            result, notes=(*result.notes, warning), next_steps=result.next_steps + step
        )
    return replace(
        result, changed=(*result.changed, *changed), notes=(*result.notes, *notes)
    )


def _configure(worktree: Worktree, arguments: argparse.Namespace) -> Result:
    with operation_lock(preparation_directory(worktree)):
        changed, notes = lock.configure(
            worktree.root,
            worktree.git,
            worktree.preparation,
            arguments.capability,
            lock.PolicyRequest(
                arguments.policy,
                arguments.policy_commit,
                arguments.policy_path,
                arguments.policy_tag,
            ),
            arguments.ci,
        )
    return Result(
        "configure",
        "configured",
        "Tracked policy is configured.",
        changed=changed,
        next_steps=lock.review_steps(notes),
        notes=notes,
    )


def _locked(
    command: str,
    worktree: Worktree,
    arguments: argparse.Namespace,
    provider: Provider | None,
) -> Result:
    """Run a command that needs a Lock that agrees with the tracked files.

    The gate reads its event before the policy, so an unsupported event fails
    first.
    """
    revisions = _revisions(arguments, provider) if command == "gate" else None
    locked = health.load(worktree)
    if command == "check":
        notes = lock.describe(locked)
        return Result(
            command,
            "consistent",
            "Manifest, lock, and native policy agree.",
            next_steps=lock.review_steps(notes),
            notes=notes,
        )
    if command == "run":
        return checks.run(locked)
    if command == "fetch":
        return fetch.run(locked)
    scope = ci.plan(worktree, revisions, checks.shared_inputs(locked))
    return checks.gate(worktree, locked, scope, provider is not None)


def _policy(arguments: argparse.Namespace, provider: Provider | None) -> Result:
    action = cast(str, arguments.action)
    directory = resolved(cast(str, arguments.directory))
    if action in REVIEW:
        return REVIEW[action](
            directory, cast(str, arguments.tool), cast(str, arguments.version)
        )
    if action == "outdated" and arguments.pull_request:
        if provider is None:
            raise GatesealError(
                "invalid_invocation",
                "--pull-request offers new tool releases from a CI job, so it needs "
                f"a job of {' or '.join(PROVIDERS)}.",
            )
        return tool_releases.offer(directory, provider.follower, os.environ)
    return POLICY[action](directory)


def _upgrade(
    worktree: Worktree, arguments: argparse.Namespace, provider: Provider | None
) -> Result:
    """Upgrade the tracked files, and with --pull-request offer them as one."""
    follower = provider.follower if provider and arguments.pull_request else None
    if arguments.pull_request and (follower is None or not arguments.newest_policy):
        raise GatesealError(
            "invalid_invocation",
            "--pull-request offers the newest policy release from a CI job, so it "
            f"needs --newest-policy and a job of {' or '.join(PROVIDERS)}.",
        )
    # A job that cannot open the pull request fails before a release needs one.
    offer = None if follower is None else (follower, follower.access(os.environ))
    policy = lock.PolicyRequest(
        arguments.policy,
        arguments.policy_commit,
        arguments.policy_path,
        arguments.policy_tag,
    )
    result = upgrade.run(
        worktree,
        upgrade.Request(
            None if policy == lock.PolicyRequest() else policy,
            upgrade.components(cast(list[str], arguments.components)),
            arguments.reason,
            arguments.review_by,
            arguments.newest_policy,
        ),
    )
    if offer is None:
        return result
    return upgrade.offer(worktree, *offer, result, os.environ)


def _revisions(
    arguments: argparse.Namespace, provider: Provider | None
) -> ci.Revisions:
    """Return the commits that the flags name, or in a CI job without flags,
    the commits of the job's event."""
    named = _named_revisions(cast(dict[str, str | None], vars(arguments)))
    if named is None and provider is not None:
        return provider.revisions(os.environ)
    return named


def _named_revisions(given: dict[str, str | None]) -> ci.Revisions:
    """Return at most one complete group of revision flags, or None for none."""
    base, head, merge = given["base"], given["head"], given["merge"]
    before, after = given["before"], given["after"]
    groups = [(base, head), (merge,), (before, after)]
    named = [group for group in groups if any(flag is not None for flag in group)]
    halved = (base is None) != (head is None) or (before is not None and after is None)
    if len(named) > 1 or halved:
        raise GatesealError(
            "invalid_invocation",
            "Pass --base with --head, or --merge, or --after with the --before "
            "that the event names, or none of them: a CI job then checks the "
            "commits of its event, and any other run checks every file.",
        )
    # pytestmut: off[bool.and_or] -- the check above sets both or neither
    if base is not None and head is not None:
        return ci.Change(base, head)
    # pytestmut: on
    if merge is not None:
        return ci.Merge(merge)
    if after is not None:
        return ci.Push(before, after)
    return None


def _provider(environment: Mapping[str, str]) -> Provider | None:
    """Return the CI provider that runs this process, if one does."""
    for provider in PROVIDERS.values():
        variable, value = provider.running
        if environment.get(variable) == value:
            return provider
    return None


@contextlib.contextmanager
def _job_environment(provider: Provider | None) -> Generator[None]:
    """Run the block in the CI job's own environment, if the job's preparation
    made the job's home, and restore the environment after it.

    pre-commit, its hooks, uv, mise and Git that gateseal starts then get the
    job's home, as the preparation's own commands do. A job of the team's own
    that made no such home keeps its environment.
    """
    temporary = None if provider is None else os.environ.get(provider.temporary)
    if not temporary or not (Path(temporary) / JOB_HOME).is_dir():
        yield
        return
    saved = dict(os.environ)
    os.environ.clear()
    os.environ.update(job_environment(saved, temporary))
    try:
        yield
    finally:
        os.environ.clear()
        os.environ.update(saved)


def _output(
    result: Result, as_json: bool, verbose: bool, provider: Provider | None
) -> str:
    """Return what main prints: in CI, the full output with the provider's
    commands, and for a failed text result the line that publishes its summary.

    A summary that cannot be written leaves the result's exit code as it is.
    """
    if provider is None:
        return result.render(as_json, verbose)
    shown = result.render(as_json, True, ci=provider)
    if as_json or not result.exit_code:
        return shown
    try:
        published = provider.publish_summary(result.summary(), os.environ)
    except OSError as exc:
        message = f"gateseal could not write the run summary: {redact(str(exc))}"
        published = provider.annotation(Annotation("warning", message))
    return "\n".join(filter(None, (shown, published)))


def main(argv: list[str] | None = None) -> int:
    raw = sys.argv[1:] if argv is None else argv
    command: str | None = None
    as_json = "--json" in raw
    # pytestmut: off[cmp.membership] -- a Result of a parse error has no details
    full = "--verbose" in raw
    # pytestmut: on
    provider = _provider(os.environ)
    try:
        try:
            arguments, unknown = _parser().parse_known_args(raw)
            if unknown:
                raise InvalidInvocation(
                    _name(arguments), "unrecognized arguments: " + " ".join(unknown)
                )
            as_json, full = bool(arguments.json), bool(arguments.verbose)
            command = _name(arguments) or "status"
            with _job_environment(provider):
                result = _operation(arguments, provider)
        except OSError as exc:
            raise GatesealError("filesystem_error", str(exc), 4) from exc
        except KeyboardInterrupt:
            raise GatesealError(
                "interrupted", "Operation interrupted. Retry the same command.", 4
            ) from None
    except GatesealError as exc:
        result = Result(
            exc.command if isinstance(exc, InvalidInvocation) else command,
            exc.code,
            str(exc),
            exc.exit_code,
            next_steps=(exc.next_step,) if exc.next_step else (),
            details=exc.details,
        )
    # Windows gives a file or a pipe the system code page, which lacks
    # characters that a path or a tool's output holds.
    reconfigure = getattr(sys.stdout, "reconfigure", None)
    if reconfigure is not None:
        reconfigure(encoding="utf-8", errors=sys.stdout.errors)
    print(_output(result, as_json, full, provider))
    return result.exit_code
