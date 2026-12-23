-- Street-level sign check (app/signs.py). Traffic signs that Mapillary's image recognition
-- found near our trucks' routes, and which map tiles we already asked Mapillary for.
-- Runs on SQLite and PostgreSQL.

CREATE TABLE IF NOT EXISTS sign_candidates (
  id TEXT PRIMARY KEY,
  value TEXT,
  kind TEXT,
  lat DOUBLE PRECISION,
  lng DOUBLE PRECISION,
  first_seen DOUBLE PRECISION,
  last_seen DOUBLE PRECISION,
  status TEXT DEFAULT 'unverified',
  facing DOUBLE PRECISION,
  image_id TEXT,
  detail_at DOUBLE PRECISION DEFAULT 0,
  decided_by TEXT,
  decided_at DOUBLE PRECISION DEFAULT 0,
  restriction_id TEXT,
  note TEXT DEFAULT '',
  tile TEXT
);

CREATE TABLE IF NOT EXISTS sign_tiles (
  tile TEXT PRIMARY KEY,
  fetched_at DOUBLE PRECISION,
  features INTEGER,
  relevant INTEGER,
  status TEXT
);
