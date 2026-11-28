"""Looking after the database: init, migrate, seed, snapshot, enrich, rekey."""

import argparse
import sys
import tempfile
from contextlib import closing
from pathlib import Path

from bookshelf import migrations
from bookshelf.catalog import rekey_all
from bookshelf.commands import common
from bookshelf.commands.common import (
    open_db,
)
from bookshelf.db import connect
from bookshelf.entry import enrich
from bookshelf.paths import DEFAULT_DB, PROJECT_ROOT, SCHEMA_DIR
from bookshelf.seed import seed

SAMPLE_DB = PROJECT_ROOT / "data" / "sample.db"


def cmd_init(args: argparse.Namespace) -> int:
    db_path: Path = args.db
    if db_path.exists():
        print(f"{db_path} already exists. Use 'bookshelf migrate' to upgrade it.", file=sys.stderr)
        return 1
    db_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        _, version = migrations.migrate(db_path)
    except migrations.MigrationError as exc:
        db_path.unlink(missing_ok=True)  # leave nothing half-built, so a retry can run
        print(f"init failed: {exc}", file=sys.stderr)
        return 1
    print(f"Created {db_path} at schema version {version}.")
    return 0


def cmd_migrate(args: argparse.Namespace) -> int:
    if not args.db.exists():
        print(f"{args.db} does not exist. Run 'bookshelf init' first.", file=sys.stderr)
        return 1
    try:
        old, new = migrations.migrate(args.db)
    except migrations.MigrationError as exc:
        print(f"migrate failed: {exc}", file=sys.stderr)
        return 1
    print(f"Already at version {new}." if old == new else f"Migrated {old} -> {new}.")
    return 0


def cmd_seed(args: argparse.Namespace) -> int:
    """Rebuild the throwaway sample database. Never touches books.db."""
    out: Path = args.out
    if out.resolve() == DEFAULT_DB.resolve():
        print("Refusing to seed your real database; choose another --out.", file=sys.stderr)
        return 1
    out.parent.mkdir(parents=True, exist_ok=True)
    out.unlink(missing_ok=True)
    migrations.migrate(out)
    with closing(connect(out)) as conn:
        count = seed(conn)
    print(f"Created {out} with {count} sample books.")
    return 0


def cmd_snapshot(args: argparse.Namespace) -> int:
    """Write schema/snapshot.sql from a freshly migrated database."""
    with tempfile.TemporaryDirectory() as tmp:
        db = Path(tmp) / "snapshot.db"
        migrations.migrate(db)
        with closing(connect(db)) as conn:
            text = migrations.schema_snapshot(conn)
    target = SCHEMA_DIR / "snapshot.sql"
    target.write_text(text, encoding="utf-8", newline="\n")
    print(f"Wrote {target}.")
    return 0


def cmd_enrich(args: argparse.Namespace) -> int:
    conn = open_db(args.db)
    if conn is None:
        return 1
    with closing(conn), conn:
        ol = common.open_library(conn)
        counts = enrich(conn, ol, limit=args.limit)
    print(
        f"Checked {counts['checked']} books: {counts['filled']} filled in, "
        f"{counts['not_found']} unknown to Open Library, {counts['skipped']} skipped. "
        f"{ol.requests} network requests; the rest came from the cache."
    )
    return 0


def cmd_rekey(args: argparse.Namespace) -> int:
    conn = open_db(args.db)
    if conn is None:
        return 1
    with closing(conn), conn:
        total = conn.execute("SELECT count(*) FROM books").fetchone()[0]
        changed = rekey_all(conn)
    print(f"Recomputed the keys of {total} books; {changed} changed.")
    if changed:
        print("Run 'bookshelf publish' so the website's search picks up the change.")
    return 0


def register(sub: argparse._SubParsersAction) -> None:
    sub.add_parser("init", help="create a new database at the latest schema").set_defaults(
        func=cmd_init
    )

    sub.add_parser("migrate", help="upgrade an existing database").set_defaults(func=cmd_migrate)

    p = sub.add_parser("seed", help="rebuild a sample database of edge-case books")
    p.add_argument("--out", type=Path, default=SAMPLE_DB, help=f"(default: {SAMPLE_DB})")
    p.set_defaults(func=cmd_seed)

    sub.add_parser("snapshot", help="regenerate schema/snapshot.sql").set_defaults(
        func=cmd_snapshot
    )

    p = sub.add_parser(
        "enrich", help="fill missing years, pages, publishers and covers from Open Library"
    )
    p.add_argument("--limit", type=int, help="stop after this many books")
    p.set_defaults(func=cmd_enrich)

    p = sub.add_parser("rekey", help="recompute every book's matching keys after the rules change")
    p.set_defaults(func=cmd_rekey)
