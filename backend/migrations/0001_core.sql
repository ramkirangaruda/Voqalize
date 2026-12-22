-- Core tables. Runs on SQLite and PostgreSQL. Numbers are DOUBLE PRECISION on purpose:
-- PostgreSQL's REAL is 4 bytes and would round coordinates to about a metre.

CREATE TABLE IF NOT EXISTS restrictions (
  id TEXT PRIMARY KEY,
  kind TEXT,
  value DOUBLE PRECISION,
  lat DOUBLE PRECISION,
  lng DOUBLE PRECISION,
  edge_id TEXT,
  note TEXT,
  source TEXT,
  reported_by TEXT,
  created_at DOUBLE PRECISION,
  client_ref TEXT UNIQUE,
  text TEXT DEFAULT '',
  confirms INTEGER DEFAULT 1,
  disputes INTEGER DEFAULT 0,
  last_confirmed DOUBLE PRECISION DEFAULT 0
);

CREATE TABLE IF NOT EXISTS events (
  id {pk},
  ts DOUBLE PRECISION,
  truck_id TEXT,
  kind TEXT,
  detail TEXT
);
CREATE INDEX IF NOT EXISTS events_ts ON events (ts);

CREATE TABLE IF NOT EXISTS trips (
  id TEXT PRIMARY KEY,
  truck_id TEXT,
  started DOUBLE PRECISION,
  ended DOUBLE PRECISION,
  km DOUBLE PRECISION,
  warnings INTEGER,
  roads TEXT,
  status TEXT
);
CREATE INDEX IF NOT EXISTS trips_truck_started ON trips (truck_id, started);

-- One row per accepted GPS fix while a trip is running. Pruned after 30 days (see Store.prune).
CREATE TABLE IF NOT EXISTS gps_points (
  id {pk},
  truck_id TEXT,
  trip_id TEXT,
  ts DOUBLE PRECISION,
  lat DOUBLE PRECISION,
  lng DOUBLE PRECISION,
  acc DOUBLE PRECISION,
  speed DOUBLE PRECISION,
  bearing DOUBLE PRECISION,
  km DOUBLE PRECISION,
  status TEXT
);
CREATE INDEX IF NOT EXISTS gps_points_truck_ts ON gps_points (truck_id, ts);
