-- 008_filled_flags.sql — a review flag can close itself once the information is filled in
-- (decided 2026-11-28).
--
-- `bookshelf missing --flag` raises 'missing' flags naming empty fields. When `review` finds
-- every named field filled, it resolves the flag as 'filled'. SQLite can't change a CHECK in
-- place, so the table is rebuilt with the same columns and its rows copied across.

CREATE TABLE review_flags_new (
    flag_id            INTEGER PRIMARY KEY,
    run_id             INTEGER REFERENCES import_runs (run_id),     -- NULL when raised by hand entry
    book_id            INTEGER NOT NULL REFERENCES books (book_id) ON DELETE CASCADE,
    candidate_book_id  INTEGER REFERENCES books (book_id) ON DELETE CASCADE,
    reason             TEXT NOT NULL CHECK (length(trim(reason)) > 0),  -- e.g. 'natural_key_match'
    details            TEXT,
    created_at         TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    resolved_at        TEXT,
    resolution         TEXT CHECK (resolution IS NULL
                                   OR resolution IN ('merged', 'distinct', 'ignored', 'filled')),
    CHECK ((resolved_at IS NULL) = (resolution IS NULL)),
    CHECK (candidate_book_id IS NULL OR candidate_book_id <> book_id)
) STRICT;

INSERT INTO review_flags_new SELECT * FROM review_flags;
DROP TABLE review_flags;
ALTER TABLE review_flags_new RENAME TO review_flags;

CREATE INDEX review_flags_open      ON review_flags (created_at) WHERE resolved_at IS NULL;
CREATE INDEX review_flags_book      ON review_flags (book_id);
CREATE INDEX review_flags_candidate ON review_flags (candidate_book_id);
CREATE INDEX review_flags_run       ON review_flags (run_id);
