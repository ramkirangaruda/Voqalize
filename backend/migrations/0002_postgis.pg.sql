-- PostgreSQL only: spatial columns and indexes.
CREATE EXTENSION IF NOT EXISTS postgis;

-- A point for every report and every GPS fix, derived from lat/lng so the two never disagree.
ALTER TABLE restrictions ADD COLUMN geom geometry(Point, 4326)
  GENERATED ALWAYS AS (ST_SetSRID(ST_MakePoint(lng, lat), 4326)) STORED;
CREATE INDEX restrictions_geom ON restrictions USING GIST (geom);

ALTER TABLE gps_points ADD COLUMN geom geometry(Point, 4326)
  GENERATED ALWAYS AS (ST_SetSRID(ST_MakePoint(lng, lat), 4326)) STORED;
CREATE INDEX gps_points_geom ON gps_points USING GIST (geom);
-- Append-only and time ordered: a block-range index is tiny and good enough for time ranges.
CREATE INDEX gps_points_ts_brin ON gps_points USING BRIN (ts);
