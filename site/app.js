import {
  compareBooks, genreChoices, groupEntries, groupResults, lineChoices, lineSummary, matchingNames,
  normalizeText, prepare, search, seriesTiles, volumeLabel,
} from "./search.js";

const PAGE_SIZE = 60; // entries; a series or a line counts as one
const $ = sel => document.querySelector(sel);
const input = $("#q");
const statusBox = $("#status");
const list = $("#results");
const moreButton = $("#more");
const filterBox = $("#filters");
const picker = $("#picker");
const pickerTitle = $("#picker-title");
const pickerFind = $("#picker-find");
const pickerList = $("#picker-list");

let books = [];
let seriesInfo = {}; // {"Kaiju No. 8": {volumes: 16, status: "finished"}}
let entries = [];
let shown = 0;
let mode = "cards"; // "rows" inside a line: compact rows, as in the line's own list
let activeTag = null;
let activeLine = null;
const open = new Set(); // keys of the series and rows you've opened
let autoOpened = []; // series a search opened, closed again by the next search

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text != null) node.textContent = text;
  return node;
}

function button(className, text) {
  const b = el("button", className, text);
  b.type = "button";
  return b;
}

function plural(n, word) {
  return `${n.toLocaleString()} ${word}${n === 1 ? "" : "s"}`;
}

function editionLabel(edition) {
  return /^\d+(st|nd|rd|th)$/i.test(edition) ? `${edition} edition` : edition;
}

const volumeText = v => String(v);

// ---------------------------------------------------------------- covers

function cover(b, className = "cover") {
  if (!b?.cover) return el("span", `${className} ph`);
  const img = el("img", className);
  img.src = b.cover;
  img.alt = "";
  img.loading = "lazy";
  img.decoding = "async";
  img.addEventListener("error", () => img.replaceWith(el("span", `${className} ph`)));
  return img;
}

// Up to three covers fanned out, the ones with pictures first.
function fan(group, className = "fan") {
  const box = el("span", className);
  box.setAttribute("aria-hidden", "true");
  const picks = [...group.filter(b => b.cover), ...group.filter(b => !b.cover)].slice(0, 3);
  picks.reverse().forEach((b, i) => {
    const c = cover(b, "cover");
    c.style.setProperty("--i", String(picks.length - 1 - i));
    box.append(c);
  });
  return box;
}

const chevron = () => {
  const s = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  s.setAttribute("viewBox", "0 0 20 20");
  s.setAttribute("class", "chev");
  s.setAttribute("aria-hidden", "true");
  s.innerHTML = '<path d="M5 7.5l5 5 5-5" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>';
  return s;
};

const arrow = () => {
  const s = chevron();
  s.setAttribute("class", "go");
  s.innerHTML = '<path d="M7.5 5l5 5-5 5" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>';
  return s;
};

// ---------------------------------------------------------------- one book

function bookBody(b, { showLine = true, showTitle = true, withPublisher = false } = {}) {
  const body = el("div", "body");
  if (b.line && showLine) {
    const line = button("line", b.line); // product line, e.g. "DND 3.5": tap to see only it
    line.setAttribute("aria-label", `Show only ${b.line}`);
    line.addEventListener("click", () => openLine(b.line));
    body.append(line);
  }
  if (showTitle) body.append(el("h3", "title", b.subtitle ? `${b.title}: ${b.subtitle}` : b.title));
  if (b.series) {
    // Manga often has series and title the same ("Happiness"): then show just the volume.
    const same = normalizeText(b.series) === normalizeText(b.title);
    const text = b.volume == null ? b.series : same ? `Vol. ${b.volume}` : `${b.series} · Vol. ${b.volume}`;
    body.append(el("p", "series", text));
  }
  if (b.contents) {
    // A set's pieces, indented under its title: "Vol. 1", "Vol. 2", "Slipcase"
    const parts = el("ul", "parts");
    parts.setAttribute("aria-label", "In this set");
    for (const part of b.contents) parts.append(el("li", null, part));
    body.append(parts);
  }
  if (b.authors) body.append(el("p", "authors", b.authors.join(", ")));
  const meta = [b.edition && editionLabel(b.edition), b.format, b.year].filter(Boolean);
  if (b.publisher && withPublisher) meta.unshift(b.publisher);
  if (meta.length || b.copies > 1) {
    const line = el("p", "meta", meta.join(" · "));
    if (b.copies > 1) line.append(el("span", "copies", `${b.copies} copies`));
    body.append(line);
  }
  return body;
}

function bookItem(b) {
  const li = el("li", "book");
  if (b.cover) li.append(cover(b));
  li.append(bookBody(b, { showLine: !activeLine }));
  return li;
}

// What a row in a line is, said under its title: "Single book", "Set · 3 parts",
// "Vol. 2 of Rise of the Runelords". (A series of several is its own row: "Series · 2 of 5".)
function kindOf(b) {
  let text = "Single book";
  if (b.contents?.length) text = `Set · ${plural(b.contents.length, "part")}`;
  else if (b.series) text = b.volume == null ? `In ${b.series}` : `Vol. ${b.volume} of ${b.series}`;
  return b.copies > 1 ? `${text} · ${b.copies} copies` : text;
}

// A compact row (inside a line, or a series' volumes): tap it for the whole card. A set shows
// its cover stacked, like a series, so it reads as more than one thing.
function bookRow(b, label, { hit = false, kind = null } = {}) {
  const li = el("li", `row-item${hit ? " hit" : ""}${b.contents?.length ? " set" : ""}`);
  const key = `r:${b.id}`;
  const isOpen = open.has(key);
  const row = button("row");
  row.setAttribute("aria-expanded", String(isOpen));
  const pic = b.contents?.length ? fan(Array(Math.min(b.contents.length, 3)).fill(b), "mstack") : cover(b, "mini");
  const text = el("span", "rbody");
  text.append(el("span", "rt", label));
  if (kind) text.append(el("span", `rk${b.contents?.length ? " is-set" : ""}`, kind));
  row.append(pic, text, el("span", "ry", b.year ? String(b.year) : ""));
  row.addEventListener("click", () => toggle(key, li, () => bookRow(b, label, { hit, kind })));
  li.append(row);
  if (isOpen) {
    const card = el("div", "card");
    card.append(bookBody(b, { showLine: false, showTitle: false, withPublisher: true })); // the row shows the title
    li.append(card);
  }
  return li;
}

function rowLabel(b) {
  return b.subtitle ? `${b.title}: ${b.subtitle}` : b.title;
}

// ---------------------------------------------------------------- a series

function tilesFor(entry, summary) {
  const box = el("div", "tiles");
  const owned = entry.books.filter(b => b.volume != null).map(b => volumeText(b.volume));
  box.setAttribute("role", "img");
  box.setAttribute("aria-label", `${summary.text}${summary.status ? `, ${summary.status}` : ""}. Owned: ${owned.join(", ") || "none numbered"}`);
  const hitVolumes = new Set(entry.books.filter(b => entry.hits?.has(b.id)).map(b => b.volume));
  for (const t of summary.tiles) {
    const tile = el("span", `tile ${t.owned ? "own" : "miss"}${hitVolumes.has(t.n) ? " hit" : ""}`, volumeText(t.n));
    box.append(tile);
  }
  if (summary.ongoing) box.append(el("span", "tile more", "…"));
  return box;
}

function seriesItem(entry, { compact = false } = {}) {
  const li = el("li", compact ? "row-item series-sub" : "entry series-entry");
  const summary = seriesTiles(entry.books, entry.info);
  const isOpen = open.has(entry.key);
  const head = button(compact ? "sub" : "sbtn");
  head.setAttribute("aria-expanded", String(isOpen));
  const have = el("span", "have", summary.text);
  if (summary.status) have.append(el("span", "state", ` · ${summary.status}`));
  if (summary.unnumbered) have.append(el("span", "state", ` · +${summary.unnumbered} without a number`));
  const body = el("span", "body");
  if (compact) {
    have.prepend("Series · ");
    body.append(el("span", "rt", entry.name), have);
    head.append(fan(entry.books, "mstack"), body, chevron());
  } else {
    if (entry.line && !activeLine) body.append(el("span", "line-label", entry.line));
    body.append(el("span", "title", entry.name));
    const authors = [...new Set(entry.books.flatMap(b => b.authors || []))];
    if (authors.length) body.append(el("span", "authors", authors.slice(0, 3).join(", ") + (authors.length > 3 ? " …" : "")));
    body.append(have);
    head.append(cover(entry.books.find(b => b.cover) || entry.books[0]), body, chevron());
  }
  head.addEventListener("click", () => toggle(entry.key, li, () => seriesItem(entry, { compact })));
  li.append(head, tilesFor(entry, summary));
  if (isOpen) {
    const vols = el("ul", "vols");
    for (const b of entry.books) {
      const kind = b.contents?.length ? kindOf(b) : b.copies > 1 ? `${b.copies} copies` : null;
      vols.append(bookRow(b, volumeLabel(b, entry.name), { hit: entry.hits?.has(b.id), kind }));
    }
    li.append(vols);
  }
  return li;
}

// ---------------------------------------------------------------- a line

// A line in the list: tap it to open its books underneath, as compact rows with its series
// grouped. "Show only this line" at the bottom chooses it as the Line filter.
function lineItem(entry) {
  const li = el("li", "entry line-entry");
  const isOpen = open.has(entry.key);
  const head = button("lbtn");
  head.setAttribute("aria-expanded", String(isOpen));
  const summary = lineSummary(entry.books);
  const body = el("span", "body");
  body.append(el("span", "kind", "Product line"), el("span", "title", entry.name), el("span", "meta", summary));
  head.append(fan(entry.books), body, chevron());
  head.addEventListener("click", () => toggle(entry.key, li, () => lineItem(entry)));
  li.append(head);
  if (isOpen) {
    const rows = el("ul", "line-rows");
    const sorted = [...entry.books].sort(compareBooks);
    for (const e of groupEntries(sorted, { collapseLines: false, series: seriesInfo })) rows.append(compactItem(e));
    const only = button("only", `Show only ${entry.name} ›`);
    only.addEventListener("click", () => openLine(entry.name));
    li.append(rows, only);
  }
  return li;
}

// A genre offered in search results ("manga" finds the Manga genre): tap it to choose it.
function genreItem(entry) {
  const li = el("li", "entry line-entry genre-entry");
  const head = button("lbtn");
  const count = plural(entry.count, "book");
  head.setAttribute("aria-label", `${entry.name}, genre, ${count}. Show only this genre`);
  const body = el("span", "body");
  body.append(el("span", "kind", "Genre"), el("span", "title", entry.name), el("span", "meta", count));
  head.append(body, arrow());
  head.addEventListener("click", () => {
    activeTag = entry.name;
    input.value = "";
    run();
    window.scrollTo(0, 0);
  });
  li.append(head);
  return li;
}

function lineBanner(pool) {
  statusBox.className = "status line-view";
  const back = button("back", "‹ All books");
  back.addEventListener("click", closeLine);
  const banner = el("div", "banner");
  const body = el("div", "body");
  body.append(el("span", "kind", "Product line"), el("h2", "btitle", activeLine),
    el("span", "meta", lineSummary(pool) + (activeTag ? ` · tagged ${activeTag}` : "")));
  banner.append(fan(pool, "fan big"), body);
  statusBox.replaceChildren(back, banner);
}

// ---------------------------------------------------------------- the list

// A series or book as a compact row, as inside a line.
function compactItem(entry) {
  if (entry.kind === "series") return seriesItem(entry, { compact: true });
  return bookRow(entry.book, rowLabel(entry.book), { kind: kindOf(entry.book) });
}

function entryItem(entry) {
  if (entry.kind === "line") return lineItem(entry);
  if (entry.kind === "genre") return genreItem(entry);
  if (mode === "rows") return compactItem(entry);
  if (entry.kind === "series") return seriesItem(entry);
  return bookItem(entry.book);
}

// Open or close one series or row, redrawing just that item and keeping the focus on it.
function toggle(key, li, rebuild) {
  if (open.has(key)) open.delete(key); else open.add(key);
  const fresh = rebuild();
  li.replaceWith(fresh);
  fresh.querySelector("button")?.focus({ preventScroll: true });
}

function render(newEntries, newMode = "cards") {
  entries = newEntries;
  mode = newMode;
  shown = 0;
  list.className = mode;
  list.replaceChildren();
  showMore();
}

function showMore() {
  const next = entries.slice(shown, shown + PAGE_SIZE);
  list.append(...next.map(entryItem));
  shown += next.length;
  moreButton.hidden = shown >= entries.length;
  moreButton.textContent = `Show ${Math.min(PAGE_SIZE, entries.length - shown)} more`;
}

function setStatus(kind, heading, detail) {
  statusBox.className = `status ${kind}`;
  statusBox.replaceChildren();
  if (heading) statusBox.append(el("strong", null, heading));
  if (detail) statusBox.append(el("span", null, detail));
}

// Typing a genre's or a line's name ("manga", "dnd") offers it above the books.
function offersFor(query, pool) {
  const offers = [];
  if (!activeTag) {
    for (const c of matchingNames(genreChoices(pool), query)) {
      offers.push({ kind: "genre", key: `g:${c.name}`, name: c.name, count: c.count });
    }
  }
  if (!activeLine) {
    for (const c of matchingNames(lineChoices(pool), query)) {
      offers.push({ kind: "line", key: `l:${c.name}`, name: c.name, books: pool.filter(b => b.line === c.name) });
    }
  }
  return offers;
}

function inPool(b) {
  return (!activeTag || b.tags?.includes(activeTag)) && (!activeLine || b.line === activeLine);
}

function run() {
  const query = input.value;
  const pool = books.filter(inPool);
  const result = search(pool, query);
  const where = [activeLine && ` in ${activeLine}`, activeTag && ` tagged ${activeTag}`].filter(Boolean).join("");
  input.placeholder = activeLine ? `Search in ${activeLine}` : "Title, series, author or ISBN";
  for (const key of autoOpened) open.delete(key);
  autoOpened = [];

  if (activeLine && !pool.length) {
    setStatus("miss", `Nothing in ${activeLine}`, activeTag ? `No book in this line is tagged ${activeTag}.` : "");
    render([]);
  } else if (result.mode === "empty") {
    const sorted = [...pool].sort(compareBooks);
    if (activeLine) {
      lineBanner(pool);
      render(groupEntries(sorted, { collapseLines: false, series: seriesInfo }), "rows");
    } else {
      const grouped = groupEntries(sorted, { series: seriesInfo });
      const lines = new Set(pool.map(b => b.line).filter(Boolean)).size;
      const detail = activeTag ? `${plural(pool.length, "book")} tagged ${activeTag}` : `All ${plural(pool.length, "book")}, A to Z`;
      setStatus("browse", null, detail + (lines ? ` · ${plural(lines, "product line")}` : ""));
      render(grouped);
    }
  } else if (result.mode === "bad-isbn") {
    setStatus("miss", "That isn’t a valid ISBN", "The check digit doesn’t match. Check the number and try again.");
    render([]);
  } else if (!result.results.length && result.mode === "text" && offersFor(query, pool).length) {
    setStatus("count", null, `No book’s title, line, series or author matches “${query.trim()}”${where}. Did you mean:`);
    render(offersFor(query, pool));
  } else if (!result.results.length) {
    const detail = result.mode === "isbn"
      ? `No book with ISBN ${result.isbn}${where}.`
      : result.mode === "barcode"
      ? `No book with barcode ${result.barcode}${where}.`
      : `No title, line, series or author matches “${query.trim()}”${where}.`;
    setStatus("miss", "Not in the collection", detail);
    render([]);
  } else if (result.mode === "isbn" || result.mode === "barcode") {
    setStatus("hit", "In the collection", result.isbn ? `ISBN ${result.isbn}` : `Barcode ${result.barcode}`);
    render(result.results.map(b => ({ kind: "book", key: `b:${b.id}`, book: b })));
  } else {
    const grouped = groupResults(result.results, pool, { series: seriesInfo });
    for (const e of grouped) {
      if (e.kind === "series" && !open.has(e.key)) {
        open.add(e.key); // show the matching volumes
        autoOpened.push(e.key);
      }
    }
    grouped.unshift(...offersFor(query, pool));
    const n = result.results.length;
    setStatus("count", null, `${plural(n, "book")} match${n === 1 ? "es" : ""} “${query.trim()}”${where}`);
    render(grouped);
  }
  updateFilters();
  saveAddress(query);
}

// ---------------------------------------------------------------- the address
// ?q=, ?tag= and ?line= keep what you're looking at, so it can be shared or bookmarked.

function addressFor(query) {
  const params = new URLSearchParams(location.search);
  const set = (k, v) => (v ? params.set(k, v) : params.delete(k));
  set("q", query.trim());
  set("tag", activeTag);
  set("line", activeLine);
  const qs = params.toString();
  return qs ? `?${qs}` : location.pathname;
}

function saveAddress(query) {
  history.replaceState(history.state, "", addressFor(query));
}

// Opening a line is a step you can go back from (the phone's back button returns to the list
// where you were); typing and picking genres just update the address.
function openLine(name) {
  history.replaceState({ ...history.state, scroll: window.scrollY }, "", location.href);
  activeLine = name;
  input.value = "";
  history.pushState({ fromList: true }, "", addressFor(""));
  run();
  window.scrollTo(0, 0);
}

function closeLine() {
  if (history.state?.fromList) {
    history.back(); // popstate puts the list back
    return;
  }
  activeLine = null;
  run();
  window.scrollTo(0, 0);
}

function readAddress() {
  const params = new URLSearchParams(location.search);
  input.value = params.get("q") || "";
  const wantedLine = params.get("line");
  activeLine = wantedLine
    ? [...new Set(books.map(b => b.line).filter(Boolean))].find(l => normalizeText(l) === normalizeText(wantedLine)) ?? null
    : null;
  const wantedTag = params.get("tag");
  activeTag = wantedTag
    ? [...new Set(books.flatMap(b => b.tags || []))].find(t => normalizeText(t) === normalizeText(wantedTag)) ?? null
    : null;
}

window.addEventListener("popstate", e => {
  readAddress();
  run();
  window.scrollTo(0, e.state?.scroll ?? 0);
});

// ---------------------------------------------------------------- genre and line: buttons and picker
// Two buttons under the search box. Unset, each opens a list to choose from (with a box to find
// one); set, it shows the choice ("Genre: Manga") with a ✕ beside it to clear it.

const FILTERS = {
  genre: {
    label: "Genre",
    title: "Genres",
    find: "Find a genre",
    none: "No genre matches.",
    current: () => activeTag,
    // the genres among the books you'd see: in a line, only that line's
    choices: () => genreChoices(books.filter(b => !activeLine || b.line === activeLine)),
    choose: name => { activeTag = name; run(); },
    clear: () => { activeTag = null; run(); },
  },
  line: {
    label: "Line",
    title: "Product lines",
    find: "Find a line",
    none: "No line matches.",
    current: () => activeLine,
    choices: () => lineChoices(books.filter(b => !activeTag || b.tags?.includes(activeTag))),
    choose: name => openLine(name),
    clear: () => closeLine(),
  },
};
const available = { genre: false, line: false };
let picking = "line";

function updateFilters() {
  filterBox.replaceChildren();
  for (const [kind, f] of Object.entries(FILTERS)) {
    if (!available[kind]) continue;
    const value = f.current();
    const pill = el("span", `pill${value ? " set" : ""}`);
    const main = button("fbtn");
    if (value) {
      main.append(el("span", "fl", `${f.label}: ${value}`));
      main.setAttribute("aria-label", `${f.label}: ${value}. Choose another`);
    } else {
      main.append(el("span", "fl", f.label), el("span", "caret", "▾"));
      main.setAttribute("aria-label", `Choose a ${f.label.toLowerCase()}`);
    }
    main.setAttribute("aria-haspopup", "dialog");
    main.addEventListener("click", () => openPicker(kind));
    pill.append(main);
    if (value) {
      const x = button("fx", "✕");
      x.setAttribute("aria-label", `Clear ${f.label.toLowerCase()} ${value}`);
      x.addEventListener("click", () => f.clear());
      pill.append(x);
    }
    filterBox.append(pill);
  }
  filterBox.hidden = !filterBox.children.length;
}

function fillPicker() {
  const f = FILTERS[picking];
  const find = pickerFind.value;
  const choices = find.trim() ? matchingNames(f.choices(), find, { min: 1, limit: Infinity }) : f.choices();
  pickerList.replaceChildren();
  let family = null;
  for (const c of choices) {
    if (c.heading) family = c.heading;
    else if (!family || !c.name.startsWith(`${family} `)) family = null;
    if (c.heading && !find.trim()) pickerList.append(el("li", "fam", c.heading));
    const li = el("li");
    const pick = button(`opt${family && !find.trim() ? " in-fam" : ""}${c.name === f.current() ? " on" : ""}`);
    pick.append(el("span", null, c.name), el("span", "n", String(c.count)));
    pick.addEventListener("click", () => {
      picker.close();
      if (c.name !== f.current()) f.choose(c.name);
    });
    li.append(pick);
    pickerList.append(li);
  }
  if (!pickerList.children.length) pickerList.append(el("li", "none", f.none));
}

function openPicker(kind) {
  picking = kind;
  const f = FILTERS[kind];
  pickerTitle.textContent = f.title;
  pickerFind.placeholder = f.find;
  pickerFind.setAttribute("aria-label", f.find);
  pickerFind.value = "";
  fillPicker();
  picker.showModal();
  pickerList.querySelector(".on")?.scrollIntoView({ block: "center" });
}

pickerFind.addEventListener("input", fillPicker);
picker.addEventListener("click", e => { if (e.target === picker) picker.close(); }); // the dimmed backdrop
$("#picker-done").addEventListener("click", () => picker.close());

// ---------------------------------------------------------------- start

function footer(data) {
  $("#count").textContent = plural(data.count, "book");
  if (data.as_of) {
    const date = new Date(data.as_of);
    $("#as-of").textContent = `updated ${date.toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" })}`;
  }
}

let timer = 0;
input.addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(run, 80); });
input.form.addEventListener("submit", e => { e.preventDefault(); run(); input.blur(); });
moreButton.addEventListener("click", showMore);

async function load() {
  try {
    // no-cache: always check for a newer list, but reuse the download when unchanged
    const res = await fetch("data/books.json", { cache: "no-cache" });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();
    books = prepare(data.books);
    seriesInfo = data.series || {};
    footer(data);
    readAddress();
    available.genre = books.some(b => b.tags?.length);
    available.line = books.some(b => b.line);
    run();
  } catch {
    setStatus("miss", "Couldn’t load the book list", "Check your connection and reload the page.");
  }
}

load();
