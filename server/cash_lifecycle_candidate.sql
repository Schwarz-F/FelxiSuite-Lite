-- Closed technical cash lifecycle candidate. No runtime grants, no financial authority.
CREATE TABLE IF NOT EXISTS cash_candidate_registers(
 tenant_id uuid NOT NULL, company_id uuid NOT NULL, id uuid NOT NULL,
 site_id uuid NOT NULL, label text NOT NULL CHECK(length(btrim(label)) BETWEEN 1 AND 160),
 PRIMARY KEY(tenant_id,company_id,id),
 FOREIGN KEY(tenant_id,company_id,site_id) REFERENCES inventory_sites(tenant_id,company_id,id)
);
CREATE TABLE IF NOT EXISTS cash_candidate_events(
 tenant_id uuid NOT NULL, company_id uuid NOT NULL, register_id uuid NOT NULL,
 revision bigint NOT NULL CHECK(revision>0), operation_id uuid NOT NULL, actor_id uuid NOT NULL REFERENCES server_users(id),
 prev_sha256 char(64) NOT NULL CHECK(prev_sha256 ~ '^[0-9a-f]{64}$'), event_sha256 char(64) NOT NULL CHECK(event_sha256 ~ '^[0-9a-f]{64}$'),
 request_sha256 char(64) NOT NULL CHECK(request_sha256 ~ '^[0-9a-f]{64}$'), payload jsonb NOT NULL CHECK(jsonb_typeof(payload)='object'),
 PRIMARY KEY(tenant_id,company_id,register_id,revision), UNIQUE(tenant_id,company_id,operation_id),
 FOREIGN KEY(tenant_id,company_id,register_id) REFERENCES cash_candidate_registers(tenant_id,company_id,id),
 CHECK(COALESCE(payload->>'technical_candidate'='true' AND payload->>'kind' IN ('opening','deposit','withdrawal','closing'),false))
);
DO $$ DECLARE tab text; BEGIN
 FOREACH tab IN ARRAY ARRAY['cash_candidate_registers','cash_candidate_events'] LOOP
  EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY',tab);
  EXECUTE format('DROP POLICY IF EXISTS sortware_scope ON %I',tab);
  EXECUTE format('CREATE POLICY sortware_scope ON %I FOR ALL USING (tenant_id::text=current_setting(''sortware.tenant_id'',true) AND company_id::text=current_setting(''sortware.company_id'',true)) WITH CHECK (tenant_id::text=current_setting(''sortware.tenant_id'',true) AND company_id::text=current_setting(''sortware.company_id'',true))',tab);
  EXECUTE format('REVOKE ALL ON %I FROM PUBLIC',tab);
  EXECUTE format('DROP TRIGGER IF EXISTS immutable_cash_candidate ON %I',tab);
  EXECUTE format('CREATE TRIGGER immutable_cash_candidate BEFORE UPDATE OR DELETE ON %I FOR EACH ROW EXECUTE FUNCTION reject_confirmed_order_mutation()',tab);
 END LOOP;
END $$;
CREATE OR REPLACE FUNCTION guard_cash_candidate_event() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE previous cash_candidate_events%ROWTYPE;
BEGIN
 INSERT INTO resource_scope_cursor(tenant_id,company_id) VALUES(NEW.tenant_id,NEW.company_id) ON CONFLICT DO NOTHING;
 PERFORM cursor FROM resource_scope_cursor WHERE tenant_id=NEW.tenant_id AND company_id=NEW.company_id FOR UPDATE;
 SELECT * INTO previous FROM cash_candidate_events WHERE tenant_id=NEW.tenant_id AND company_id=NEW.company_id AND register_id=NEW.register_id ORDER BY revision DESC LIMIT 1;
 IF FOUND THEN
   IF NEW.revision<>previous.revision+1 OR NEW.prev_sha256<>previous.event_sha256 THEN RAISE EXCEPTION 'Invalid cash candidate chain' USING ERRCODE='23514'; END IF;
 ELSE
   IF NEW.revision<>1 OR NEW.prev_sha256<>repeat('0',64) THEN RAISE EXCEPTION 'Invalid cash candidate initial event' USING ERRCODE='23514'; END IF;
 END IF;
 UPDATE resource_scope_cursor SET cursor=cursor WHERE tenant_id=NEW.tenant_id AND company_id=NEW.company_id;
 RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS guard_cash_candidate_event ON cash_candidate_events;
CREATE TRIGGER guard_cash_candidate_event BEFORE INSERT ON cash_candidate_events FOR EACH ROW EXECUTE FUNCTION guard_cash_candidate_event();
