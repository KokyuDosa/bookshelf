"""Looking at and changing books: show, edit, edit-many."""

import argparse
import datetime as dt
import json
import sqlite3
import sys
from contextlib import closing

from bookshelf.catalog import parse_part
from bookshelf.commands.common import (
    add_credit_options,
    confirm,
    fail,
    interactive,
    open_db,
)
from bookshelf.editing import (
    CLEARABLE,
    Edit,
    Selection,
    apply_edit,
    changes,
    details,
    flatten,
    format_details,
    parse_ids,
    resolve,
    select_books,
)
from bookshelf.entry import lookup_code
from bookshelf.importers.mapping import normalize_edition, parse_money_cents


def pick(conn: sqlite3.Connection, ref: str) -> int | None:
    """The book a reference means, or None after explaining why there isn't exactly one."""
    try:
        found = resolve(conn, ref)
    except ValueError as exc:
        fail(str(exc))
        return None
    if found.book_id is not None:
        return found.book_id
    if found.candidates:
        fail(f"{len(found.candidates)} books match {ref!r}; use the number of the one you mean:")
        for book_id, text in found.candidates[:15]:
            print(f"  {book_id:>5}  {text}", file=sys.stderr)
    else:
        fail(f"No book matches {ref!r}.")
    return None


def cmd_show(args: argparse.Namespace) -> int:
    conn = open_db(args.db)
    if conn is None:
        return 1
    with closing(conn):
        book_id = pick(conn, " ".join(args.book))
        if book_id is None:
            return 1
        d = details(conn, book_id)
    print(json.dumps(d, indent=2, ensure_ascii=False) if args.json else format_details(d))
    return 0


def build_edit(conn: sqlite3.Connection, args: argparse.Namespace) -> Edit:
    """Command-line options -> an Edit. ValueError for values that can't be used."""
    e = Edit(
        line=args.line,
        series=args.series,
        trim_title=args.trim_title,
        clear=args.clear or [],
        credits=args.credits,
        add_tags=args.add_tag or [],
        remove_tags=args.remove_tag or [],
        remove_on=args.remove,
        restore=args.restore,
    )
    for name in (
        "title",
        "subtitle",
        "isbn",
        "barcode",
        "publisher",
        "language",
        "shelf",
        "cover",
        "year",
        "pages",
        "copies",
        "volume",
        "acquired",
    ):
        value = getattr(args, name.replace("-", "_"), None)  # edit-many lacks some
        if value is not None:
            e.set_book[name] = value
    if getattr(args, "ol_key", None) is not None:
        e.set_book["ol-key"] = args.ol_key
    if args.edition is not None:
        e.set_book["edition"] = normalize_edition(args.edition)
    if args.format is not None:
        e.set_book["format"] = lookup_code(conn, "format", args.format)
    if args.condition is not None:
        e.set_book["condition"] = lookup_code(conn, "condition", args.condition)
    for name in ("price", "value"):
        if getattr(args, name) is not None:
            e.set_private[name] = parse_money_cents(getattr(args, name))
    for name in ("notes", "loaned_to", "loaned_on"):
        if getattr(args, name) is not None:
            e.set_private[name.replace("_", "-")] = getattr(args, name)
    e.add_parts = [parse_part(t) for t in getattr(args, "add_part", None) or []]
    e.remove_parts = getattr(args, "remove_part", None) or []
    e.missing_parts = getattr(args, "missing_part", None) or []
    e.found_parts = getattr(args, "found_part", None) or []
    if set(e.missing_parts) & set(e.found_parts):
        raise ValueError("a part can't be both --missing-part and --found-part")
    if args.hidden and args.public:
        raise ValueError("give either --hidden or --public, not both")
    e.public = False if args.hidden else True if args.public else None
    if args.remove and args.restore:
        raise ValueError("--remove and --restore can't be used together")
    return e


def cmd_edit(args: argparse.Namespace) -> int:
    conn = open_db(args.db)
    if conn is None:
        return 1
    with closing(conn):
        book_id = pick(conn, args.book)
        if book_id is None:
            return 1
        try:
            edit = build_edit(conn, args)
        except ValueError as exc:
            return fail(str(exc))
        if edit.is_empty():
            return fail(
                "Nothing to change. Try options like --isbn, --title or --clear isbn "
                "(bookshelf edit --help lists them all)."
            )
        before = flatten(details(conn, book_id))
        try:
            apply_edit(conn, book_id, edit)
        except (ValueError, sqlite3.IntegrityError) as exc:
            conn.rollback()
            return fail(f"Not changed: {exc}")
        after = flatten(details(conn, book_id))
        diff = changes(before, after)
        if not diff:
            conn.rollback()
            print(f"No change: book {book_id} already has those values.")
            return 0
        print(f"Book {book_id}: {after['title']}")
        print("\n".join(diff))
        if interactive() and not args.yes and not confirm("Save these changes?"):
            conn.rollback()
            print("Nothing changed.")
            return 1
        conn.commit()
    print("Saved. Run 'bookshelf publish' to update the website.")
    return 0


def selection_from(args: argparse.Namespace) -> Selection:
    return Selection(
        title_has=args.title_has,
        match=args.match,
        in_line=args.in_line,
        in_series=args.in_series,
        has_tags=args.has_tag or [],
        from_publisher=args.from_publisher,
        no_isbn=args.no_isbn,
        missing=getattr(args, "missing", None) or [],
        ids=parse_ids(args.ids) if args.ids else None,
        except_ids=parse_ids(args.except_ids) if args.except_ids else set(),
        everything=getattr(args, "all", False),
        include_removed=args.include_removed,
    )


def cmd_edit_many(args: argparse.Namespace) -> int:
    conn = open_db(args.db)
    if conn is None:
        return 1
    with closing(conn):
        try:
            sel = selection_from(args)
            if sel.is_empty():
                return fail(
                    "Choose the books to change with filters such as --title-has, --in-line, "
                    "--has-tag or --ids (or --all for every book)."
                )
            book_ids = select_books(conn, sel)
            edit = build_edit(conn, args)
        except ValueError as exc:
            return fail(str(exc))
        if edit.is_empty():
            return fail(
                "Nothing to change. Try options like --line, --series, --add-tag or --trim-title "
                "(bookshelf edit-many --help lists them all)."
            )
        if not book_ids:
            print("No books match those filters.")
            return 1

        # Every book is changed inside one transaction, so a refusal anywhere undoes all of it.
        changed: list[tuple[int, str, list[str]]] = []
        for book_id in book_ids:
            before = flatten(details(conn, book_id))
            try:
                apply_edit(conn, book_id, edit)
            except (ValueError, sqlite3.IntegrityError) as exc:
                conn.rollback()
                return fail(f"Book {book_id} ({before['title']}): {exc}\nNothing changed.")
            diff = changes(before, flatten(details(conn, book_id)))
            if diff:
                changed.append((book_id, str(before["title"]), diff))

        print(f"{len(book_ids)} {'book matches' if len(book_ids) == 1 else 'books match'}.")
        for book_id, title, diff in changed[: args.show]:
            print(f"Book {book_id}: {title}")
            print("\n".join(diff))
        if len(changed) > args.show:
            print(f"… and {len(changed) - args.show} more changed books (see them with --show).")
        if unchanged := len(book_ids) - len(changed):
            print(f"{unchanged} already had those values.")
        if not changed:
            conn.rollback()
            print("Nothing to save.")
            return 0
        if args.dry_run:
            conn.rollback()
            print("Dry run: nothing saved.")
            return 0
        if not args.yes:
            if not interactive():
                conn.rollback()
                print("Not saved. Check the list above, then run again with --yes.")
                return 1
            if not confirm(f"Save the changes to {len(changed)} books?"):
                conn.rollback()
                print("Nothing changed.")
                return 1
        conn.commit()
    print(f"Saved changes to {len(changed)} books. Run 'bookshelf publish' to update the website.")
    return 0


def add_change_options(p: argparse.ArgumentParser, many: bool) -> None:
    """The changes `edit` accepts. edit-many leaves out values that belong to one book only."""
    g = p.add_argument_group("changes") if many else p
    names = ["subtitle", "publisher", "edition", "language", "shelf", "notes"]
    if not many:
        names[:0] = ["title", "isbn", "barcode"]
    for name in names:
        g.add_argument(f"--{name}")
    g.add_argument(
        "--trim-title",
        metavar="PREFIX",
        help="cut this from the start of the title, e.g. 'Call of Cthulhu:'",
    )
    g.add_argument("--line", help="product line, e.g. 'DND 3.5' (created if new)")
    g.add_argument("--series", help="numbered series (created if new)")
    if not many:
        g.add_argument("--volume", type=float, help="number in the series")
    g.add_argument(
        "--format",
        help="hardcover, trade paperback, mass market, paperback, box set, ebook, audiobook, other",
    )
    g.add_argument("--condition", help="mint, like new, excellent, very good, good, fair, poor")
    g.add_argument("--year", type=int)
    g.add_argument("--pages", type=int)
    g.add_argument("--copies", type=int)
    g.add_argument("--acquired", metavar="DATE", help="e.g. 2024-06-01")
    g.add_argument("--price", help="what you paid, e.g. 12.50; private")
    g.add_argument("--value", help="estimated value, e.g. 45.00; private")
    g.add_argument("--loaned-to", metavar="NAME")
    g.add_argument("--loaned-on", metavar="DATE")
    if not many:
        g.add_argument("--cover", metavar="URL")
        g.add_argument("--ol-key", metavar="KEY", help="Open Library edition key, e.g. OL7353617M")
    add_credit_options(g, "replace all credits with these people")
    g.add_argument("--add-tag", action="append", metavar="TAG")
    g.add_argument("--remove-tag", action="append", metavar="TAG")
    if not many:
        g.add_argument(
            "--add-part",
            action="append",
            metavar="TEXT",
            help="add a piece of a set, e.g. 'Vol. 1', 'Slipcase', 'handouts: Keeper folder'; "
            "repeat for several",
        )
        for flag, what in (
            ("--remove-part", "take part N off the list"),
            ("--missing-part", "mark part N as missing (private)"),
            ("--found-part", "mark part N as here again"),
        ):
            g.add_argument(
                flag, action="append", type=int, metavar="N", help=f"{what}; numbers from 'show'"
            )
    g.add_argument(
        "--clear",
        action="append",
        choices=CLEARABLE,
        metavar="FIELD",
        help=f"empty a field; repeat for several. One of: {', '.join(CLEARABLE)}",
    )
    g.add_argument(
        "--remove",
        nargs="?",
        const=dt.date.today().isoformat(),
        metavar="DATE",
        help="mark as gone (given away, sold); kept in the database, off the website",
    )
    g.add_argument("--restore", action="store_true", help="undo --remove")
    g.add_argument("--hidden", action="store_true", help="keep off the website (still yours)")
    g.add_argument("--public", action="store_true", help="show on the website again")
    g.add_argument("--yes", "-y", action="store_true", help="save without asking to confirm")


def add_selection_options(p: argparse.ArgumentParser, everything: bool) -> None:
    """The filters that choose books (edit-many, missing). They combine with AND."""
    f = p.add_argument_group("choosing the books (combine several to narrow down)")
    f.add_argument("--title-has", metavar="WORDS", help="these words, together, in the title")
    f.add_argument("--match", metavar="QUERY", help="what 'bookshelf search QUERY' would find")
    f.add_argument("--in-line", metavar="LINE", help="books in this product line")
    f.add_argument("--in-series", metavar="SERIES", help="books in this series")
    f.add_argument("--has-tag", action="append", metavar="TAG", help="repeat to need several")
    f.add_argument("--from-publisher", metavar="NAME")
    f.add_argument("--no-isbn", action="store_true", help="books without an ISBN")
    if everything:
        f.add_argument(
            "--missing",
            action="append",
            metavar="FIELD",
            help="books with this field empty, e.g. year or authors; repeat to need several "
            "('bookshelf missing --fields' lists them)",
        )
    f.add_argument("--ids", metavar="LIST", help="book numbers, e.g. 3,5,9-12")
    f.add_argument("--except", dest="except_ids", metavar="LIST", help="leave these numbers out")
    if everything:
        f.add_argument("--all", action="store_true", help="every book")
    f.add_argument("--include-removed", action="store_true", help="also books marked removed")


def register(sub: argparse._SubParsersAction) -> None:
    p = sub.add_parser("show", help="every stored value for one book, private ones included")
    p.add_argument("book", nargs="+", help="book number, ISBN, or words from the title")
    p.add_argument("--json", action="store_true", help="print as JSON")
    p.set_defaults(func=cmd_show)

    p = sub.add_parser("edit", help="change or clear any value of one book")
    p.add_argument("book", help="book number, ISBN, or words from the title (quote several words)")
    add_change_options(p, many=False)
    p.set_defaults(func=cmd_edit)

    p = sub.add_parser(
        "edit-many",
        allow_abbrev=False,  # "--title X" must not quietly become the filter --title-has X
        help="make the same change to many books at once",
        description="Choose books with the filters (all must match), then give the changes. "
        "Shows every change and asks once before saving; if any book refuses, nothing is saved.",
    )
    add_selection_options(p, everything=True)
    add_change_options(p, many=True)
    p.add_argument("--show", type=int, default=50, metavar="N", help="list at most N changed books")
    p.add_argument("--dry-run", action="store_true", help="show the changes, save nothing")
    p.set_defaults(func=cmd_edit_many)
