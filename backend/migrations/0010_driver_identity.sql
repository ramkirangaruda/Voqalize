-- Driver photo checks (app/identity.py). Runs on SQLite and PostgreSQL.
-- Photos are JPEGs stored as text: encrypted with FACE_PHOTO_KEY when it is set (Fernet, base64),
-- plain base64 otherwise. They are deleted on a schedule (see identity.py, "retention").

-- One row per truck: the driver assigned to it, their consent and their enrolment.
CREATE TABLE IF NOT EXISTS id_drivers (
  truck_id TEXT PRIMARY KEY,
  driver_name TEXT,
  consent TEXT,                      -- NULL (not asked yet) | given | declined
  consent_at DOUBLE PRECISION,
  consent_lang TEXT,
  enrol_status TEXT DEFAULT 'none',  -- none | pending (waits for the owner) | approved
  enrolled_at DOUBLE PRECISION,
  approved_at DOUBLE PRECISION,
  approved_by TEXT
);

-- The enrolment photos' face embeddings (128 numbers each), and the photos themselves.
CREATE TABLE IF NOT EXISTS id_faces (
  id {pk},
  truck_id TEXT,
  created_at DOUBLE PRECISION,
  model TEXT,
  embedding TEXT,
  photo TEXT,
  quality TEXT
);
CREATE INDEX IF NOT EXISTS id_faces_truck ON id_faces (truck_id);

-- One row per photo check.
CREATE TABLE IF NOT EXISTS id_checks (
  id TEXT PRIMARY KEY,
  truck_id TEXT,
  driver_name TEXT,
  trip_id TEXT,
  reason TEXT,                       -- trip_start | random | owner
  created_at DOUBLE PRECISION,
  due_at DOUBLE PRECISION,
  prompted_at DOUBLE PRECISION,
  prompts INTEGER DEFAULT 0,         -- how many times the driver app showed it
  snoozes INTEGER DEFAULT 0,
  attempts INTEGER DEFAULT 0,
  challenge TEXT,
  status TEXT,                       -- scheduled | due | prompted | match | unclear | mismatch | no_face | missed | review | cancelled
  result_reason TEXT,
  score DOUBLE PRECISION,
  turn_seen INTEGER,
  faces INTEGER,
  answered_at DOUBLE PRECISION,
  speed_kmh DOUBLE PRECISION,
  lat DOUBLE PRECISION,
  lng DOUBLE PRECISION,
  photo0 TEXT,
  photo1 TEXT,
  decision TEXT,                     -- driver | not_driver (the owner's review)
  decided_at DOUBLE PRECISION,
  decided_by TEXT,
  note TEXT DEFAULT '',
  purged_at DOUBLE PRECISION
);
CREATE INDEX IF NOT EXISTS id_checks_truck ON id_checks (truck_id, created_at);
CREATE INDEX IF NOT EXISTS id_checks_status ON id_checks (status);
