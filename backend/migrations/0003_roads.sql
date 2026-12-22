-- The road network (from OpenStreetMap). Loaded by tools/load_roads_db.py.
CREATE TABLE IF NOT EXISTS road_sets (
  id TEXT PRIMARY KEY,
  meta TEXT,
  loaded_at DOUBLE PRECISION
);

CREATE TABLE IF NOT EXISTS road_nodes (
  set_id TEXT,
  id TEXT,
  lat DOUBLE PRECISION,
  lng DOUBLE PRECISION,
  PRIMARY KEY (set_id, id)
);

-- ``props`` is the edge exactly as roadnet.build_graph made it (JSON text), so a graph read
-- back from here is identical to the one that was written.
CREATE TABLE IF NOT EXISTS road_edges (
  set_id TEXT,
  id TEXT,
  a TEXT,
  b TEXT,
  hw TEXT,
  len_km DOUBLE PRECISION,
  props TEXT,
  PRIMARY KEY (set_id, id)
);

CREATE TABLE IF NOT EXISTS road_points (
  set_id TEXT,
  lat DOUBLE PRECISION,
  lng DOUBLE PRECISION,
  kind TEXT,
  value DOUBLE PRECISION,
  note TEXT
);
