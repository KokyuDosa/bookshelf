"""The website: export and publish, and checking GitHub's deploy."""

import argparse
from collections.abc import Callable
from contextlib import closing
from pathlib import Path

from bookshelf.commands.common import (
    confirm,
    fail,
    interactive,
    open_db,
)
from bookshelf.deploy import DeployCheck, gh_runner, report
from bookshelf.export import write_export
from bookshelf.paths import PROJECT_ROOT
from bookshelf.publish import PublishError, publish, pushed_commit

SITE_DATA = PROJECT_ROOT / "site" / "data"


def cmd_export(args: argparse.Namespace) -> int:
    conn = open_db(args.db)
    if conn is None:
        return 1
    with closing(conn), conn:
        paths = write_export(conn, args.out)
    for path in paths.values():
        print(f"Wrote {path} ({path.stat().st_size / 1024:,.0f} KB)")
    return 0


def cmd_publish(args: argparse.Namespace) -> int:
    conn = open_db(args.db)
    if conn is None:
        return 1
    conn.close()
    ask_first = interactive() and not args.yes
    if not args.check:
        try:
            publish(
                args.db,
                PROJECT_ROOT,
                run_tests=not args.no_tests,
                push=not args.no_push,
                confirm=confirm if ask_first else (lambda _: True),
            )
        except PublishError as exc:
            return fail(f"Publish stopped: {exc}")
        if args.no_push or args.no_wait:
            return 0
    return check_deploy(retry=(lambda q: confirm(q)) if ask_first else (lambda _: True))


def check_deploy(retry: Callable[[str], bool], repo: Path = PROJECT_ROOT) -> int:
    """Wait for GitHub's test-and-deploy run of the pushed commit, and say how it went.
    0: the site is live (or the check couldn't run); 1: the deploy failed."""
    gh = gh_runner(repo)
    if gh is None:
        print(
            "Can't check whether the website updated: the GitHub CLI (gh) isn't installed. "
            "Look at the Actions tab on GitHub."
        )
        return 0
    sha, ahead = pushed_commit(repo)
    if sha is None:
        print("Can't check the deploy: this branch isn't connected to GitHub (no upstream).")
        return 0
    if ahead:
        print("Your latest commit isn't on GitHub yet (git push); checking the one that is.")
    checker = DeployCheck(gh)
    try:
        outcome = checker.check(sha)
        if outcome.state in ("failed", "cancelled"):
            report(outcome, print)
            if retry("Try the deploy again?"):
                outcome = checker.rerun(outcome)
            else:
                return 1
    except KeyboardInterrupt:
        print("\nStopped waiting; GitHub carries on. Check later with: bookshelf publish --check")
        return 0
    if outcome.state in ("failed", "cancelled"):
        report(outcome, print)
        return 1
    report(outcome, print, site=checker.site_url() if outcome.state == "live" else None)
    return 0


def register(sub: argparse._SubParsersAction) -> None:
    p = sub.add_parser("export", help="write the website's data files without publishing")
    p.add_argument("--out", type=Path, default=SITE_DATA, help=f"(default: {SITE_DATA})")
    p.set_defaults(func=cmd_export)

    p = sub.add_parser("publish", help="export, test, commit and push the website")
    p.add_argument("--yes", "-y", action="store_true", help="don't ask before committing")
    p.add_argument("--no-tests", action="store_true", help="skip the test run")
    p.add_argument("--no-push", action="store_true", help="commit but don't push")
    p.add_argument(
        "--no-wait",
        action="store_true",
        help="push without waiting to see whether GitHub's deploy succeeded",
    )
    p.add_argument(
        "--check",
        action="store_true",
        help="don't publish; just check (and offer to retry) the last deploy",
    )
    p.set_defaults(func=cmd_publish)
