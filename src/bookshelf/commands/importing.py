"""Bringing in exports and dealing with what they flag: import, review."""

import argparse
import sys
from contextlib import closing
from pathlib import Path

from bookshelf.commands.common import open_db
from bookshelf.content import recheck_missing_flags
from bookshelf.importers.mapping import Mapping
from bookshelf.importers.pipeline import format_report, import_file, load_corrections
from bookshelf.paths import PROJECT_ROOT
from bookshelf.search import label

MAPPINGS_DIR = PROJECT_ROOT / "config" / "mappings"


RESOLUTIONS = ("distinct", "merged", "ignored")


def cmd_import(args: argparse.Namespace) -> int:
    if not args.db.exists():
        print(f"{args.db} does not exist. Run 'bookshelf init' first.", file=sys.stderr)
        return 1
    mapping_file = MAPPINGS_DIR / f"{args.mapping}.toml"
    if not mapping_file.exists():
        print(f"No mapping {mapping_file}", file=sys.stderr)
        return 1
    # Corrections can hold private values (prices), so they live in the git-ignored data folder.
    corrections_file = (
        args.corrections or args.db.parent / "imports" / f"{args.mapping}-corrections.toml"
    )
    try:
        mapping = Mapping.load(mapping_file)
        corrections = load_corrections(corrections_file)
        report = import_file(
            args.db, args.file, mapping, corrections, dry_run=args.dry_run, remap=args.remap
        )
    except (OSError, ValueError) as exc:
        print(f"import failed, nothing saved: {exc}", file=sys.stderr)
        return 1
    if corrections:
        print(f"Applied corrections from {corrections_file}")
    print(format_report(report))
    return 0


def cmd_review(args: argparse.Namespace) -> int:
    conn = open_db(args.db)
    if conn is None:
        return 1
    with closing(conn):
        if args.resolve:
            flag_id, resolution = args.resolve
            if resolution not in RESOLUTIONS or not flag_id.isdigit():
                print(f"Usage: --resolve FLAG_ID {'|'.join(RESOLUTIONS)}", file=sys.stderr)
                return 1
            with conn:
                done = conn.execute(
                    "UPDATE review_flags SET resolution = ?, "
                    "resolved_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now') "
                    "WHERE flag_id = ? AND resolved_at IS NULL",
                    (resolution, int(flag_id)),
                ).rowcount
            print(
                f"Resolved flag {flag_id} as {resolution}." if done else f"No open flag {flag_id}."
            )
            return 0 if done else 1
        with conn:
            filled = recheck_missing_flags(conn)
        if filled:
            print(f"Closed {filled} 'missing' flag{'s' if filled > 1 else ''}: filled in since.")
        rows = conn.execute(
            "SELECT f.flag_id, b.title, pl.name AS line, s.name AS series, f.reason, f.details "
            "FROM review_flags f JOIN books b USING (book_id) LEFT JOIN series s USING (series_id) "
            "LEFT JOIN product_lines pl USING (line_id) "
            "WHERE f.resolved_at IS NULL ORDER BY f.reason, b.sort_title"
        ).fetchall()
    if not rows:
        print("Nothing to review.")
    for r in rows:
        title = label(r["line"], r["series"], r["title"])
        print(f"{r['flag_id']:5}  {title[:50]:50}  {r['reason']}: {r['details']}")
    return 0


def register(sub: argparse._SubParsersAction) -> None:
    p = sub.add_parser("import", help="import an export file (.csv, .tsv or .zip)")
    p.add_argument("file", type=Path)
    p.add_argument("--mapping", default="mystuff2", help="config/mappings/<name>.toml")
    p.add_argument(
        "--corrections",
        type=Path,
        help="per-item fixes (default: data/imports/<mapping>-corrections.toml, if present)",
    )
    p.add_argument("--dry-run", action="store_true", help="run every step, save nothing")
    p.add_argument(
        "--remap",
        action="store_true",
        help="re-apply the mapping to rows that haven't changed (after editing the mapping file)",
    )
    p.set_defaults(func=cmd_import)

    p = sub.add_parser("review", help="list open review flags, or resolve one")
    p.add_argument(
        "--resolve", nargs=2, metavar=("FLAG_ID", "|".join(RESOLUTIONS)), help="close a flag"
    )
    p.set_defaults(func=cmd_review)
