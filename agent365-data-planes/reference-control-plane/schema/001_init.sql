-- Reference Control Plane: landing zone schema (Stage B).
-- Two stores per the design: a raw store (records exactly as received, for reconciliation and replay) and a canonical
-- store (the common envelope, so records from different planes can be joined). Idempotent: safe to run again.

CREATE TABLE IF NOT EXISTS raw_event (
    raw_id        text PRIMARY KEY,               -- sha1 of plane + payload; the same record never lands twice
    plane         text        NOT NULL,           -- entra, execution, security, compliance, inventory
    source_table  text        NOT NULL,           -- original table or category (AuditLogs, SignInLogs, ...)
    enqueued_time timestamptz,                    -- when the Event Hub received it (null for pollers)
    ingest_time   timestamptz NOT NULL DEFAULT now(),
    payload       jsonb       NOT NULL            -- unaltered
);

CREATE TABLE IF NOT EXISTS canonical_event (
    event_id        text PRIMARY KEY,             -- equals raw_id
    plane           text        NOT NULL,
    source_table    text        NOT NULL,
    event_time      timestamptz,                  -- when it happened (the activity time inside the record)
    source_time     timestamptz,                  -- the time the source stamped on the log record
    enqueued_time   timestamptz,
    ingest_time     timestamptz NOT NULL,         -- when the control plane stored it
    latency_ms      bigint,                       -- ingest_time - event_time
    tenant_id       text,
    agent_id        text,                         -- agent identity object ID
    blueprint_id    text,
    agent_type      text,                         -- Entra agentType (agenticAppInstance, agenticApp, agentIDuser, ...)
    user_id         text,
    conversation_id text,
    invocation_id   text,
    correlation_id  text,                         -- Entra correlationId, a join candidate across audit and sign-in
    resource        text,                         -- tool, MCP server, file, site or target object
    action          text,                         -- normalized: sign-in, audit, risk
    operation       text,                         -- the source operation name, unchanged
    outcome         text,                         -- allowed, blocked, failed, detected, success, failure
    severity        text,
    label           text,
    actor           text,                         -- who did it (user principal name or app display name)
    summary         text,
    is_agent        boolean     NOT NULL DEFAULT false,
    raw_ref         text        NOT NULL REFERENCES raw_event (raw_id)
);

CREATE INDEX IF NOT EXISTS ix_canonical_time  ON canonical_event (event_time DESC);
CREATE INDEX IF NOT EXISTS ix_canonical_agent ON canonical_event (is_agent, event_time DESC);
CREATE INDEX IF NOT EXISTS ix_canonical_aid   ON canonical_event (agent_id, event_time DESC);
CREATE INDEX IF NOT EXISTS ix_canonical_corr  ON canonical_event (correlation_id);

-- One row per plane: where the adapter resumes after a restart, and what the UI shows as plane state.
CREATE TABLE IF NOT EXISTS adapter_state (
    plane              text PRIMARY KEY,
    last_enqueued_time timestamptz,
    last_poll          timestamptz,
    status             text,
    error              text,
    records_seen       bigint NOT NULL DEFAULT 0
);
