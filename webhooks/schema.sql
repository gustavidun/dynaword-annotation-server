CREATE TABLE IF NOT EXISTS webhooks (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  payload TEXT NOT NULL,
  created_at TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending'
);

CREATE INDEX IF NOT EXISTS idx_webhooks_status_created ON webhooks(status, created_at);

CREATE TABLE IF NOT EXISTS heartbeats (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  time TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending',
  repos TEXT
);

DROP INDEX IF EXISTS idx_heartbeats_time;
CREATE INDEX IF NOT EXISTS idx_heartbeats_status_time ON heartbeats(status, time);

