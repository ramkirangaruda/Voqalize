-- PostgreSQL only: edge geometry for spatial SQL (nearest road, roads inside a box).
ALTER TABLE road_edges ADD COLUMN geom geometry(LineString, 4326);
CREATE INDEX road_edges_geom ON road_edges USING GIST (geom);
CREATE INDEX road_nodes_set ON road_nodes (set_id);
