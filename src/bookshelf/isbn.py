"""ISBN cleaning, validation and conversion. Contracts: Schema Workbook, "Helper contracts"."""

import re
from dataclasses import dataclass
from typing import Literal

DIGITS = frozenset("0123456789")
DASHES = frozenset("-\u2010\u2011\u2012\u2013\u2014\u2015\u2212")  # - ‐ ‑ ‒ – — ― −
LABEL = re.compile(r"^ISBN(?:-?1[03])?:?", re.IGNORECASE)
SCIENTIFIC = re.compile(r"^\d(?:\.\d+)?E\+?\d+$")

REASONS = ("empty", "bad_characters", "wrong_length", "bad_check_digit", "bad_prefix")


class InvalidISBN(ValueError):
    def __init__(self, raw: str, reason: str, hint: str = "") -> None:
        assert reason in REASONS, reason
        self.raw = raw
        self.reason = reason
        super().__init__(f"{reason}: {raw!r}" + (f" ({hint})" if hint else ""))


def clean(raw: str) -> str:
    """Strip an ISBN label, whitespace and dashes; uppercase. Does not validate."""
    s = raw
    while True:  # repeat until stable, so clean(clean(x)) == clean(x)
        nxt = "".join(ch for ch in s if not ch.isspace() and ch not in DASHES).upper()
        nxt = LABEL.sub("", nxt)
        if nxt == s:
            return s
        s = nxt


def _check10(first9: str) -> str:
    total = sum(w * int(d) for w, d in zip(range(10, 1, -1), first9, strict=True))
    c = (11 - total % 11) % 11
    return "X" if c == 10 else str(c)


def _check13(first12: str) -> str:
    total = sum((1 if i % 2 == 0 else 3) * int(d) for i, d in enumerate(first12))
    return str((10 - total % 10) % 10)


def is_valid_isbn10(s: str) -> bool:
    return (
        len(s) == 10
        and set(s[:9]) <= DIGITS
        and (s[9] in DIGITS or s[9] == "X")
        and _check10(s[:9]) == s[9]
    )


def is_valid_isbn13(s: str) -> bool:
    return (
        len(s) == 13 and set(s) <= DIGITS and s[:3] in ("978", "979") and _check13(s[:12]) == s[12]
    )


def to_isbn13(raw: str) -> str:
    """Any written form of an ISBN-10 or ISBN-13 -> the canonical 13-digit string."""
    s = clean(raw)
    if not s:
        raise InvalidISBN(raw, "empty")
    if SCIENTIFIC.match(s):
        raise InvalidISBN(
            raw, "bad_characters", "scientific notation: a spreadsheet turned it into a number"
        )
    if not set(s) <= DIGITS | {"X"} or ("X" in s and not (len(s) == 10 and s.index("X") == 9)):
        raise InvalidISBN(raw, "bad_characters")
    if len(s) == 10:
        if not is_valid_isbn10(s):
            raise InvalidISBN(raw, "bad_check_digit")
        core = "978" + s[:9]
        return core + _check13(core)
    if len(s) == 13:
        if s[:3] not in ("978", "979"):
            raise InvalidISBN(raw, "bad_prefix", "an ISBN-13 starts with 978 or 979")
        if not is_valid_isbn13(s):
            raise InvalidISBN(raw, "bad_check_digit")
        return s
    hint = "leading zero lost in a spreadsheet?" if len(s) == 9 else f"{len(s)} characters"
    raise InvalidISBN(raw, "wrong_length", hint)


def to_isbn10(isbn13: str) -> str | None:
    """ISBN-13 -> ISBN-10, or None for 979 ISBNs, which have no ISBN-10."""
    if len(clean(isbn13)) != 13:
        raise InvalidISBN(isbn13, "wrong_length", "to_isbn10 needs an ISBN-13")
    s = to_isbn13(isbn13)  # raises with the right reason if it isn't valid
    if s.startswith("979"):
        return None
    return s[3:12] + _check10(s[3:12])


def looks_like_isbn(text: str) -> bool:
    """Shape only (no check digit): decides whether a search box query is an ISBN lookup."""
    s = clean(text)
    if len(s) == 13:
        return set(s) <= DIGITS
    if len(s) == 10:
        return set(s[:9]) <= DIGITS and (s[9] in DIGITS or s[9] == "X")
    return False


# ---------------------------------------------------------------- other barcodes


def _gtin_ok(digits: str) -> bool:
    """The GS1 mod-10 check used by EAN-13, UPC-A and EAN-8 (and ISBN-13)."""
    body, check = digits[:-1], int(digits[-1])
    total = sum(int(d) * (3 if i % 2 == 0 else 1) for i, d in enumerate(reversed(body)))
    return (10 - total % 10) % 10 == check


def clean_scan(text: str) -> str:
    """What a scanner typed, minus spacing and a price add-on.

    Book barcodes often carry a 5-digit price add-on (or 2 digits on magazines), and some
    scanners append it: "9780786928866 51995" -> "9780786928866".
    """
    s = "".join(c for c in text if not c.isspace() and c not in "-–")
    if s.isdigit():
        for main in (13, 12):
            if len(s) in (main + 2, main + 5) and _gtin_ok(s[:main]):
                return s[:main]
    return s


def canonical_barcode(text: str) -> str | None:
    """A valid EAN-13, UPC-A or EAN-8 as stored: UPC-A gets a leading 0 (it *is* an EAN-13
    starting with 0), so "012345678905" and "0012345678905" are the same barcode.
    None for anything else. An ISBN-13 passes too; callers check for an ISBN first."""
    s = clean_scan(text)
    if not s.isdigit() or len(s) not in (8, 12, 13):
        return None
    code = "0" + s if len(s) == 12 else s
    return code if _gtin_ok(code) else None


@dataclass(frozen=True)
class Code:
    """What a typed or scanned code turned out to be."""

    kind: Literal["isbn", "barcode"]
    value: str  # an ISBN-13, or a barcode as canonical_barcode gives it


def classify_code(text: str) -> Code | None:
    """An ISBN (any form, with or without a scanned price add-on), else another valid
    barcode (UPC-A, EAN-13, EAN-8), else None. The one place that decides between them."""
    code = canonical_barcode(text)
    try:
        return Code("isbn", to_isbn13(code if code and code[:3] in ("978", "979") else text))
    except InvalidISBN:
        return Code("barcode", code) if code else None


def parse_barcode(raw: str) -> str:
    """A barcode that isn't an ISBN, as stored. ValueError otherwise (for --barcode options)."""
    code = classify_code(raw)
    if code is None:
        raise ValueError(f"{raw!r} isn't a UPC or EAN barcode (8, 12 or 13 digits, check digit)")
    if code.kind == "isbn":
        raise ValueError(f"{raw!r} is an ISBN; use --isbn for it")
    return code.value
