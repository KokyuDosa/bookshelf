"""Checking what's filled in: missing (empty fields) and series (how long each one is)."""

import argparse
from contextlib import closing

from bookshelf.commands.common import fail, open_db
from bookshelf.commands.edit import add_selection_options, selection_from
from bookshelf.content import (
    FIELD_NAMES,
    PRIVATE_FIELDS,
    STATUSES,
    empty_fields,
    field_name,
    flag_missing,
    length_text,
    numbers_text,
    series_info,
    set_series_length,
)
from bookshelf.editing import select_books
from bookshelf.search import label

# what `missing` with no fields counts, most useful first; the rest are there to ask for
SUMMARY_FIELDS = [
    "authors",
    "year",
    "publisher",
    "tags",
    "isbn",
    "format",
    "pages",
    "cover",
    "edition",
    "language",
    "volume",
]


def cmd_missing(args: argparse.Namespace) -> int:
    if args.fields_list:
        public = [f for f in FIELD_NAMES if f not in PRIVATE_FIELDS]
        print("Fields: " + ", ".join(public))
        print("Private ones: " + ", ".join(sorted(PRIVATE_FIELDS)))
        print("Also accepted: author, genre, tag (for authors and tags).")
        return 0
    conn = open_db(args.db)
    if conn is None:
        return 1
    with closing(conn), conn:
        try:
            fields = list(dict.fromkeys(field_name(f) for f in args.fields))
            sel = selection_from(args)
            narrowed = not sel.is_empty()
            if not narrowed:
                sel.everything = True
            chosen = select_books(conn, sel)
            if not fields:
                return _summary(conn, chosen, narrowed)
            found = empty_fields(conn, fields, chosen, include_removed=sel.include_removed)
        except ValueError as exc:
            return fail(str(exc))
        if args.every:
            found = {k: v for k, v in found.items() if len(v) == len(fields)}

        joiner = " and " if args.every else " or "
        what = joiner.join(fields)
        if narrowed and not chosen:
            print("No books match those filters.")
            return 0
        if not found:
            print(
                f"None of those {len(chosen)} books are missing {what}."
                if narrowed
                else f"No books are missing {what}."
            )
            return 0
        rows = {
            r["book_id"]: r
            for r in conn.execute(
                "SELECT b.book_id, b.title, b.series_index, pl.name AS line, s.name AS series "
                "FROM books b LEFT JOIN series s USING (series_id) "
                "LEFT JOIN product_lines pl USING (line_id)"
            )
        }

        def name(book_id: int) -> str:
            r = rows[book_id]
            vol = f" vol. {r['series_index']:g}" if r["series_index"] is not None else ""
            return label(r["line"], r["series"], r["title"]) + vol

        order = sorted(found, key=lambda i: name(i).casefold())
        books = "book is" if len(found) == 1 else "books are"
        print(f"{len(found)} {books} missing {what}:")
        width = max(len(name(i)) for i in order[: args.limit])
        width = min(width, 56)
        for book_id in order[: args.limit]:
            shown = name(book_id)
            shown = shown if len(shown) <= width else shown[: width - 1] + "…"
            print(f"  {book_id:>5}  {shown:<{width}}  {', '.join(found[book_id])}")
        if len(found) > args.limit:
            print(f"  … and {len(found) - args.limit} more (use --limit {len(found)})")

        if args.flag:
            counts = flag_missing(conn, found)
            parts = [f"{counts.added} added"]
            if counts.widened:
                parts.append(f"{counts.widened} already there, now naming more fields")
            if counts.unchanged:
                parts.append(f"{counts.unchanged} already there")
            print(
                f"Review list: {', '.join(parts)}. 'bookshelf review' shows them; each one closes "
                "by itself once its fields are filled in."
            )
        else:
            print("Add --flag to put these on the review list.")
    return 0


def _summary(conn, chosen: list[int], narrowed: bool) -> int:
    counts = dict.fromkeys(SUMMARY_FIELDS, 0)
    for empty in empty_fields(conn, SUMMARY_FIELDS, chosen).values():
        for f in empty:
            counts[f] += 1
    which = f"these {len(chosen)} books" if narrowed else f"your {len(chosen)} books"
    print(f"Empty fields across {which}:")
    width = len(str(max(counts.values(), default=0)))
    for f, n in counts.items():
        note = "  (books in a series without a number)" if f == "volume" else ""
        print(f"  {n:>{width}}  {f}{note}")
    print("List them with e.g. 'bookshelf missing year publisher'; --fields shows every field.")
    return 0


def cmd_series(args: argparse.Namespace) -> int:
    conn = open_db(args.db)
    if conn is None:
        return 1
    with closing(conn), conn:
        changing = args.volumes is not None or args.status or args.clear
        if changing:
            if not args.name:
                return fail(
                    'Name the series: bookshelf series "Kaiju No. 8" --volumes 16 --finished'
                )
            change: dict = {}
            if args.volumes is not None:
                change["volumes"] = args.volumes
            if args.status:
                change["status"] = args.status
            for what in args.clear or []:
                change[what] = None
            try:
                info = set_series_length(conn, args.name, **change)
            except ValueError as exc:
                return fail(str(exc))
            print(_series_line(info, len(info.name)))
            print("Run 'bookshelf publish' to update the website.")
            return 0

        infos = series_info(conn, args.name)
        if args.name and not infos:
            return fail(f"No series called {args.name!r} with books in it.")
        if args.gaps:
            infos = [i for i in infos if i.gaps]
        if args.unset:
            infos = [i for i in infos if i.volumes is None]
        if not infos:
            print("No series to show.")
            return 0
        width = min(max(len(i.name) for i in infos), 32)
        print(f"{len(infos)} series:")
        for info in infos:
            print(_series_line(info, width))
    return 0


def _series_line(info, width: int) -> str:
    name = info.name if len(info.name) <= width else info.name[: width - 1] + "…"
    owned = f"{len(info.owned)} owned"
    if info.owned:
        owned += f": {numbers_text(info.owned)}"
    if info.unnumbered:
        owned += f" (+{info.unnumbered} without a number)"
    line = f"  {name:<{width}}  {owned}  ·  {length_text(info)}"
    if info.gaps:
        line += f"  ·  missing {numbers_text(info.gaps)}"
    return line


def register(sub: argparse._SubParsersAction) -> None:
    p = sub.add_parser(
        "missing",
        help="books with empty fields (author, year, publisher, genre, ...), to review or flag",
        description="With no fields, counts the empty ones across your books. Give fields to "
        "list the books missing any of them (--every: all of them). The filters narrow it to "
        "some books. --flag puts them on the review list.",
    )
    p.add_argument("fields", nargs="*", metavar="FIELD", help="e.g. year publisher authors tags")
    p.add_argument("--every", action="store_true", help="only books missing every field given")
    p.add_argument("--flag", action="store_true", help="put the books on the review list")
    p.add_argument("--limit", type=int, default=50, help="list at most this many (default 50)")
    p.add_argument("--fields", dest="fields_list", action="store_true", help="list field names")
    add_selection_options(p, everything=False)
    p.set_defaults(func=cmd_missing)

    p = sub.add_parser(
        "series",
        help="list your series with what you own and their length; set a length or status",
        description="Without changes, lists series (or one series). A length you don't set is "
        "taken as the highest volume you own.",
    )
    p.add_argument("name", nargs="?", help="the series, e.g. 'Kaiju No. 8'")
    p.add_argument(
        "--volumes",
        type=int,
        metavar="N",
        help="how many volumes it has (finished) or has so far (ongoing)",
    )
    status = p.add_mutually_exclusive_group()
    for s in STATUSES:
        status.add_argument(
            f"--{s}", dest="status", action="store_const", const=s, help=f"mark it {s}"
        )
    p.add_argument(
        "--clear",
        action="append",
        choices=("volumes", "status"),
        help="forget the length or the status",
    )
    p.add_argument("--gaps", action="store_true", help="only series with volumes you don't own")
    p.add_argument("--unset", action="store_true", help="only series with no length set")
    p.set_defaults(func=cmd_series)
