-- Reference Control Plane: Stage D tables. Idempotent: safe to run again.
-- The approved-agent list (what the organization says should exist) and the scripted transactions (the ground truth that the
-- correlation is checked against). Both are written by people or scripts, never by the adapters, and a new load adds rows
-- instead of changing old ones, so the history of what was approved and what was scripted stays intact.

CREATE TABLE IF NOT EXISTS approved_list (
    list_id    bigserial PRIMARY KEY,
    name       text        NOT NULL,
    source     text,                              -- file name or system the list came from
    loaded_by  text,
    loaded_at  timestamptz NOT NULL DEFAULT now(),
    row_count  integer
);

CREATE TABLE IF NOT EXISTS approved_agent (
    list_id         bigint  NOT NULL REFERENCES approved_list (list_id),
    row_no          integer NOT NULL,
    agent_id        text,                         -- Entra agent identity object ID, empty for agents that have none (local agents)
    name            text    NOT NULL,
    blueprint_id    text,
    platform        text,
    owner           text,                         -- user principal name, display name or object ID
    sponsor         text,
    approval_status text    NOT NULL,             -- approved, conditional, pending, revoked, retired
    notes           text,
    PRIMARY KEY (list_id, row_no)
);
CREATE INDEX IF NOT EXISTS ix_approved_agent_id ON approved_agent (agent_id);

CREATE TABLE IF NOT EXISTS scripted_run (
    run_id       text PRIMARY KEY,
    agent_id     text,
    blueprint_id text,
    description  text,
    registered_by text,
    registered_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS scripted_transaction (
    run_id               text NOT NULL REFERENCES scripted_run (run_id),
    tx_id                text NOT NULL,
    session_id           text NOT NULL,           -- what the agent stamped on every span
    agent_id             text,
    scenario             text,
    tool                 text,
    turns                integer,
    expect_outcome       text,                    -- success or failure
    started_at           timestamptz,
    ended_at             timestamptz,
    token_correlation_id text,                    -- sent as client-request-id on the agent's token request
    user_id              text,
    PRIMARY KEY (run_id, tx_id)
);
CREATE INDEX IF NOT EXISTS ix_scripted_session ON scripted_transaction (session_id);
