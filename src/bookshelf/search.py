"""`bookshelf search`: the same matching rules as the website's search.js, run locally."""

from dataclasses import dataclass, field

from bookshelf.isbn import classify_code, looks_like_isbn
from bookshelf.normalize import genre_key, normalize_text, sort_key


@dataclass
class Result:
    mode: str  # "empty", "isbn", "barcode", "bad-isbn" or "text"
    books: list[dict] = field(default_factory=list)
    isbn: str | None = None
    barcode: str | None = None


def _score(book: dict, tokens: list[str], phrase: str) -> int:
    words = book["key"].split()
    total = 0
    for t in tokens:
        best = 3 if t in words else 2 if any(w.startswith(t) for w in words) else 0
        if not best:
            return 0
        total += best
    title = normalize_text(book["title"])
    return total + (10 if title == phrase else 5 if title.startswith(phrase) else 0)


def search(books: list[dict], query: str) -> Result:
    """Every word of the query must start a word of the book's title, subtitle, line, series
    or authors. Something shaped like an ISBN is looked up exactly instead."""
    raw = query.strip()
    if not raw:
        return Result("empty")
    code = classify_code(raw)
    if code and code.kind == "isbn":
        return Result("isbn", [b for b in books if b.get("isbn") == code.value], code.value)
    if code:  # a UPC or store code
        found = [b for b in books if b.get("barcode") == code.value]
        return Result("barcode", found, barcode=code.value)
    if looks_like_isbn(raw):
        return Result("bad-isbn")
    phrase = normalize_text(raw)
    tokens = phrase.split()
    if not tokens:
        return Result("empty")
    scored = [(s, b) for b in books if (s := _score(b, tokens, phrase))]
    scored.sort(key=lambda sb: (-sb[0], browse_key(sb[1])))  # best first, then A to Z
    return Result("text", [b for _, b in scored])


def label(line: str | None, series: str | None, title: str) -> str:
    """ "DND 3.5; Player's Handbook": how the terminal names a book in one line."""
    return "; ".join(p for p in (line, series, title) if p)


def browse_key(book: dict) -> tuple[str, str, float, str]:
    """The website's A-to-Z order (search.js compareBooks): a line's books together, inside it
    each series in volume order, then titles; a leading "The", "A" or "An" is ignored."""
    line, series, title = (sort_key(book.get(f) or "") for f in ("line", "series", "title"))
    group = line or series or title
    within = (series or title) if line else ""
    return group, within, book.get("volume") or 0, title


def describe(book: dict) -> str:
    """One line per book for the terminal."""
    title = f"{book['title']}: {book['subtitle']}" if book.get("subtitle") else book["title"]
    parts = [title]
    if book.get("line"):
        parts.append(book["line"])
    if book.get("series"):
        vol = book.get("volume")
        vol = f"{vol:g}" if isinstance(vol, float) else vol  # 12.0 -> 12, 2.5 stays
        same = normalize_text(book["series"]) == normalize_text(book["title"])  # manga: "Happiness"
        if vol is None:
            parts.append(book["series"])
        else:
            parts.append(f"vol. {vol}" if same else f"{book['series']}, vol. {vol}")
    if book.get("authors"):
        parts.append(", ".join(book["authors"]))
    extra = [str(x) for x in (book.get("edition"), book.get("format"), book.get("year")) if x]
    if book.get("copies", 1) > 1:
        extra.append(f"{book['copies']} copies")
    if extra:
        parts.append(" · ".join(extra))
    if book.get("contents"):
        parts.append("contains " + " + ".join(book["contents"]))
    return "  —  ".join(parts)


# ---------------------------------------------------------------- genres (tags)


def genre_counts(books: list[dict]) -> list[tuple[str, int]]:
    """Every genre on these books with its number of books, most used first."""
    counts: dict[str, int] = {}
    for b in books:
        for t in b.get("tags", []):
            counts[t] = counts.get(t, 0) + 1
    return sorted(counts.items(), key=lambda tc: (-tc[1], tc[0].casefold()))


def resolve_genres(books: list[dict], wanted: list[str]) -> tuple[list[str], dict[str, list[str]]]:
    """Typed genre names -> the genres as you spelled them in the collection.

    Returns (found, unknown) where unknown maps each name that matched nothing to the genres
    that look close (containing it, or starting the same way), for a "did you mean" hint.
    """
    by_key = {genre_key(name): name for name, _ in genre_counts(books)}
    found: list[str] = []
    unknown: dict[str, list[str]] = {}
    for name in wanted:
        hit = by_key.get(genre_key(name))
        if hit:
            if hit not in found:
                found.append(hit)
            continue
        typed = normalize_text(name)
        unknown[name] = [
            g for k, g in by_key.items() if typed and (typed in k or k.startswith(typed[:3]))
        ][:5]
    return found, unknown


def with_genres(books: list[dict], genres: list[str]) -> list[dict]:
    """Books that have every one of `genres`."""
    want = {genre_key(g) for g in genres}
    return [b for b in books if want <= {genre_key(t) for t in b.get("tags", [])}]


def browse_order(books: list[dict]) -> list[dict]:
    """Books in the website's A-to-Z order."""
    return sorted(books, key=browse_key)
