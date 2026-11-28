"""Genre suggestions: Open Library subjects -> genres (tags) you already use. Never new ones."""

import sqlite3
import tomllib
from collections.abc import Sequence
from pathlib import Path

from bookshelf.normalize import genre_key, normalize_text
from bookshelf.paths import PROJECT_ROOT

ALIASES_FILE = PROJECT_ROOT / "config" / "genre_aliases.toml"


def _forms(text: str) -> list[str]:
    """The ways a subject can name a genre: whole, before "--", before a comma; each also
    without a plural ending ("graphic novels" -> "graphic novel", "biographies" -> "biography")."""
    parts = (text, text.split("--", 1)[0], text.split(",", 1)[0])
    forms: list[str] = []
    for p in parts:
        for f in (normalize_text(p), genre_key(p)):
            if f and f not in forms:
                forms.append(f)
    return forms


class GenreMatcher:
    def __init__(self, allowed: list[str], aliases: dict[str, str] | None = None):
        """allowed: genre names; the only names suggest() will ever return."""
        self.by_key: dict[str, str] = {}
        for name in allowed:
            for key in (normalize_text(name), genre_key(name)):
                self.by_key.setdefault(key, name)
        self.aliases: dict[str, str] = {}
        for subject, genre in (aliases or {}).items():
            target = self.by_key.get(normalize_text(genre)) or self.by_key.get(genre_key(genre))
            if target:  # an alias to a genre you don't use is ignored
                for key in (normalize_text(subject), genre_key(subject)):
                    self.aliases[key] = target

    def suggest(self, subjects: list[str]) -> list[str]:
        found: list[str] = []
        for subject in subjects:
            for form in _forms(subject):
                genre = self.aliases.get(form) or self.by_key.get(form)
                if genre:
                    if genre not in found:
                        found.append(genre)
                    break
        return found

    def new_genres(self, subjects: list[str], have: list[str]) -> list[str]:
        """Suggestions for a book that already has the genres `have`, minus those."""
        held = {genre_key(g) for g in have}
        return [g for g in self.suggest(subjects) if genre_key(g) not in held]


def load_aliases(path: Path = ALIASES_FILE) -> dict[str, str]:
    if not path.exists():
        return {}
    return dict(tomllib.loads(path.read_text(encoding="utf-8")).get("aliases", {}))


def matcher_for(
    conn: sqlite3.Connection, extra: Sequence[str] = (), path: Path = ALIASES_FILE
) -> GenreMatcher:
    """Genres in use (a tag on at least one book), plus `extra` (a session's --tag values)."""
    used = [
        name
        for (name,) in conn.execute(
            "SELECT t.name FROM tags t WHERE EXISTS "
            "(SELECT 1 FROM book_tags bt WHERE bt.tag_id = t.tag_id) ORDER BY t.name"
        )
    ]
    return GenreMatcher([*extra, *used], load_aliases(path))
