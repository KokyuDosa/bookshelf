"""Adding books: add (one at a time) and scan (a stack, by barcode or typed ISBN)."""

import argparse
import sqlite3
from contextlib import closing

from bookshelf.catalog import Credit, NewBook, add_book, find_by_natural_key, parse_part
from bookshelf.commands import common
from bookshelf.commands.common import (
    add_credit_options,
    ask,
    confirm,
    copies_text,
    fail,
    interactive,
    open_db,
)
from bookshelf.entry import find_owned, lookup_code
from bookshelf.genres import matcher_for
from bookshelf.importers.mapping import normalize_edition, parse_money_cents, split_volume
from bookshelf.isbn import InvalidISBN, canonical_barcode, to_isbn13
from bookshelf.normalize import normalize_text
from bookshelf.openlibrary import LookupFailed
from bookshelf.scan import Defaults, Session
from bookshelf.search import (
    describe,
)


def cmd_add(args: argparse.Namespace) -> int:
    if args.volume is not None and not args.series:
        return fail("--volume needs --series (the volume number is a position in a series).")
    conn = open_db(args.db)
    if conn is None:
        return 1
    with closing(conn), conn:
        return _add(conn, args)


def _barcode_arg(raw: str | None) -> str | None:
    if raw is None:
        return None
    code = canonical_barcode(raw)
    if code is None or code[:3] in ("978", "979"):
        raise ValueError(f"--barcode {raw!r} isn't a UPC or EAN barcode (an ISBN goes first)")
    return code


def _add(conn: sqlite3.Connection, args: argparse.Namespace) -> int:
    isbn13 = None
    if args.isbn:
        try:
            isbn13 = to_isbn13(args.isbn)
        except InvalidISBN as exc:
            return fail(f"{args.isbn!r} isn't a valid ISBN ({exc.reason.replace('_', ' ')}).")
        owned = find_owned(conn, isbn13)
        if owned:
            label = "; ".join(p for p in (owned["line"], owned["series"], owned["title"]) if p)
            if args.another_copy:
                conn.execute(
                    "UPDATE books SET copies = copies + 1 WHERE book_id = ?", (owned["book_id"],)
                )
                print(
                    f"Counted another copy: you now have {copies_text(owned['copies'] + 1)} of {label}."
                )
            else:
                print(f"Already in your collection: {label} ({copies_text(owned['copies'])}).")
                print("Bought another? Run the same command with --another-copy.")
            return 0

    found = None
    if isbn13 and not args.offline:
        try:
            found = common.open_library(conn).lookup(isbn13)
            if found is None:
                print("Open Library doesn't know this ISBN; enter the details yourself.")
        except LookupFailed as exc:
            print(f"{exc}. Enter the details yourself.")

    title = args.title or (found.title if found else None)
    credits = args.credits or [Credit(a) for a in (found.authors if found else [])]
    if not title and interactive():
        title = ask("Title")
        if not credits:
            names = ask("Authors, separated by ; (optional)").split(";")
            credits = [Credit(a.strip()) for a in names if a.strip()]
    if not title:
        return fail("No title. Give one with --title, or an ISBN Open Library knows.")

    try:
        book = NewBook(
            title=title,
            subtitle=args.subtitle or (found.subtitle if found else None),
            credits=credits,
            isbn=isbn13,
            barcode=_barcode_arg(args.barcode),
            publisher=args.publisher or (found.publisher if found else None),
            pub_year=args.year or (found.pub_year if found else None),
            pages=args.pages or (found.pages if found else None),
            edition=normalize_edition(args.edition) if args.edition else None,
            format=lookup_code(conn, "format", args.format) if args.format else None,
            condition=lookup_code(conn, "condition", args.condition) if args.condition else None,
            line=args.line,
            series=args.series,
            series_index=args.volume,
            copies=args.copies,
            shelf=args.shelf,
            is_public=not args.hidden,
            tags=args.tag or [],
            parts=[parse_part(t) for t in args.part or []],
            estimated_value_cents=parse_money_cents(args.value) if args.value else None,
            cover_url=found.cover_url if found else None,
            ol_edition_key=found.ol_edition_key if found else None,
        )
    except ValueError as exc:
        return fail(str(exc))
    if (
        book.ol_edition_key
        and conn.execute(
            "SELECT 1 FROM books WHERE ol_edition_key = ?", (book.ol_edition_key,)
        ).fetchone()
    ):
        book.ol_edition_key = None  # another of your books already holds that Open Library record
    if (
        args.series
        and args.volume is None
        and not args.title
        and (split := split_volume(book.title))
    ):
        _, book.series_index, book.title = split  # "Kaiju No. 8, Vol. 3" -> vol. 3
    suggested: list[str] = []
    if found and not args.no_genres:
        given = {normalize_text(t) for t in book.tags}
        matcher = matcher_for(conn, book.tags)
        suggested = [g for g in matcher.suggest(found.subjects) if normalize_text(g) not in given]
        book.tags += suggested

    preview = {
        "title": book.title,
        "subtitle": book.subtitle,
        "line": book.line,
        "series": book.series,
        "volume": book.series_index,
        "authors": [c.name for c in book.credits],
        "edition": book.edition,
        "format": book.format,
        "year": book.pub_year,
        "copies": book.copies,
        "contents": [pt.label for pt in book.parts],
    }
    print(f"  {describe({k: v for k, v in preview.items() if v not in (None, [])})}")
    if isbn13:
        print(f"  ISBN {isbn13}" + ("" if book.is_public else "  (hidden from the website)"))
    if suggested:
        print(f"  Genres from Open Library: {', '.join(suggested)} (--no-genres to skip)")
    duplicates = find_by_natural_key(conn, book)
    if duplicates:
        print(f"  Careful: this looks like book #{duplicates[0]}, already in your collection.")
    if interactive() and not args.yes and not confirm("Add it?"):
        print("Not added.")
        return 1

    book_id = add_book(conn, book)
    if duplicates:
        conn.execute(
            "INSERT INTO review_flags (book_id, candidate_book_id, reason, details) VALUES (?, ?, ?, ?)",
            (
                book_id,
                duplicates[0],
                "possible_duplicate",
                f"added by hand; resembles book {duplicates[0]}",
            ),
        )
    print(f"Added as book #{book_id}. Run 'bookshelf publish' to put it on the website.")
    return 0


def cmd_scan(args: argparse.Namespace) -> int:
    conn = open_db(args.db)
    if conn is None:
        return 1
    with closing(conn):
        try:
            defaults = Defaults(
                shelf=args.shelf,
                tags=args.tag or [],
                line=args.line,
                series=args.series,
                condition=lookup_code(conn, "condition", args.condition)
                if args.condition
                else None,
                format=lookup_code(conn, "format", args.format) if args.format else None,
                hidden=args.hidden,
            )
        except ValueError as exc:
            return fail(str(exc))
        lookup = None if args.offline else common.open_library(conn).lookup
        genres = None if args.no_genres else matcher_for(conn, defaults.tags)
        session = Session(
            conn, lookup, input, defaults=defaults, bell=not args.quiet, genres=genres
        )
        counts = session.run()
    if counts.added or counts.copies:
        tip = "Run 'bookshelf publish' to update the website."
        if counts.later:
            tip = "'bookshelf review' lists the books to fill in. " + tip
        print(tip)
    return 0


def register(sub: argparse._SubParsersAction) -> None:
    p = sub.add_parser("add", help="add a book by ISBN, or by hand")
    p.add_argument("isbn", nargs="?", help="ISBN-10 or ISBN-13, hyphens allowed")
    p.add_argument("--barcode", help="a UPC or other barcode that isn't the ISBN")
    p.add_argument("--title")
    p.add_argument("--subtitle")
    add_credit_options(p, "credit a person")
    p.add_argument("--line", help="product line, e.g. 'DND 3.5' or 'Call of Cthulhu'")
    p.add_argument("--series", help="numbered series, e.g. 'One Piece'")
    p.add_argument("--volume", type=float, help="number in the series, e.g. 12 (needs --series)")
    p.add_argument("--edition", help="e.g. 2nd, Omnibus, Gold Edition")
    p.add_argument(
        "--format",
        help="hardcover, trade paperback, mass market, paperback, box set, ebook, audiobook, other",
    )
    p.add_argument("--condition", help="mint, like new, excellent, very good, good, fair, poor")
    p.add_argument("--publisher")
    p.add_argument("--year", type=int)
    p.add_argument("--pages", type=int)
    p.add_argument("--copies", type=int, default=1)
    p.add_argument("--shelf", help="where it lives; never published")
    p.add_argument("--tag", action="append", help="genre or label; repeat for several")
    p.add_argument(
        "--part",
        action="append",
        metavar="TEXT",
        help="a piece of a set, e.g. 'Vol. 1', 'Slipcase'; repeat in order",
    )
    p.add_argument("--value", help="estimated value, e.g. 45.00; private")
    p.add_argument("--hidden", action="store_true", help="keep this book off the website")
    p.add_argument(
        "--another-copy", action="store_true", help="if you own this ISBN, count one more copy"
    )
    p.add_argument(
        "--no-genres",
        action="store_true",
        help="don't add genres from Open Library's subjects (only genres you already use are)",
    )
    p.add_argument("--offline", action="store_true", help="don't ask Open Library")
    p.add_argument("--yes", "-y", action="store_true", help="add without asking to confirm")
    p.set_defaults(func=cmd_add)

    p = sub.add_parser(
        "scan",
        help="add books with a barcode scanner, one after another",
        description="Scan barcodes (or type ISBNs) one after another; each new book is saved "
        "straight away. u undoes the last one, + counts another copy of the book just "
        "scanned, q finishes. The options apply to every book added in this session.",
    )
    p.add_argument("--shelf", help="e.g. 'Office 3', for every book scanned")
    p.add_argument("--tag", action="append", help="genre or label; repeat for several")
    p.add_argument("--line", help="product line for every book, e.g. 'DND 3.5'")
    p.add_argument(
        "--series",
        help="numbered series for every book, e.g. 'Kaiju No. 8'; each volume number is read "
        "from the title, or asked for (Enter takes the next number)",
    )
    p.add_argument("--condition", help="mint, like new, excellent, very good, good, fair, poor")
    p.add_argument("--format", help="hardcover, paperback, box set, …")
    p.add_argument("--hidden", action="store_true", help="keep these books off the website")
    p.add_argument("--offline", action="store_true", help="don't look books up on Open Library")
    p.add_argument("--quiet", action="store_true", help="no beep for problems")
    p.add_argument(
        "--no-genres",
        action="store_true",
        help="don't add genres from Open Library's subjects (only genres you already use are)",
    )
    p.set_defaults(func=cmd_scan)
