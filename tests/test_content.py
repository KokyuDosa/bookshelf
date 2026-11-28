"""Empty-field review (`missing`, flags that close themselves) and series length (`series`)."""

import json
import shutil
import sqlite3
from contextlib import closing

import pytest

from bookshelf import migrations
from bookshelf.catalog import Credit, NewBook, add_book
from bookshelf.cli import main
from bookshelf.content import (
    empty_fields,
    field_name,
    flag_missing,
    numbers_text,
    recheck_missing_flags,
    series_info,
    set_series_length,
)
from bookshelf.db import connect
from bookshelf.export import books_json
from bookshelf.paths import SCHEMA_DIR


def run(db_path, *args):
    return main(["--db", str(db_path), *args])


def open_flags(conn):
    return conn.execute(
        "SELECT book_id, details FROM review_flags "
        "WHERE reason = 'missing' AND resolved_at IS NULL ORDER BY book_id"
    ).fetchall()


@pytest.fixture
def shelf(db_path):
    """Four books with different gaps, saved to db_path."""
    with closing(connect(db_path)) as conn, conn:
        ids = {
            "full": add_book(
                conn,
                NewBook(
                    title="Anathem",
                    credits=[Credit("Neal Stephenson")],
                    publisher="Morrow",
                    pub_year=2008,
                    tags=["Science Fiction"],
                ),
            ),
            "bare": add_book(conn, NewBook(title="Handler's Guide", line="Delta Green")),
            "blank": add_book(
                conn, NewBook(title="Dialect", publisher="  ", pub_year=2018, tags=["TTRPG"])
            ),
            "vol": add_book(
                conn, NewBook(title="Kaiju No. 8", series="Kaiju No. 8", publisher="Viz")
            ),
        }
        conn.execute(
            "UPDATE books SET series_index = NULL WHERE book_id = ?", (ids["vol"],)
        )  # in a series, number unknown
    return ids


# ---------------------------------------------------------------- finding empty fields


def test_field_names_and_aliases():
    assert [field_name(f) for f in ("author", "Genre", "YEAR", "ol key", "loan")] == [
        "authors",
        "tags",
        "year",
        "ol-key",
        "loaned-to",
    ]
    with pytest.raises(ValueError, match="no field called 'wordcount'; choose from: acquired"):
        field_name("wordcount")


def test_empty_fields(db_path, shelf):
    with closing(connect(db_path)) as conn:
        found = empty_fields(conn, ["publisher", "authors", "year", "volume", "price"])
    assert found[shelf["full"]] == ["price"]  # private values are rarely filled in
    assert found[shelf["bare"]] == ["publisher", "authors", "year", "price"]
    assert found[shelf["blank"]] == ["publisher", "authors", "price"]  # "  " counts as empty
    assert found[shelf["vol"]] == ["authors", "year", "volume", "price"]


def test_removed_books_are_left_out_unless_asked(db_path, shelf):
    with closing(connect(db_path)) as conn:
        conn.execute(
            "UPDATE books SET removed_on = '2026-01-01' WHERE book_id = ?", (shelf["bare"],)
        )
        assert shelf["bare"] not in empty_fields(conn, ["year"])
        assert shelf["bare"] in empty_fields(conn, ["year"], include_removed=True)


def test_missing_lists_any_or_every(db_path, shelf, capsys):
    assert run(db_path, "missing", "year", "author") == 0
    out = capsys.readouterr().out
    assert "3 books are missing year or authors:" in out
    assert "Delta Green; Handler's Guide" in out and "year, authors" in out
    assert "Add --flag" in out

    run(db_path, "missing", "year", "author", "--every")
    assert "2 books are missing year and authors:" in capsys.readouterr().out


def test_missing_with_filters(db_path, shelf, capsys):
    run(db_path, "missing", "authors", "--has-tag", "TTRPG")
    out = capsys.readouterr().out
    assert "1 book is missing authors:" in out and "Dialect" in out
    run(db_path, "missing", "authors", "--in-line", "Nothing Like It")
    assert "No books match those filters." in capsys.readouterr().out


def test_missing_summary(db_path, shelf, capsys):
    assert run(db_path, "missing") == 0
    out = capsys.readouterr().out
    assert "Empty fields across your 4 books:" in out
    assert "3  authors" in out and "1  volume" in out


def test_unknown_field_is_refused(db_path, shelf, capsys):
    assert run(db_path, "missing", "wordcount") == 1
    assert "no field called 'wordcount'" in capsys.readouterr().err


# ---------------------------------------------------------------- flagging, and closing by itself


def test_flag_then_fill_in_closes_the_flag(db_path, shelf, capsys):
    run(db_path, "missing", "year", "authors", "--flag")
    assert "Review list: 3 added" in capsys.readouterr().out
    run(db_path, "review")
    out = capsys.readouterr().out
    assert "missing: year, authors" in out

    run(db_path, "edit", str(shelf["bare"]), "--year", "2018", "-y")
    run(db_path, "edit", str(shelf["blank"]), "--author", "Kathryn Hymes", "-y")
    capsys.readouterr()
    run(db_path, "review")
    out = capsys.readouterr().out
    assert "Closed 1 'missing' flag: filled in since." in out  # Dialect needed only authors
    with closing(connect(db_path)) as conn:
        assert dict(open_flags(conn)) == {
            shelf["bare"]: "authors",  # year filled, so it's off the list
            shelf["vol"]: "year, authors",
        }
        resolution = conn.execute(
            "SELECT resolution FROM review_flags WHERE book_id = ?", (shelf["blank"],)
        ).fetchone()[0]
    assert resolution == "filled"


def test_flagging_again_widens_instead_of_duplicating(db_path, shelf):
    with closing(connect(db_path)) as conn, conn:
        flag_missing(conn, empty_fields(conn, ["year"]))
        counts = flag_missing(conn, empty_fields(conn, ["year", "publisher"]))
        assert (counts.added, counts.widened, counts.unchanged) == (1, 1, 1)
        assert dict(open_flags(conn)) == {
            shelf["bare"]: "year, publisher",
            shelf["vol"]: "year",
            shelf["blank"]: "publisher",
        }


def test_removing_a_flagged_book_closes_its_flag(db_path, shelf):
    with closing(connect(db_path)) as conn, conn:
        flag_missing(conn, empty_fields(conn, ["year"]))
        conn.execute(
            "UPDATE books SET removed_on = '2026-01-01' WHERE book_id = ?", (shelf["bare"],)
        )
        assert recheck_missing_flags(conn) == 1
        assert [b for b, _ in open_flags(conn)] == [shelf["vol"]]


def test_edit_many_can_choose_by_empty_field(db_path, shelf, capsys):
    assert (
        run(
            db_path,
            "edit-many",
            "--missing",
            "year",
            "--missing",
            "authors",
            "--add-tag",
            "Needs work",
            "-y",
        )
        == 0
    )
    with closing(connect(db_path)) as conn:
        tagged = {
            r[0]
            for r in conn.execute(
                "SELECT book_id FROM book_tags JOIN tags USING (tag_id) WHERE name = 'Needs work'"
            )
        }
    assert tagged == {shelf["bare"], shelf["vol"]}  # both fields empty; Dialect has a year


# ---------------------------------------------------------------- series length


@pytest.fixture
def kaiju(db):
    for vol in (1, 3, 6, 9, 10):
        add_book(db, NewBook(title="Kaiju No. 8", series="Kaiju No. 8", series_index=vol))
    add_book(db, NewBook(title="Kaiju No. 8: Exclusive Edition", series="Kaiju No. 8"))
    db.commit()
    return db


def test_series_defaults_to_the_highest_owned(kaiju):
    (info,) = series_info(kaiju)
    assert (info.volumes, info.status, info.length, info.unnumbered) == (None, None, 10, 1)
    assert info.gaps == [2, 4, 5, 7, 8]


def test_series_length_and_status(kaiju):
    info = set_series_length(kaiju, "kaiju no 8", volumes=16, status="finished")
    assert (info.volumes, info.status, info.length) == (16, "finished", 16)
    assert info.gaps[-3:] == [14, 15, 16]
    info = set_series_length(kaiju, "Kaiju No. 8", status=None)  # length kept
    assert (info.volumes, info.status) == (16, None)
    with pytest.raises(
        ValueError, match=r"you own vol\. 10 of Kaiju No\. 8, so it has at least 10"
    ):
        set_series_length(kaiju, "Kaiju No. 8", volumes=9)
    with pytest.raises(ValueError, match="no series called 'Blue Period'"):
        set_series_length(kaiju, "Blue Period", volumes=3)


def test_series_command(db_path, kaiju, capsys):
    assert run(db_path, "series") == 0
    out = capsys.readouterr().out
    assert "Kaiju No. 8  5 owned: 1, 3, 6, 9, 10 (+1 without a number)  ·  length not set" in out
    assert "missing 2, 4, 5, 7, 8" in out
    assert run(db_path, "series", "Kaiju No. 8", "--volumes", "17", "--ongoing") == 0
    assert "ongoing, 17 so far  ·  missing 2, 4, 5, 7, 8, 11–17" in capsys.readouterr().out
    assert run(db_path, "series", "Kaiju No. 8", "--clear", "volumes") == 0
    assert "ongoing, length not set" in capsys.readouterr().out
    assert run(db_path, "series", "--volumes", "3") == 1
    assert "Name the series" in capsys.readouterr().err


def test_series_length_is_published(kaiju):
    assert json.loads(books_json(kaiju))["series"] == {}  # nothing recorded, nothing listed
    set_series_length(kaiju, "Kaiju No. 8", volumes=16, status="finished")
    add_book(kaiju, NewBook(title="Secret", series="Hidden Series", is_public=False))
    set_series_length(kaiju, "Hidden Series", volumes=2)
    data = json.loads(books_json(kaiju))
    assert data["series"] == {"Kaiju No. 8": {"status": "finished", "volumes": 16}}


def test_numbers_text():
    assert numbers_text([1, 2, 3, 5, 7, 8, 9, 11, 12]) == "1–3, 5, 7–9, 11, 12"
    assert numbers_text([1.0, 2.5, 3.0]) == "1, 2.5, 3"
    assert numbers_text([]) == ""


# ---------------------------------------------------------------- migrations 007 and 008


def test_migration_008_keeps_existing_flags(tmp_path):
    schema = tmp_path / "schema"
    schema.mkdir()
    for path in sorted(SCHEMA_DIR.glob("00[1-7]_*.sql")):
        shutil.copy(path, schema)
    db = tmp_path / "b.db"
    migrations.migrate(db, schema)
    with closing(connect(db)) as conn, conn:
        book_id = add_book(conn, NewBook(title="Dune"))
        conn.execute(
            "INSERT INTO review_flags (book_id, reason, details, resolved_at, resolution) "
            "VALUES (?, 'natural_key_match', 'x', '2026-01-01T00:00:00Z', 'distinct')",
            (book_id,),
        )
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "UPDATE review_flags SET resolution = 'filled' WHERE book_id = ?", (book_id,)
            )
    shutil.copy(SCHEMA_DIR / "008_filled_flags.sql", schema)
    assert migrations.migrate(db, schema) == (7, 8)
    with closing(connect(db)) as conn, conn:
        rows = conn.execute("SELECT reason, resolution FROM review_flags").fetchall()
        assert [tuple(r) for r in rows] == [("natural_key_match", "distinct")]
        conn.execute("UPDATE review_flags SET resolution = 'filled'")  # allowed now
        indexes = {
            r[0]
            for r in conn.execute(
                "SELECT name FROM sqlite_schema WHERE type = 'index' AND tbl_name = 'review_flags'"
            )
        }
    assert {"review_flags_open", "review_flags_book", "review_flags_run"} <= indexes
