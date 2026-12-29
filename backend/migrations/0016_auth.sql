-- Sign-in (app/auth.py). Only hashes are kept: a copy of this table does not let anyone in.

-- One row per signed-in browser or phone.
CREATE TABLE IF NOT EXISTS auth_sessions (
  id TEXT PRIMARY KEY,
  token_hash TEXT UNIQUE NOT NULL,
  role TEXT NOT NULL,                -- owner | driver
  truck_id TEXT,                     -- the one truck a driver session may act for
  label TEXT DEFAULT '',
  key_id TEXT NOT NULL,              -- which FLEET_KEY it was made under: a new key signs everyone out
  created_at DOUBLE PRECISION,
  last_seen DOUBLE PRECISION,
  expires_at DOUBLE PRECISION
);

-- Codes the owner makes to connect a driver's phone to one truck.
CREATE TABLE IF NOT EXISTS auth_codes (
  id TEXT PRIMARY KEY,
  code_hash TEXT UNIQUE NOT NULL,
  truck_id TEXT NOT NULL,
  uses_left INTEGER NOT NULL,
  key_id TEXT NOT NULL,
  created_at DOUBLE PRECISION,
  expires_at DOUBLE PRECISION
);
