-- Who drove which truck when (app/chalans.py). A truck has an assigned driver (geo.TRUCKS);
-- when a relief driver or a new driver takes over, the fleet desk records a shift, so a chalan
-- that arrives later names the person who was really at the wheel. An open shift has no end.
-- Runs on SQLite and PostgreSQL.

CREATE TABLE IF NOT EXISTS driver_shifts (
  id {pk},
  truck_id TEXT,
  driver TEXT,
  started DOUBLE PRECISION,
  ended DOUBLE PRECISION,
  note TEXT DEFAULT '',
  created_at DOUBLE PRECISION
);
CREATE INDEX IF NOT EXISTS driver_shifts_truck_started ON driver_shifts (truck_id, started);
