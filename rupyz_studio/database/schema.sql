-- ---------------------------------------------------------------------------
-- Rupyz Studio — UI-side history database
--
-- Deliberately SEPARATE from the backend's rupyz_leads.db so the two never
-- contend for locks and the backend schema is never altered by this app.
-- ---------------------------------------------------------------------------

PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS search_runs (
    run_id          TEXT PRIMARY KEY,
    label           TEXT    NOT NULL DEFAULT '',
    mode            TEXT    NOT NULL DEFAULT 'manual',
    status          TEXT    NOT NULL DEFAULT 'queued',
    params_json     TEXT    NOT NULL DEFAULT '{}',
    icp_json        TEXT             DEFAULT '',
    error_json      TEXT             DEFAULT '',
    total_found     INTEGER NOT NULL DEFAULT 0,
    enriched_count  INTEGER NOT NULL DEFAULT 0,
    qualified_count INTEGER NOT NULL DEFAULT 0,
    average_score   REAL    NOT NULL DEFAULT 0,
    leads_inserted  INTEGER NOT NULL DEFAULT 0,
    duration_secs   REAL    NOT NULL DEFAULT 0,
    results_path    TEXT             DEFAULT '',
    log_path        TEXT             DEFAULT '',
    started_at      TEXT    NOT NULL DEFAULT (datetime('now')),
    finished_at     TEXT,
    created_at      TEXT    NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS run_artifacts (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id       TEXT NOT NULL REFERENCES search_runs(run_id) ON DELETE CASCADE,
    kind         TEXT NOT NULL,            -- xlsx | csv | json | log
    filename     TEXT NOT NULL,
    path         TEXT NOT NULL,
    size_bytes   INTEGER NOT NULL DEFAULT 0,
    row_count    INTEGER NOT NULL DEFAULT 0,
    created_at   TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS api_usage (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id      TEXT,
    provider    TEXT NOT NULL,             -- openai | serpapi
    operation   TEXT NOT NULL DEFAULT '',
    calls       INTEGER NOT NULL DEFAULT 1,
    ok          INTEGER NOT NULL DEFAULT 1,
    recorded_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS app_events (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id     TEXT,
    level      TEXT NOT NULL DEFAULT 'INFO',
    source     TEXT NOT NULL DEFAULT 'app',
    message    TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS ix_runs_started   ON search_runs (started_at DESC);
CREATE INDEX IF NOT EXISTS ix_runs_status    ON search_runs (status);
CREATE INDEX IF NOT EXISTS ix_artifacts_run  ON run_artifacts (run_id);
CREATE INDEX IF NOT EXISTS ix_artifacts_kind ON run_artifacts (kind);
CREATE INDEX IF NOT EXISTS ix_usage_run      ON api_usage (run_id);
CREATE INDEX IF NOT EXISTS ix_usage_when     ON api_usage (recorded_at DESC);
CREATE INDEX IF NOT EXISTS ix_events_run     ON app_events (run_id);
