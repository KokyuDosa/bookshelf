// Grouping for the website's list: lines and series as one entry each, and series tiles.
// Run by tests/test_site_js.py; exits non-zero on the first failure.
import assert from "node:assert/strict";
import {
  compareBooks, genreChoices, groupEntries, groupResults, lineChoices, lineSummary, matchingNames,
  prepare, search, seriesTiles, volumeLabel,
} from "../../site/search.js";

const book = (id, title, extra = {}) => ({ id, title, key: title.toLowerCase(), copies: 1, ...extra });
const books = prepare([
  book(1, "Apple"),
  book(2, "Monster Manual", { line: "DND 3.5", series: "Monster Manual", volume: 1, year: 2003 }),
  book(3, "Monster Manual 3", { line: "DND 3.5", series: "Monster Manual", volume: 3, year: 2004 }),
  book(4, "Draconomicon", { line: "DND 3.5", year: 2003 }),
  book(5, "Kaiju No. 8 ①", { series: "Kaiju No. 8", volume: 1, key: "kaiju no 8 1 vol 1" }),
  book(6, "Kaiju No. 8 ⑨", { series: "Kaiju No. 8", volume: 9, key: "kaiju no 8 9 vol 9" }),
  book(7, "Core Rulebook", { line: "Cyberpunk Red" }),
  book(8, "Lonely Volume", { series: "Lonely", volume: 2 }),
  book(9, "Recorded", { series: "Recorded", volume: 1 }),
]).sort(compareBooks);
const series = { "Recorded": { volumes: 4, status: "ongoing" } };

// the A-to-Z list
const all = groupEntries(books, { series });
assert.deepEqual(all.map(e => [e.kind, e.name ?? e.book.title]), [
  ["book", "Apple"],
  ["book", "Core Rulebook"],    // a line with one book stays a book
  ["line", "DND 3.5"],
  ["series", "Kaiju No. 8"],
  ["book", "Lonely Volume"],    // one volume, no length recorded
  ["series", "Recorded"],       // one volume, but the series has 4
]);
assert.equal(all[2].books.length, 3);

// inside a line: its series grouped, lines not collapsed
const inLine = groupEntries(books.filter(b => b.line === "DND 3.5"), { collapseLines: false, series });
assert.deepEqual(inLine.map(e => [e.kind, e.name ?? e.book.title]), [
  ["book", "Draconomicon"],
  ["series", "Monster Manual"],
]);

// search results: a series appears once, with every volume and the matching ones marked
const hits = search(books, "kaiju 9").results;
const grouped = groupResults(hits, books, { series });
assert.equal(grouped.length, 1);
assert.equal(grouped[0].kind, "series");
assert.deepEqual(grouped[0].books.map(b => b.id), [5, 6]);
assert.deepEqual([...grouped[0].hits], [6]);

// tiles
let t = seriesTiles(books.filter(b => b.series === "Kaiju No. 8"));
assert.equal(t.text, "2 of vols 1–9");
assert.deepEqual(t.tiles.filter(x => x.owned).map(x => x.n), [1, 9]);
assert.equal(t.tiles.length, 9);
t = seriesTiles(books.filter(b => b.series === "Kaiju No. 8"), { volumes: 16, status: "finished" });
assert.equal(t.text, "2 of 16");
assert.equal(t.tiles.length, 16);
assert.equal(t.status, "finished");
t = seriesTiles([{ volume: 1 }, { volume: 2 }, { volume: 3 }], { volumes: 5, status: "ongoing" });
assert.equal(t.text, "3 of 5 so far");
assert.equal(t.ongoing, true);
t = seriesTiles([{ volume: 1 }, { volume: 2 }, { volume: 2.5 }, { volume: null }]);
assert.equal(t.text, "Vol. 1–2");
assert.deepEqual(t.tiles.map(x => x.n), [1, 2, 2.5]);
assert.equal(t.unnumbered, 1);

// a line's summary and the picker
assert.equal(lineSummary(books.filter(b => b.line === "DND 3.5")), "3 books · 1 series · 2003–2004");
const choices = lineChoices(prepare([
  book(1, "a", { line: "DND 3.5" }), book(2, "b", { line: "DND 2.x" }), book(3, "c", { line: "HEX" }),
  book(4, "d", { line: "DND 3.5" }),
]));
assert.deepEqual(choices, [
  { name: "DND 2.x", count: 1, heading: "DND" },
  { name: "DND 3.5", count: 2, heading: null },
  { name: "HEX", count: 1, heading: null },
]);

// volume labels
const label = (title, s, volume) => volumeLabel({ title, volume }, s);
assert.equal(label("Kaiju No. 8 ③", "Kaiju No. 8", 3), "Vol. 3");
assert.equal(label("Fiendish Codex II: Tyrants of the Nine Hells", "Fiendish Codex", 2),
  "Vol. 2 · Tyrants of the Nine Hells");
assert.equal(label("Happiness", "Happiness", 10), "Vol. 10");
assert.equal(label("Burnt Offerings", "Rise of the Runelords", 2), "Vol. 2 · Burnt Offerings");
assert.equal(label("Kaiju No. 80", "Kaiju No. 8", 3), "Vol. 3 · Kaiju No. 80");

// genres for the picker, and what a search offers
const genres = genreChoices([
  { tags: ["Science Fiction", "Manga"] }, { tags: ["Science"] }, { tags: ["Manga"] }, {},
]);
assert.deepEqual(genres.map(g => [g.name, g.count]), [["Manga", 2], ["Science", 1], ["Science Fiction", 1]]);
assert.deepEqual(matchingNames(genres, "manga").map(g => g.name), ["Manga"]);
assert.deepEqual(matchingNames(genres, "sci").map(g => g.name), ["Science", "Science Fiction"]);
assert.deepEqual(matchingNames(genres, "fic").map(g => g.name), ["Science Fiction"]); // a later word
assert.deepEqual(matchingNames(genres, "sc"), []); // too short to offer in a search
assert.deepEqual(matchingNames(genres, "s", { min: 1, limit: Infinity }).length, 2);
assert.deepEqual(matchingNames(genres, "xyz"), []);

console.log("ok");
