"""Helpers every command uses: messages, questions, opening the database."""

import argparse
import sqlite3
import sys
from pathlib import Path

from bookshelf import migrations
from bookshelf.catalog import Credit
from bookshelf.db import connect
from bookshelf.openlibrary import OpenLibrary


def open_library(conn: sqlite3.Connection) -> OpenLibrary:
    """The Open Library client the commands use. Tests replace this one function."""
    return OpenLibrary(conn)


def fail(message: str, code: int = 1) -> int:
    print(message, file=sys.stderr)
    return code


def interactive() -> bool:
    return sys.stdin.isatty() and sys.stdout.isatty()


def ask(prompt: str) -> str:
    try:
        return input(f"{prompt}: ").strip()
    except EOFError:
        return ""


def confirm(question: str) -> bool:
    return ask(f"{question} [Y/n]").lower() in ("", "y", "yes")


def open_db(path: Path) -> sqlite3.Connection | None:
    """Connect only to an existing database whose schema is current."""
    if not path.exists():
        fail(f"{path} does not exist. Run 'bookshelf init' first.")
        return None
    conn = connect(path)
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    latest = migrations.discover()[-1][0]
    if version > latest:
        conn.close()
        fail(
            f"Your database is at schema version {version}, newer than this copy of bookshelf "
            f"knows ({latest}). Update the code (git pull, or the latest zip), then try again."
        )
        return None
    if version < latest:
        conn.close()
        fail(
            f"Your database is at schema version {version}; "
            f"run 'bookshelf migrate' to reach {latest}."
        )
        return None
    return conn


def copies_text(n: int) -> str:
    return f"{n} {'copy' if n == 1 else 'copies'}"


def add_credit_options(p: argparse.ArgumentParser | argparse._ArgumentGroup, verb: str) -> None:
    """--author, --editor, --translator, --illustrator: kept in the order you type them."""
    for flag, role in (
        ("--author", "author"),
        ("--editor", "editor"),
        ("--translator", "translator"),
        ("--illustrator", "illustrator"),
    ):
        p.add_argument(
            flag,
            dest="credits",
            action="append",
            metavar="NAME",
            type=lambda name, role=role: Credit(name.strip(), role),
            help=f"{verb}; repeat for several people",
        )
