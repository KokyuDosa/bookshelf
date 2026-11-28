-- 007_series_length.sql — how long a series is, and whether it's finished (decided 2026-11-28).
--
-- volumes: how many volumes the series has (finished) or has so far (ongoing).
-- status:  'finished' or 'ongoing'.
-- Either can be left empty. With no length the website counts up to the highest volume you
-- own, so a gap shows only below that; set the length later and the rest appear as missing.

ALTER TABLE series ADD COLUMN volumes INTEGER CHECK (volumes IS NULL OR volumes >= 1);
ALTER TABLE series ADD COLUMN status TEXT CHECK (status IS NULL OR status IN ('finished', 'ongoing'));
