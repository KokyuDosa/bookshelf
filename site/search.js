// Search logic for the phone page. Pure functions, no DOM, so Node can test them.
// normalizeText must give the same result as bookshelf.normalize.normalize_text in Python:
// tests/test_site_js.py checks the two against shared and randomly generated cases.

const APOSTROPHES = new Set(["'", "’", "‘", "ʼ"]);
const LETTER_OR_DIGIT = /[\p{L}\p{N}]/u;
const DROPPED_MARK = /[\p{Mn}\p{Me}]/u;

// Python's str.casefold() goes further than toLowerCase() for a few letters.
function caseFold(s) {
  return s.toLowerCase().replace(/ß/g, "ss").replace(/ς/g, "σ").replace(/ſ/g, "s");
}

export function normalizeText(s) {
  const folded = caseFold(s.replace(/&/g, " and ")).normalize("NFKD");
  let out = "";
  for (const ch of folded) {
    if (APOSTROPHES.has(ch) || DROPPED_MARK.test(ch)) continue;
    out += LETTER_OR_DIGIT.test(ch) ? ch : " ";
  }
  return out.split(" ").filter(Boolean).join(" ");
}

// ---------------------------------------------------------------- ISBN

export function cleanIsbn(text) {
  return text.replace(/^\s*isbn(?:-?1[03])?:?/i, "").replace(/[\s\-‐-―−]/g, "").toUpperCase();
}

export function looksLikeIsbn(text) {
  const s = cleanIsbn(text);
  return /^\d{13}$/.test(s) || /^\d{9}[\dX]$/.test(s);
}

function check13(first12) {
  let total = 0;
  for (let i = 0; i < 12; i++) total += Number(first12[i]) * (i % 2 === 0 ? 1 : 3);
  return String((10 - (total % 10)) % 10);
}

function check10(first9) {
  let total = 0;
  for (let i = 0; i < 9; i++) total += Number(first9[i]) * (10 - i);
  const c = (11 - (total % 11)) % 11;
  return c === 10 ? "X" : String(c);
}

// Returns the ISBN-13, or null when the check digit or prefix is wrong.
export function toIsbn13(text) {
  const s = cleanIsbn(text);
  if (/^\d{9}[\dX]$/.test(s)) {
    if (check10(s.slice(0, 9)) !== s[9]) return null;
    const core = "978" + s.slice(0, 9);
    return core + check13(core);
  }
  if (/^(978|979)\d{10}$/.test(s) && check13(s.slice(0, 12)) === s[12]) return s;
  return null;
}

// ---------------------------------------------------------------- other barcodes
// The same rules as Python's isbn.clean_scan and canonical_barcode.

function gtinOk(digits) {
  let total = 0;
  const body = digits.slice(0, -1);
  for (let i = 0; i < body.length; i++) {
    total += Number(body[body.length - 1 - i]) * (i % 2 === 0 ? 3 : 1);
  }
  return (10 - (total % 10)) % 10 === Number(digits[digits.length - 1]);
}

// What a scanner typed, minus spacing and a 2- or 5-digit price add-on.
export function cleanScan(text) {
  const s = text.replace(/[\s\-–]/g, "");
  if (/^\d+$/.test(s)) {
    for (const main of [13, 12]) {
      if ((s.length === main + 2 || s.length === main + 5) && gtinOk(s.slice(0, main))) return s.slice(0, main);
    }
  }
  return s;
}

// A valid EAN-13, UPC-A (stored with a leading 0) or EAN-8, else null.
export function canonicalBarcode(text) {
  const s = cleanScan(text);
  if (!/^\d+$/.test(s) || ![8, 12, 13].includes(s.length)) return null;
  const code = s.length === 12 ? "0" + s : s;
  return gtinOk(code) ? code : null;
}

// ---------------------------------------------------------------- search

// Each word of the query must be the start of some word in the book's key, so
// "hob tolk" finds "The Hobbit" by Tolkien and "dnd 3.5 mon" finds Monster Manual.
export function prepare(books) {
  for (const b of books) {
    b._words = b.key.split(" ");
    b._title = normalizeText(b.title);
    b._sort = sortKey(b.title);
    b._seriesSort = b.series ? sortKey(b.series) : "";
    b._lineSort = b.line ? sortKey(b.line) : "";
  }
  return books;
}

// Like Python's title_key: one leading article dropped, so "The Strange RPG" sorts under S.
function sortKey(text) {
  const key = normalizeText(text);
  const [first, ...rest] = key.split(" ");
  return ["the", "a", "an"].includes(first) && rest.length ? rest.join(" ") : key;
}

function score(book, tokens, phrase) {
  let total = 0;
  for (const t of tokens) {
    let best = 0;
    for (const w of book._words) {
      if (w === t) { best = 3; break; }
      if (w.startsWith(t)) best = 2;
    }
    if (!best) return 0;
    total += best;
  }
  if (book._title === phrase) total += 10;
  else if (book._title.startsWith(phrase)) total += 5;
  return total;
}

export function search(books, query) {
  const raw = query.trim();
  if (!raw) return { mode: "empty", results: [] };
  const code = canonicalBarcode(raw); // also drops a scanned price add-on
  const isbn = toIsbn13(code && /^97[89]/.test(code) ? code : raw);
  if (isbn) return { mode: "isbn", isbn, results: books.filter(b => b.isbn === isbn) };
  if (code) return { mode: "barcode", barcode: code, results: books.filter(b => b.barcode === code) };
  if (looksLikeIsbn(raw)) return { mode: "bad-isbn", results: [] };
  const phrase = normalizeText(raw);
  const tokens = phrase.split(" ").filter(Boolean);
  if (!tokens.length) return { mode: "empty", results: [] };
  const hits = [];
  for (const b of books) {
    const s = score(b, tokens, phrase);
    if (s) hits.push([s, b]);
  }
  hits.sort((a, b) => b[0] - a[0] || compareBooks(a[1], b[1]));
  return { mode: "text", results: hits.map(h => h[1]) };
}

// Browse order: a product line's books together, inside it each series together and in
// volume order, then by title. Python's books_csv sorts the same way.
export function compareBooks(a, b) {
  const ga = a._lineSort || a._seriesSort || a._sort, gb = b._lineSort || b._seriesSort || b._sort;
  if (ga !== gb) return ga.localeCompare(gb);
  const ka = a._lineSort ? a._seriesSort || a._sort : "", kb = b._lineSort ? b._seriesSort || b._sort : "";
  if (ka !== kb) return ka.localeCompare(kb);
  if ((a.volume ?? 0) !== (b.volume ?? 0)) return (a.volume ?? 0) - (b.volume ?? 0);
  return a._sort.localeCompare(b._sort);
}

// ---------------------------------------------------------------- grouping
// The list shows a product line as one entry (tap it to see only that line) and a numbered
// series as one entry with a tile per volume. Pure functions, so Node can test them.

const seriesKey = b => `${b.line ?? ""}\u0000${b.series}`;

function seriesEntry(books, series, hits) {
  const b = books[0];
  return { kind: "series", key: `s:${seriesKey(b)}`, name: b.series, line: b.line ?? null, books,
    info: series[b.series] || {}, hits: hits ?? null };
}

// A series becomes one entry when you own two or more of it, or when you've recorded that it
// has more than one volume (so a single volume still shows where it sits).
function groupsSeries(books, series) {
  return books.length >= 2 || (series[books[0].series]?.volumes ?? 0) > 1;
}

// For a list already in browse order (compareBooks). With collapseLines, a line with two or
// more books becomes one "line" entry; the rest are "series" and "book" entries.
export function groupEntries(books, { collapseLines = true, series = {} } = {}) {
  const out = [];
  let i = 0;
  while (i < books.length) {
    const b = books[i];
    if (collapseLines && b.line) {
      let j = i;
      while (j < books.length && books[j].line === b.line) j++;
      if (j - i >= 2) {
        out.push({ kind: "line", key: `l:${b.line}`, name: b.line, books: books.slice(i, j) });
        i = j;
        continue;
      }
    }
    if (b.series) {
      let j = i;
      while (j < books.length && books[j].series === b.series && books[j].line === b.line) j++;
      const run = books.slice(i, j);
      if (groupsSeries(run, series)) {
        out.push(seriesEntry(run, series));
        i = j;
        continue;
      }
    }
    out.push({ kind: "book", key: `b:${b.id}`, book: b });
    i++;
  }
  return out;
}

// For search results, best first. Each series appears once, where its best match was, with
// every volume in `pool` and the matching ones in `hits`. Lines stay as separate books.
export function groupResults(results, pool, { series = {} } = {}) {
  const members = new Map();
  for (const b of pool) {
    if (!b.series) continue;
    const k = seriesKey(b);
    if (!members.has(k)) members.set(k, []);
    members.get(k).push(b);
  }
  const hitsBy = new Map();
  for (const b of results) {
    if (!b.series) continue;
    const k = seriesKey(b);
    if (!hitsBy.has(k)) hitsBy.set(k, new Set());
    hitsBy.get(k).add(b.id);
  }
  const out = [];
  const done = new Set();
  for (const b of results) {
    const k = b.series ? seriesKey(b) : null;
    if (k && done.has(k)) continue;
    const all = k ? [...members.get(k)].sort(compareBooks) : null;
    if (all && groupsSeries(all, series)) {
      done.add(k);
      out.push(seriesEntry(all, series, hitsBy.get(k)));
    } else {
      out.push({ kind: "book", key: `b:${b.id}`, book: b });
    }
  }
  return out;
}

// The tiles for a series: 1 up to its length (the length you recorded, or else the highest
// volume you own), each owned or not, plus any in-between volumes you own (2.5).
export function seriesTiles(books, info = {}) {
  const nums = [...new Set(books.map(b => b.volume).filter(v => v != null))].sort((a, b) => a - b);
  const whole = new Set(nums.filter(Number.isInteger));
  const highest = nums.length ? Math.floor(nums[nums.length - 1]) : 0;
  const length = Math.max(info.volumes || 0, highest);
  const tiles = [];
  for (let n = 1; n <= length; n++) tiles.push({ n, owned: whole.has(n) });
  for (const v of nums) if (!Number.isInteger(v) || v < 1) tiles.push({ n: v, owned: true });
  tiles.sort((a, b) => a.n - b.n);
  const unnumbered = books.filter(b => b.volume == null).length;
  const missing = tiles.filter(t => !t.owned).length;
  let text;
  if (!nums.length) text = `${books.length} books`;
  else if (info.volumes) text = `${nums.length} of ${length}${info.status === "ongoing" ? " so far" : ""}`;
  else if (!missing) text = length > 1 ? `Vol. 1–${length}` : "Vol. 1";
  else text = `${nums.length} of vols 1–${highest}`;
  return { tiles, text, status: info.status ?? null, ongoing: info.status === "ongoing",
    owned: nums.length, missing, unnumbered };
}

// "42 books · 2 series · 2001–2007" for a line entry.
export function lineSummary(books) {
  const series = new Set(books.filter(b => b.series).map(b => b.series));
  const years = books.map(b => b.year).filter(Boolean);
  const parts = [`${books.length} book${books.length === 1 ? "" : "s"}`];
  if (series.size) parts.push(`${series.size} series`);
  if (years.length) {
    const lo = Math.min(...years), hi = Math.max(...years);
    parts.push(lo === hi ? String(lo) : `${lo}–${hi}`);
  }
  return parts.join(" · ");
}

// Lines for the picker: name and count, A to Z, with a heading over lines that share their
// first word ("DND 2.x", "DND 3.5" under "DND").
export function lineChoices(books) {
  const counts = new Map();
  for (const b of books) if (b.line) counts.set(b.line, (counts.get(b.line) || 0) + 1);
  const lines = [...counts].map(([name, count]) => ({ name, count, sort: sortKey(name) }))
    .sort((a, b) => a.sort.localeCompare(b.sort));
  const first = l => l.sort.split(" ")[0];
  const shared = new Map();
  for (const l of lines) shared.set(first(l), (shared.get(first(l)) || 0) + 1);
  let last = null;
  return lines.map(l => {
    const family = shared.get(first(l)) > 1 ? first(l) : null;
    const heading = family && family !== last ? l.name.split(/\s+/)[0] : null;
    last = family;
    return { name: l.name, count: l.count, heading };
  });
}

const ROMAN = ["", "i", "ii", "iii", "iv", "v", "vi", "vii", "viii", "ix", "x", "xi", "xii"];

// "Vol. 3", or "Vol. 3 · Hordes of the Abyss" when the title says more than the series and its
// number: "Kaiju No. 8 ③" is just vol. 3, "Fiendish Codex I: Hordes of the Abyss" keeps its name.
export function volumeLabel(b, seriesName) {
  if (b.volume == null) return b.title;
  const n = String(b.volume);
  const words = seriesName.split(/[^\p{L}\p{N}]+/u).filter(Boolean).map(w => w.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
  const numbers = [n, ROMAN[b.volume] ?? null].filter(Boolean).join("|");
  const pattern = new RegExp(
    `^\\W*${words.join("[^\\p{L}\\p{N}]+")}(?:[^\\p{L}\\p{N}]+(?:vol(?:ume)?\\.?\\s*)?(?:${numbers}))?(?![\\p{L}\\p{N}])[\\s:;,.\\-–—]*`,
    "iu");
  let rest = words.length ? b.title.replace(pattern, "") : b.title;
  if (normalizeText(rest) === normalizeText(n)) rest = ""; // "③" is 3
  if (rest === b.title && normalizeText(rest) === normalizeText(seriesName)) rest = "";
  const title = b.subtitle && rest ? `${rest}: ${b.subtitle}` : rest || b.subtitle || "";
  return title ? `Vol. ${n} · ${title}` : `Vol. ${n}`;
}

// Genres for the picker: name and count, A to Z.
export function genreChoices(books) {
  const counts = new Map();
  for (const b of books) for (const t of b.tags || []) counts.set(t, (counts.get(t) || 0) + 1);
  return [...counts].map(([name, count]) => ({ name, count, heading: null }))
    .sort((a, b) => sortKey(a.name).localeCompare(sortKey(b.name)));
}

// The choices whose name has a word starting with what was typed ("sci" finds Science Fiction,
// "fic" too), best first: a whole-name match, then a name that starts with it. Searches offer
// at most `limit` of them, and only once `min` letters are typed.
export function matchingNames(choices, typed, { min = 3, limit = 3 } = {}) {
  const t = normalizeText(typed);
  if (t.length < min) return [];
  const rank = c => {
    const n = normalizeText(c.name);
    if (n === t) return 0;
    if (n.startsWith(t)) return 1;
    const words = n.split(" ");
    return words.some((_, i) => words.slice(i).join(" ").startsWith(t)) ? 2 : -1;
  };
  return choices.map(c => [rank(c), c]).filter(([r]) => r >= 0)
    .sort((a, b) => a[0] - b[0]).slice(0, limit).map(([, c]) => c);
}
