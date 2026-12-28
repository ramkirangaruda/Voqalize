-- Fuel per trip (app/fuel.py): the estimate made when a trip starts, what was actually used,
-- the verdict, the owner's alerts, and the owner's settings (diesel price, tank sizes, loads).
-- Runs on SQLite and PostgreSQL.

CREATE TABLE IF NOT EXISTS fuel_trips (
  trip_id TEXT PRIMARY KEY,
  truck_id TEXT,
  started DOUBLE PRECISION,
  ended DOUBLE PRECISION,
  planned_km DOUBLE PRECISION,
  driven_km DOUBLE PRECISION,
  load TEXT,
  estimate TEXT DEFAULT '{}',      -- JSON: litres, band, cost and every assumption behind them
  actual_l DOUBLE PRECISION,
  method TEXT DEFAULT '',          -- gauge | fill_to_fill | ''
  verdict TEXT DEFAULT 'open',     -- open | ok | watch | flag | unknown
  detail TEXT DEFAULT '{}',
  sample INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS fuel_trips_truck ON fuel_trips (truck_id, started);

CREATE TABLE IF NOT EXISTS fuel_alerts (
  id {pk},
  ts DOUBLE PRECISION,
  truck_id TEXT,
  trip_id TEXT,
  log_id TEXT,
  severity TEXT,                   -- flag | watch
  code TEXT,
  title TEXT,
  detail TEXT DEFAULT '{}',
  status TEXT DEFAULT 'open',      -- open | ok | explained
  note TEXT DEFAULT '',
  decided_at DOUBLE PRECISION DEFAULT 0,
  sample INTEGER DEFAULT 0,
  dedupe TEXT UNIQUE
);
CREATE INDEX IF NOT EXISTS fuel_alerts_ts ON fuel_alerts (ts);

CREATE TABLE IF NOT EXISTS fuel_settings (
  key TEXT PRIMARY KEY,
  value TEXT,
  updated_at DOUBLE PRECISION
);
