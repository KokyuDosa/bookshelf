"""Fixes from the 2026-11-28 code review, and the helpers that replaced duplicated logic."""

import json
import shutil
import sqlite3
import subprocess
from contextlib import closing

import pytest

from bookshelf.catalog import NewBook, add_book
from bookshelf.cli import main
from bookshelf.db import connect
from bookshelf.importers.mapping import Mapping
from bookshelf.importers.pipeline import import_file
from bookshelf.isbn import Code, classify_code, parse_barcode
from bookshelf.migrations import discover
from bookshelf.normalize import genre_key, sort_key
from bookshelf.paths import PROJECT_ROOT
from bookshelf.publish import publish
from bookshelf.search import browse_order, label
from tests.test_import import BOOKS, write_export

ANATHEM = "9780061474095"
NODE = shutil.which("node")


def run(db_path, *args):
    return main(["--db", str(db_path), *args])


# ---------------------------------------------------------------- removed books


def test_add_a_removed_books_isbn_says_so(db_path, capsys):
    run(db_path, "add", ANATHEM, "--title", "Anathem", "--offline", "-y")
    run(db_path, "edit", "1", "--remove", "2026-01-02", "-y")
    capsys.readouterr()
    assert run(db_path, "add", ANATHEM, "--title", "Anathem", "--offline", "-y") == 1
    err = capsys.readouterr().err
    assert "That's book #1 (Anathem), marked removed on 2026-01-02." in err
    assert "bookshelf edit 1 --restore" in err


def test_import_row_matching_a_removed_book_is_reported(db_path, tmp_path):
    with closing(connect(db_path)) as conn, conn:
        book_id = add_book(conn, NewBook(title="Feng Shui", isbn="9780786928866"))
        conn.execute("UPDATE books SET removed_on = '2026-01-02' WHERE book_id = ?", (book_id,))
    rows = [dict(BOOKS[0], item_barcode="9780786928866")]
    mapping = Mapping.load(PROJECT_ROOT / "config" / "mappings" / "mystuff2.toml")
    report = import_file(db_path, write_export(tmp_path / "b.csv", rows), mapping)
    assert report.updated == 1
    assert any(
        "which you marked removed on 2026-01-02; it stays removed" in n for n in report.notes
    )


# ---------------------------------------------------------------- review shows the line


def test_review_list_shows_the_line(db_path, capsys):
    with closing(connect(db_path)) as conn, conn:
        book_id = add_book(conn, NewBook(title="Handler's Guide", line="Delta Green"))
        conn.execute(
            "INSERT INTO review_flags (book_id, reason, details) VALUES (?, 'check_title', 'x')",
            (book_id,),
        )
    assert run(db_path, "review") == 0
    assert "Delta Green; Handler's Guide" in capsys.readouterr().out


# ---------------------------------------------------------------- one sort order everywhere

ORDER_BOOKS = [
    {"id": 1, "title": "The Zebra Book", "key": "zebra"},
    {"id": 2, "title": "Monster Manual", "line": "DND 3.5", "key": "mm"},
    {"id": 3, "title": "Apple", "key": "apple"},
    {
        "id": 4,
        "title": "Burnt Offerings",
        "line": "Pathfinder",
        "series": "Runelords",
        "volume": 2,
        "key": "b",
    },
    {
        "id": 5,
        "title": "Remission",
        "line": "Pathfinder",
        "series": "Runelords",
        "volume": 1,
        "key": "r",
    },
    {"id": 6, "title": "Bestiary", "line": "Pathfinder", "key": "best"},
    {"id": 7, "title": "Happiness", "series": "Happiness", "volume": 10, "key": "h10"},
    {"id": 8, "title": "Happiness", "series": "Happiness", "volume": 2, "key": "h2"},
    {"id": 9, "title": "A Dungeon", "key": "dungeon"},
    {"id": 10, "title": "Player's Handbook", "line": "DND 3.5", "key": "phb"},
]


def test_browse_order():
    assert [b["id"] for b in browse_order(ORDER_BOOKS)] == [3, 2, 10, 9, 8, 7, 6, 5, 4, 1]


@pytest.mark.skipif(NODE is None, reason="Node.js not installed")
def test_browse_order_matches_the_website(tmp_path):
    script = tmp_path / "order.mjs"
    site = (PROJECT_ROOT / "site" / "search.js").as_uri()
    script.write_text(
        f'import {{ prepare, compareBooks }} from "{site}";\n'
        f"const books = prepare({json.dumps(ORDER_BOOKS)});\n"
        "console.log(JSON.stringify(books.sort(compareBooks).map(b => b.id)));\n",
        encoding="utf-8",
    )
    out = subprocess.run([NODE, str(script)], capture_output=True, text=True, check=True).stdout
    assert json.loads(out) == [b["id"] for b in browse_order(ORDER_BOOKS)]


def test_csv_uses_the_same_order(db):
    for title, line in (("Zebra", None), ("Monster Manual", "DND 3.5"), ("Apple", None)):
        add_book(db, NewBook(title=title, line=line))
    from bookshelf.export import books_csv

    titles = [row.split(",")[1] for row in books_csv(db).splitlines()[1:]]
    assert titles == ["Apple", "Monster Manual", "Zebra"]  # the line sorts among the titles


# ---------------------------------------------------------------- publish pushes waiting commits


def git(*args, cwd):
    return subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, text=True
    ).stdout


@pytest.fixture
def repo(tmp_path):
    remote, work = tmp_path / "remote.git", tmp_path / "repo"
    git("init", "-q", "--bare", "-b", "main", str(remote), cwd=tmp_path)
    git("init", "-q", "-b", "main", str(work), cwd=tmp_path)
    for key, value in (
        ("user.name", "T"),
        ("user.email", "t@example.com"),
        ("commit.gpgsign", "false"),
    ):
        git("config", key, value, cwd=work)
    (work / "README.md").write_text("x")
    git("add", ".", cwd=work)
    git("commit", "-q", "-m", "start", cwd=work)
    git("remote", "add", "origin", str(remote), cwd=work)
    git("push", "-q", "-u", "origin", "main", cwd=work)
    return work


def test_publish_pushes_commits_left_on_this_computer(seeded_path, repo):
    said = []
    assert publish(seeded_path, repo, run_tests=False, push=False, say=said.append) is True
    assert "Update collection" not in git("log", "--oneline", "origin/main", cwd=repo)
    asked = []
    assert (
        publish(
            seeded_path,
            repo,
            run_tests=False,
            confirm=lambda q: asked.append(q) or True,
            say=said.append,
        )
        is False
    )
    assert asked == ["1 commit on this computer isn't on GitHub yet. Push now?"]
    assert said[-1] == "Pushed 1 commit. GitHub rebuilds the site in a minute or two."
    assert "Update collection" in git("log", "--oneline", "origin/main", cwd=repo)


def test_publish_leaves_waiting_commits_when_declined_or_no_push(seeded_path, repo):
    publish(seeded_path, repo, run_tests=False, push=False, say=lambda s: None)
    said = []
    publish(seeded_path, repo, run_tests=False, confirm=lambda q: False, say=said.append)
    assert said[-1] == "Not pushed. Push later with: git push"
    asked = []
    publish(
        seeded_path,
        repo,
        run_tests=False,
        push=False,
        confirm=lambda q: asked.append(q) or True,
        say=said.append,
    )
    assert asked == []  # --no-push never pushes
    assert "Update collection" not in git("log", "--oneline", "origin/main", cwd=repo)


# ---------------------------------------------------------------- a database newer than the code


def test_newer_database_is_refused(db_path, capsys):
    latest = discover()[-1][0]
    with closing(sqlite3.connect(db_path)) as conn:
        conn.execute(f"PRAGMA user_version = {latest + 1}")
    assert run(db_path, "search", "anything") == 1
    err = capsys.readouterr().err
    assert f"schema version {latest + 1}, newer than this copy of bookshelf knows ({latest})" in err


# ---------------------------------------------------------------- the shared helpers


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("978-0-06-147409-5", Code("isbn", ANATHEM)),
        ("0061474096", Code("isbn", ANATHEM)),  # ISBN-10
        ("9780061474095 51995", Code("isbn", ANATHEM)),  # scanned price add-on
        ("070004004007", Code("barcode", "0070004004007")),  # UPC-A
        ("96385074", Code("barcode", "96385074")),  # EAN-8
        ("9780061474096", None),  # bad check digit
        ("hello", None),
    ],
)
def test_classify_code(text, expected):
    assert classify_code(text) == expected


def test_parse_barcode():
    assert parse_barcode("070004004007") == "0070004004007"
    with pytest.raises(ValueError, match="is an ISBN; use --isbn"):
        parse_barcode(ANATHEM)
    with pytest.raises(ValueError, match="isn't a UPC or EAN barcode"):
        parse_barcode("1234")


def test_small_helpers():
    assert label("DND 3.5", None, "Monster Manual") == "DND 3.5; Monster Manual"
    assert label(None, "Happiness", "Happiness") == "Happiness; Happiness"
    assert [genre_key(g) for g in ("Graphic novels", "Biographies", "Class", "Math")] == [
        "graphic novel",
        "biography",
        "class",
        "math",
    ]
    assert [sort_key(t) for t in ("The Hobbit", "A", "!!!")] == ["hobbit", "a", ""]
