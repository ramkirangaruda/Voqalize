-- Music for the road (app/music.py): each driver's taste, and what they played, liked and
-- skipped. Keyed by truck (one driver per truck here). Never shown on the fleet desk.
-- Runs on SQLite and PostgreSQL.

CREATE TABLE IF NOT EXISTS music_prefs (
  truck_id TEXT PRIMARY KEY,
  prefs TEXT NOT NULL,
  updated_at DOUBLE PRECISION
);

CREATE TABLE IF NOT EXISTS music_events (
  id {pk},
  truck_id TEXT NOT NULL,
  station TEXT NOT NULL,
  kind TEXT NOT NULL,
  ts DOUBLE PRECISION NOT NULL,
  context TEXT DEFAULT '{}'
);

CREATE INDEX IF NOT EXISTS music_events_truck_ts ON music_events (truck_id, ts);
