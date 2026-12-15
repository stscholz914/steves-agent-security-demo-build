-- Access log: who read what from the control plane, and when. Append-only. Idempotent.
CREATE TABLE IF NOT EXISTS access_log (
    id          bigserial PRIMARY KEY,
    at          timestamptz NOT NULL DEFAULT now(),
    user_name   text,                 -- signed-in user (from the App Service sign-in header)
    user_id     text,                 -- Entra object id of that user
    client_ip   text,
    method      text NOT NULL,
    path        text NOT NULL,
    category    text NOT NULL,        -- list, summary, view-record, remap, view-access-log, open-ui
    query       text,                 -- the filters used, shortened
    target      text,                 -- the record id or agent id asked for, when there is one
    rows_returned integer,
    status      integer,
    duration_ms integer,
    sampled     boolean NOT NULL DEFAULT false  -- true for polling endpoints, logged at most once per user per interval
);
CREATE INDEX IF NOT EXISTS ix_access_log_at ON access_log (at DESC);
CREATE INDEX IF NOT EXISTS ix_access_log_user ON access_log (user_name, at DESC);

-- Rows cannot be changed or removed through SQL, even by the table owner, until this trigger is dropped
-- (dropping it is a DDL change that the database audit trail records).
CREATE OR REPLACE FUNCTION access_log_append_only() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'access_log is append-only';
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS access_log_no_change ON access_log;
CREATE TRIGGER access_log_no_change BEFORE UPDATE OR DELETE ON access_log
    FOR EACH ROW EXECUTE FUNCTION access_log_append_only();
DROP TRIGGER IF EXISTS access_log_no_truncate ON access_log;
CREATE TRIGGER access_log_no_truncate BEFORE TRUNCATE ON access_log
    FOR EACH STATEMENT EXECUTE FUNCTION access_log_append_only();
