-- Stops, advice and owner alerts (app/stops.py, app/advice.py, app/owner.py), and the
-- OpenStreetMap places they are compared with (app/pois.py). Runs on SQLite and PostgreSQL.

-- One row per time a truck stood still for a while during a trip.
CREATE TABLE IF NOT EXISTS stops (
  id TEXT PRIMARY KEY,
  truck_id TEXT,
  trip_id TEXT,
  driver TEXT,
  lat DOUBLE PRECISION,
  lng DOUBLE PRECISION,
  started_at DOUBLE PRECISION,
  ended_at DOUBLE PRECISION,
  duration_s DOUBLE PRECISION,
  category TEXT,
  place_name TEXT,
  place_kind TEXT,
  place_dist_m DOUBLE PRECISION,
  alcohol_dist_m DOUBLE PRECISION,
  nearby TEXT,
  places_known INTEGER DEFAULT 0,
  planned INTEGER DEFAULT 0,
  planned_reason TEXT DEFAULT '',
  status TEXT DEFAULT 'open',
  notified TEXT DEFAULT '',
  review TEXT DEFAULT '',
  review_note TEXT DEFAULT '',
  reviewed_at DOUBLE PRECISION DEFAULT 0,
  source TEXT DEFAULT 'gps'
);
CREATE INDEX IF NOT EXISTS stops_truck_started ON stops (truck_id, started_at);

-- Each piece of advice the co-pilot gave a driver, and whether the driver followed it.
CREATE TABLE IF NOT EXISTS advice (
  id TEXT PRIMARY KEY,
  truck_id TEXT,
  trip_id TEXT,
  driver TEXT,
  kind TEXT,
  reason TEXT,
  text TEXT,
  detail TEXT,
  lat DOUBLE PRECISION,
  lng DOUBLE PRECISION,
  issued_at DOUBLE PRECISION,
  resolved_at DOUBLE PRECISION,
  status TEXT DEFAULT 'open',
  outcome TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS advice_truck_issued ON advice (truck_id, issued_at);

-- What the fleet owner was told, newest last. seq is also the push number.
CREATE TABLE IF NOT EXISTS owner_notices (
  seq BIGINT PRIMARY KEY,
  ts DOUBLE PRECISION,
  truck_id TEXT,
  kind TEXT,
  severity TEXT,
  title TEXT,
  body TEXT,
  ref_id TEXT,
  detail TEXT
);

-- The owner's rules (one JSON document per fleet; this app has one fleet, id 'default').
CREATE TABLE IF NOT EXISTS owner_rules (
  id TEXT PRIMARY KEY,
  rules TEXT,
  updated_at DOUBLE PRECISION
);

-- OpenStreetMap places near the road, by map square, and which squares we already fetched.
CREATE TABLE IF NOT EXISTS pois (
  id TEXT PRIMARY KEY,
  lat DOUBLE PRECISION,
  lng DOUBLE PRECISION,
  category TEXT,
  kind TEXT,
  name TEXT,
  tile TEXT,
  evidence TEXT
);
CREATE INDEX IF NOT EXISTS pois_tile ON pois (tile);

CREATE TABLE IF NOT EXISTS poi_tiles (
  tile TEXT PRIMARY KEY,
  fetched_at DOUBLE PRECISION,
  count INTEGER,
  status TEXT
);
