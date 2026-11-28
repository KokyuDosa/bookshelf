"""Checking what's filled in: books with empty fields, and how long each series is."""

import sqlite3
from dataclasses import dataclass

from bookshelf.catalog import add_flag
from bookshelf.normalize import title_key

# ---------------------------------------------------------------- empty fields

MISSING_REASON = "missing"


def _blank(column: str) -> str:
    return f"nullif(trim({column}), '') IS NULL"


# Field name (the same names `edit --clear` takes) -> SQL that is true when the field is empty.
# `b` is the book and `p` its book_private row, which may not exist.
EMPTY_WHEN = {
    "subtitle": _blank("b.subtitle"),
    "isbn": "b.isbn13 IS NULL",
    "barcode": "b.barcode IS NULL",
    "publisher": _blank("b.publisher"),
    "year": "b.pub_year IS NULL",
    "edition": _blank("b.edition"),
    "pages": "b.pages IS NULL",
    "format": "b.format IS NULL",
    "language": "b.language IS NULL",
    "line": "b.line_id IS NULL",
    "series": "b.series_id IS NULL",
    # only a book in a series can be missing its number
    "volume": "b.series_id IS NOT NULL AND b.series_index IS NULL",
    "shelf": _blank("b.shelf"),
    "condition": "b.condition IS NULL",
    "acquired": "b.acquired_on IS NULL",
    "cover": _blank("b.cover_url"),
    "ol-key": "b.ol_edition_key IS NULL",
    "authors": "NOT EXISTS (SELECT 1 FROM book_authors x WHERE x.book_id = b.book_id)",
    "tags": "NOT EXISTS (SELECT 1 FROM book_tags x WHERE x.book_id = b.book_id)",
    "parts": "NOT EXISTS (SELECT 1 FROM book_parts x WHERE x.book_id = b.book_id)",
    "price": "p.purchase_price_cents IS NULL",
    "value": "p.estimated_value_cents IS NULL",
    "notes": _blank("p.notes"),
    "loaned-to": _blank("p.loaned_to"),
    "loaned-on": "p.loaned_on IS NULL",
}
FIELD_NAMES = sorted(EMPTY_WHEN)
ALIASES = {
    "author": "authors",
    "credits": "authors",
    "tag": "tags",
    "genre": "tags",
    "genres": "tags",
    "isbn13": "isbn",
    "pub-year": "year",
    "ol": "ol-key",
    "open-library": "ol-key",
    "loan": "loaned-to",
}
PRIVATE_FIELDS = {"price", "value", "notes", "loaned-to", "loaned-on"}


def field_name(text: str) -> str:
    """The field `text` names, allowing a few other words for it ("author", "genre")."""
    name = text.strip().lower().replace("_", "-").replace(" ", "-")
    name = ALIASES.get(name, name)
    if name not in EMPTY_WHEN:
        raise ValueError(f"no field called {text!r}; choose from: {', '.join(FIELD_NAMES)}")
    return name


def empty_fields(
    conn: sqlite3.Connection,
    fields: list[str],
    book_ids: list[int] | None = None,
    include_removed: bool = False,
) -> dict[int, list[str]]:
    """For each book, which of `fields` it has empty, in the order given. Books with none of them
    empty aren't in the result, nor are removed books unless include_removed."""
    names = list(dict.fromkeys(field_name(f) for f in fields))
    if not names:
        raise ValueError("name at least one field")
    checks = ", ".join(f"({EMPTY_WHEN[n]})" for n in names)
    rows = conn.execute(
        f"SELECT b.book_id, {checks} FROM books b "  # checks: fixed SQL from EMPTY_WHEN
        "LEFT JOIN book_private p USING (book_id) WHERE b.removed_on IS NULL OR ? "
        "ORDER BY b.book_id",
        (include_removed,),
    ).fetchall()
    wanted = set(book_ids) if book_ids is not None else None
    found = {}
    for book_id, *empty in rows:
        if wanted is not None and book_id not in wanted:
            continue
        missing = [n for n, is_empty in zip(names, empty, strict=True) if is_empty]
        if missing:
            found[book_id] = missing
    return found


def _open_missing_flags(conn: sqlite3.Connection) -> dict[int, tuple[int, list[str]]]:
    return {
        book_id: (flag_id, [f.strip() for f in (details or "").split(",") if f.strip()])
        for flag_id, book_id, details in conn.execute(
            "SELECT flag_id, book_id, details FROM review_flags "
            "WHERE reason = ? AND resolved_at IS NULL ORDER BY flag_id",
            (MISSING_REASON,),
        )
    }


@dataclass
class FlagCounts:
    added: int = 0
    widened: int = 0  # an open flag that now names more fields
    unchanged: int = 0


def flag_missing(conn: sqlite3.Connection, found: dict[int, list[str]]) -> FlagCounts:
    """Put each book in `found` on the review list, naming its empty fields. A book that already
    has an open 'missing' flag keeps that one flag, which then names both sets of fields."""
    counts = FlagCounts()
    existing = _open_missing_flags(conn)
    for book_id, fields in found.items():
        if book_id not in existing:
            add_flag(conn, book_id, MISSING_REASON, ", ".join(fields))
            counts.added += 1
            continue
        flag_id, named = existing[book_id]
        merged = list(dict.fromkeys(named + fields))
        if merged == named:
            counts.unchanged += 1
        else:
            conn.execute(
                "UPDATE review_flags SET details = ? WHERE flag_id = ?",
                (", ".join(merged), flag_id),
            )
            counts.widened += 1
    return counts


def recheck_missing_flags(conn: sqlite3.Connection) -> int:
    """Look again at every open 'missing' flag: drop the fields since filled in from its list,
    and resolve it as 'filled' once none are left (or the book was removed). Returns how many
    flags were resolved."""
    resolved = 0
    for book_id, (flag_id, named) in _open_missing_flags(conn).items():
        known = [n for n in named if n in EMPTY_WHEN]  # a hand-edited name we can't check stays
        still = empty_fields(conn, known, [book_id]).get(book_id, []) if known else []
        left = still + [n for n in named if n not in EMPTY_WHEN]
        if not left:
            conn.execute(
                "UPDATE review_flags SET resolution = 'filled', "
                "resolved_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now') WHERE flag_id = ?",
                (flag_id,),
            )
            resolved += 1
        elif left != named:
            conn.execute(
                "UPDATE review_flags SET details = ? WHERE flag_id = ?", (", ".join(left), flag_id)
            )
    return resolved


# ---------------------------------------------------------------- series length

STATUSES = ("finished", "ongoing")


@dataclass
class SeriesInfo:
    series_id: int
    name: str
    volumes: int | None  # how many it has (finished) or has so far (ongoing); None = not set
    status: str | None  # 'finished', 'ongoing' or None
    owned: list[float]  # the volume numbers you have, lowest first (removed books left out)
    unnumbered: int  # books in the series with no volume number

    @property
    def highest(self) -> int:
        return int(max(self.owned)) if self.owned else 0

    @property
    def length(self) -> int:
        """What the website counts up to: the length you set, or else the highest you own."""
        return max(self.volumes or 0, self.highest)

    @property
    def gaps(self) -> list[int]:
        have = {int(v) for v in self.owned if float(v).is_integer()}
        return [n for n in range(1, self.length + 1) if n not in have]


def series_info(conn: sqlite3.Connection, name: str | None = None) -> list[SeriesInfo]:
    """Every series with at least one book you still have (or just the one called `name`)."""
    where, params = "", ()
    if name is not None:
        where, params = "WHERE s.name_key = ?", (title_key(name),)
    found: dict[int, SeriesInfo] = {}
    for series_id, sname, volumes, status, index in conn.execute(
        "SELECT s.series_id, s.name, s.volumes, s.status, b.series_index FROM series s "
        "JOIN books b ON b.series_id = s.series_id AND b.removed_on IS NULL "
        f"{where} ORDER BY s.name_key, b.series_index",
        params,
    ):
        info = found.setdefault(series_id, SeriesInfo(series_id, sname, volumes, status, [], 0))
        if index is None:
            info.unnumbered += 1
        elif index not in info.owned:
            info.owned.append(index)
    return list(found.values())


_UNSET = object()


def set_series_length(
    conn: sqlite3.Connection,
    name: str,
    volumes: int | object | None = _UNSET,
    status: str | object | None = _UNSET,
) -> SeriesInfo:
    """Record a series' length and/or whether it's finished. None clears a value; leaving an
    argument out keeps it. Refuses a length shorter than a volume you own."""
    infos = series_info(conn, name)
    if not infos:
        raise ValueError(
            f"no series called {name!r} with books in it ('bookshelf series' lists them)"
        )
    info = infos[0]
    columns: dict[str, object] = {}
    if volumes is not _UNSET:
        if volumes is not None:
            if not isinstance(volumes, int) or volumes < 1:
                raise ValueError("the number of volumes must be 1 or more")
            if volumes < info.highest:
                raise ValueError(
                    f"you own vol. {info.highest} of {info.name}, so it has at least "
                    f"{info.highest} volumes"
                )
        columns["volumes"] = volumes
    if status is not _UNSET:
        if status is not None and status not in STATUSES:
            raise ValueError(f"status is {' or '.join(STATUSES)}")
        columns["status"] = status
    if columns:
        assignments = ", ".join(f"{c} = ?" for c in columns)
        conn.execute(
            f"UPDATE series SET {assignments} WHERE series_id = ?",  # column names are fixed above
            (*columns.values(), info.series_id),
        )
        # books carry the series to the website; touch them so publish sees a change
        conn.execute(
            "UPDATE books SET updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now') "
            "WHERE series_id = ?",
            (info.series_id,),
        )
    return series_info(conn, info.name)[0]


def numbers_text(numbers: list[int] | list[float]) -> str:
    """1, 2, 3, 5, 7, 8, 9 -> '1–3, 5, 7–9'. Non-whole numbers (2.5) are listed on their own."""
    out: list[str] = []
    run: list[int] = []

    def flush() -> None:
        if run:
            out.append(f"{run[0]}–{run[-1]}" if len(run) > 2 else ", ".join(map(str, run)))
            run.clear()

    for n in numbers:
        if float(n).is_integer():
            whole = int(n)
            if run and whole != run[-1] + 1:
                flush()
            run.append(whole)
        else:
            flush()
            out.append(f"{n:g}")
    flush()
    return ", ".join(out)


def length_text(info: SeriesInfo) -> str:
    if info.volumes is None:
        return {"finished": "finished, length not set", "ongoing": "ongoing, length not set"}.get(
            info.status or "", "length not set"
        )
    if info.status == "ongoing":
        return f"ongoing, {info.volumes} so far"
    if info.status == "finished":
        return f"finished, {info.volumes} volumes"
    return f"{info.volumes} volumes"
