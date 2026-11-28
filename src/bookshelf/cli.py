"""`bookshelf`: the command line. Each command lives in bookshelf.commands."""

import argparse
from pathlib import Path

from bookshelf.commands import GROUPS
from bookshelf.paths import DEFAULT_DB


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="bookshelf", description="Book collection tools")
    parser.add_argument(
        "--db", type=Path, default=DEFAULT_DB, help=f"database file (default: {DEFAULT_DB})"
    )
    sub = parser.add_subparsers(dest="command", required=True)
    for group in GROUPS:
        group.register(sub)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)
