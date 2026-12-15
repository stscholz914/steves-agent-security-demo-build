-- Stage C: plane-specific identifiers that do not fit the common envelope (device ID, alert ID, trace and span IDs,
-- the source's own agent ID, ...). They are what the correlation work in Stage D joins on. Idempotent.
ALTER TABLE canonical_event ADD COLUMN IF NOT EXISTS ids jsonb;
CREATE INDEX IF NOT EXISTS ix_canonical_invocation ON canonical_event (invocation_id) WHERE invocation_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS ix_canonical_plane_time ON canonical_event (plane, event_time DESC);
