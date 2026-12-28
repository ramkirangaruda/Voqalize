-- Food stops along the route (app/food.py). The places themselves come from OpenStreetMap
-- (backend/data/food.json.gz, built by tools/build_food.py) and stay in memory; what drivers
-- add is kept here: places they found that the map does not have, their ratings and meal
-- prices, where trucks actually stopped to eat, and each truck's food preference.
-- Runs on SQLite and PostgreSQL.

CREATE TABLE IF NOT EXISTS food_places (
  id TEXT PRIMARY KEY,
  name TEXT,
  lat DOUBLE PRECISION,
  lng DOUBLE PRECISION,
  kind TEXT,
  diet TEXT DEFAULT '',
  note TEXT DEFAULT '',
  added_by TEXT,
  added_at DOUBLE PRECISION,
  client_ref TEXT UNIQUE
);

CREATE TABLE IF NOT EXISTS food_ratings (
  id {pk},
  place_id TEXT,
  truck_id TEXT,
  stars INTEGER,
  price_inr INTEGER,
  parking INTEGER,
  veg_only INTEGER,
  text TEXT DEFAULT '',
  ts DOUBLE PRECISION,
  client_ref TEXT UNIQUE
);
CREATE INDEX IF NOT EXISTS food_ratings_place ON food_ratings (place_id);

CREATE TABLE IF NOT EXISTS food_visits (
  id {pk},
  place_id TEXT,
  truck_id TEXT,
  trip_id TEXT,
  arrived DOUBLE PRECISION,
  left_at DOUBLE PRECISION,
  minutes DOUBLE PRECISION,
  rated INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS food_visits_truck ON food_visits (truck_id, arrived);

CREATE TABLE IF NOT EXISTS food_prefs (
  truck_id TEXT PRIMARY KEY,
  diet TEXT DEFAULT 'any',
  updated DOUBLE PRECISION
);
