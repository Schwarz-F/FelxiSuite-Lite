-- Synthetic lifecycle rehearsal, never operational register or fiscal evidence.
CREATE TABLE IF NOT EXISTS cash_lifecycle_rehearsal_events(
 tenant_id uuid NOT NULL, company_id uuid NOT NULL, register_id uuid NOT NULL,
 revision bigint NOT NULL CHECK(revision BETWEEN 1 AND 1000), operation_id uuid NOT NULL,
 actor_id uuid NOT NULL REFERENCES server_users(id),
 prev_sha256 char(64) NOT NULL CHECK(prev_sha256 ~ '^[0-9a-f]{64}$'),
 event_sha256 char(64) NOT NULL CHECK(event_sha256 ~ '^[0-9a-f]{64}$'),
 request_sha256 char(64) NOT NULL CHECK(request_sha256 ~ '^[0-9a-f]{64}$'),
 payload jsonb NOT NULL CHECK(jsonb_typeof(payload)='object'),
 PRIMARY KEY(tenant_id,company_id,register_id,revision),
 UNIQUE(tenant_id,company_id,operation_id),
 CHECK(COALESCE(payload->>'synthetic_rehearsal'='true' AND payload->>'label'='TESTKASSE - KEINE BUCHUNG'
 AND payload->>'kind' IN ('opening','deposit','withdrawal','closing'),false))
);
ALTER TABLE cash_lifecycle_rehearsal_events ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS sortware_scope ON cash_lifecycle_rehearsal_events;
CREATE POLICY sortware_scope ON cash_lifecycle_rehearsal_events FOR ALL USING
 (tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true))
 WITH CHECK(tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true));
REVOKE ALL ON cash_lifecycle_rehearsal_events FROM PUBLIC;
DROP TRIGGER IF EXISTS immutable_cash_lifecycle_rehearsal ON cash_lifecycle_rehearsal_events;
CREATE TRIGGER immutable_cash_lifecycle_rehearsal BEFORE UPDATE OR DELETE ON cash_lifecycle_rehearsal_events
 FOR EACH ROW EXECUTE FUNCTION reject_confirmed_order_mutation();
CREATE OR REPLACE FUNCTION guard_cash_lifecycle_rehearsal() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE previous cash_lifecycle_rehearsal_events%ROWTYPE;
BEGIN
 IF current_database()<>'felxisuite_test' OR current_schema() !~ '^pilot_smoke_[0-9a-f]{32}$' THEN
   RAISE EXCEPTION 'Cash rehearsal requires isolated synthetic database' USING ERRCODE='23514';
 END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended('sortware.cash-rehearsal:'||NEW.tenant_id::text||':'||NEW.company_id::text,0));
 SELECT * INTO previous FROM cash_lifecycle_rehearsal_events WHERE tenant_id=NEW.tenant_id AND company_id=NEW.company_id AND register_id=NEW.register_id ORDER BY revision DESC LIMIT 1;
 IF FOUND THEN
   IF NEW.revision<>previous.revision+1 OR NEW.prev_sha256<>previous.event_sha256 THEN RAISE EXCEPTION 'Invalid rehearsal chain' USING ERRCODE='23514'; END IF;
 ELSE
   IF NEW.revision<>1 OR NEW.prev_sha256<>repeat('0',64) OR NEW.payload->>'kind'<>'opening' THEN RAISE EXCEPTION 'Invalid rehearsal start' USING ERRCODE='23514'; END IF;
 END IF;
 RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS guard_cash_lifecycle_rehearsal_insert ON cash_lifecycle_rehearsal_events;
CREATE TRIGGER guard_cash_lifecycle_rehearsal_insert BEFORE INSERT ON cash_lifecycle_rehearsal_events
 FOR EACH ROW EXECUTE FUNCTION guard_cash_lifecycle_rehearsal();
