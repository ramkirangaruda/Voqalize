-- Fuel checks (app/fuel.py): gauge photos, refuels, and the photos behind them.
-- Runs on SQLite and PostgreSQL.

-- One row per thing a driver logged: a fuel gauge check or a refuel.
CREATE TABLE IF NOT EXISTS fuel_logs (
  id TEXT PRIMARY KEY,
  truck_id TEXT,
  driver TEXT,
  trip_id TEXT,
  ts DOUBLE PRECISION,
  lat DOUBLE PRECISION,
  lng DOUBLE PRECISION,
  kind TEXT,                       -- gauge | refuel
  stage TEXT,                      -- gauge: before | after | spot; refuel: refuel
  level_frac DOUBLE PRECISION,     -- the level the driver confirmed (0 empty .. 1 full)
  level_l DOUBLE PRECISION,        -- the same in litres, from the tank size
  read_frac DOUBLE PRECISION,      -- what the photo reader saw (null: no reading)
  read_conf DOUBLE PRECISION,
  read_by TEXT,                    -- the model that read it, or 'none'
  odometer_km DOUBLE PRECISION,
  litres DOUBLE PRECISION,         -- refuel only
  amount_inr DOUBLE PRECISION,
  price_inr_l DOUBLE PRECISION,
  full_tank INTEGER DEFAULT 0,
  station TEXT DEFAULT '',
  load TEXT DEFAULT '',            -- empty | half | full, as the driver said at a check
  photos TEXT DEFAULT '[]',        -- JSON list of fuel_photos ids
  flags TEXT DEFAULT '[]',         -- JSON list of {code, text} found when it was logged
  note TEXT DEFAULT '',
  sample INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS fuel_logs_truck_ts ON fuel_logs (truck_id, ts);

-- Photos (and frames taken from short videos), downsized JPEG kept as base64 text so the
-- same table works on both engines. Pruned after FUEL_PHOTO_DAYS (default 120).
CREATE TABLE IF NOT EXISTS fuel_photos (
  id TEXT PRIMARY KEY,
  truck_id TEXT,
  ts DOUBLE PRECISION,
  purpose TEXT,                    -- gauge | receipt | odometer
  from_video INTEGER DEFAULT 0,
  taken_at DOUBLE PRECISION,       -- camera time from the photo's EXIF, when it had one
  dhash TEXT,                      -- 64-bit difference hash, to spot the same photo sent twice
  w INTEGER,
  h INTEGER,
  data TEXT,
  reading TEXT DEFAULT '{}',       -- what the photo reader returned for the upload this came in
  log_id TEXT
);
CREATE INDEX IF NOT EXISTS fuel_photos_truck_ts ON fuel_photos (truck_id, ts);
