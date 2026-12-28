-- Traffic chalans (fines) the fleet owner receives, with who was driving and why (app/chalans.py).
-- ``analysis`` is the context worked out when the chalan was entered (driver, trip, GPS speed,
-- warnings before it, rules in force), kept as JSON because raw GPS points are pruned after
-- 30 days and a chalan often arrives weeks later. Runs on SQLite and PostgreSQL.

CREATE TABLE IF NOT EXISTS chalans (
  id TEXT PRIMARY KEY,
  truck_id TEXT,
  plate TEXT,
  driver TEXT,
  driver_source TEXT,
  ts DOUBLE PRECISION,
  place TEXT DEFAULT '',
  lat DOUBLE PRECISION,
  lng DOUBLE PRECISION,
  offence TEXT DEFAULT '',
  offence_text TEXT DEFAULT '',
  amount DOUBLE PRECISION,
  chalan_no TEXT DEFAULT '',
  status TEXT DEFAULT 'new',
  charged_to TEXT DEFAULT '',
  paid INTEGER DEFAULT 0,
  source TEXT DEFAULT 'manual',
  note TEXT DEFAULT '',
  sms TEXT DEFAULT '',
  created_at DOUBLE PRECISION,
  updated_at DOUBLE PRECISION,
  analysis TEXT DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS chalans_ts ON chalans (ts);
CREATE INDEX IF NOT EXISTS chalans_truck_ts ON chalans (truck_id, ts);

-- Photos of the chalan (the paper slip, the SMS screenshot, the camera photo). Kept as base64
-- text so the same column works on both engines and on a free host with no file storage.
CREATE TABLE IF NOT EXISTS chalan_photos (
  id {pk},
  chalan_id TEXT,
  mime TEXT,
  data TEXT,
  bytes INTEGER,
  created_at DOUBLE PRECISION
);
CREATE INDEX IF NOT EXISTS chalan_photos_chalan ON chalan_photos (chalan_id);
