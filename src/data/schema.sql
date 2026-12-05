-- Irrigation Assistant: SQLite schema
-- Run by data.db.init_db().
-- Foreign keys are enforced per connection.

-- ---------------------------------------------------------------------------
-- Canal setup
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS farmer (
    farmer_id   TEXT PRIMARY KEY,                
    name        TEXT NOT NULL                     
);

CREATE TABLE IF NOT EXISTS distributary (
    channel_id      TEXT PRIMARY KEY,
    capacity_cusecs REAL NOT NULL CHECK (capacity_cusecs > 0)
);

CREATE TABLE IF NOT EXISTS outlet (
    outlet_id   TEXT PRIMARY KEY,
    channel_id  TEXT NOT NULL REFERENCES distributary (channel_id),
    flow_cusecs REAL NOT NULL CHECK (flow_cusecs > 0)
);

CREATE TABLE IF NOT EXISTS plot (
    plot_id     TEXT PRIMARY KEY, 
    farmer_id   TEXT NOT NULL REFERENCES farmer (farmer_id),
    outlet_id   TEXT NOT NULL REFERENCES outlet (outlet_id),
    area_ha     REAL NOT NULL CHECK (area_ha > 0)
);

-- Rule values: max_booking_hours, quota_rate, change_deadline_hours, rotation_days
CREATE TABLE IF NOT EXISTS setting (
    key     TEXT PRIMARY KEY,
    value   TEXT NOT NULL
);

-- ---------------------------------------------------------------------------
-- Bookings and approval requests
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS booking (
    booking_id  TEXT PRIMARY KEY, 
    plot_id     TEXT NOT NULL REFERENCES plot (plot_id),
    outlet_id   TEXT NOT NULL REFERENCES outlet (outlet_id),
    start_time  TEXT NOT NULL CHECK (start_time GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]'),
    end_time    TEXT NOT NULL CHECK (end_time   GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]'),
    status      TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'cancelled')),
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL,
    CHECK (end_time > start_time)
);

CREATE INDEX IF NOT EXISTS idx_booking_outlet_time ON booking (outlet_id, start_time);
CREATE INDEX IF NOT EXISTS idx_booking_plot_time   ON booking (plot_id, start_time);

CREATE TABLE IF NOT EXISTS approval_request (
    request_id  TEXT PRIMARY KEY,
    plot_id     TEXT NOT NULL REFERENCES plot (plot_id),
    start_time  TEXT NOT NULL,
    end_time    TEXT NOT NULL,
    reason      TEXT,
    status      TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'approved', 'rejected')),
    created_at  TEXT NOT NULL,
    CHECK (end_time > start_time)
);

CREATE INDEX IF NOT EXISTS idx_approval_status ON approval_request (status);

-- ---------------------------------------------------------------------------
-- Conversation memory and audit log
-- ---------------------------------------------------------------------------

-- One row per chat session. farmer_id is empty until the farmer identifies themselves.
CREATE TABLE IF NOT EXISTS session (
    session_id    TEXT PRIMARY KEY,
    farmer_id     TEXT REFERENCES farmer (farmer_id),
    state_json    TEXT NOT NULL DEFAULT '{}',     -- DialogueState as JSON
    messages_json TEXT NOT NULL DEFAULT '[]',     -- last 6 messages as JSON
    updated_at    TEXT NOT NULL
);

-- One row per turn. Personal details are masked before they are written.
-- No foreign key on session_id, so a turn can be logged even if saving
-- the session failed.
CREATE TABLE IF NOT EXISTS audit_log (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id   TEXT,
    ts           TEXT NOT NULL,
    tools_json   TEXT,                            -- tools called and their results
    status       TEXT,                            -- SUCCESS, SIMULATED, FAILED, PENDING_APPROVAL
    tokens_used  INTEGER DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_audit_session ON audit_log (session_id);
