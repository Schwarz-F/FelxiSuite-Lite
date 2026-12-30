-- Travel draft snapshots only. No official number, PDF or booking.
CREATE TABLE IF NOT EXISTS travel_draft_versions(
 tenant_id uuid NOT NULL, company_id uuid NOT NULL, id uuid NOT NULL,
 revision bigint NOT NULL CHECK(revision>=1),
 customer_id uuid NOT NULL, customer_kind text GENERATED ALWAYS AS ('customers'::text) STORED,
 actor_id uuid NOT NULL REFERENCES server_users(id),
 data jsonb NOT NULL CHECK(jsonb_typeof(data)='object' AND data->>'status' IS NOT DISTINCT FROM 'travel_draft'
   AND data->>'kind' IS NOT DISTINCT FROM 'Reiseplanung' AND COALESCE(length(data->>'issuer') BETWEEN 1 AND 160,false)
   AND data->>'customer_id' IS NOT DISTINCT FROM customer_id::text
   AND data->'booking_effect' IS NOT DISTINCT FROM 'false'::jsonb
   AND data->'external_issuance' IS NOT DISTINCT FROM 'false'::jsonb AND data->'stock_effect' IS NOT DISTINCT FROM 'false'::jsonb
   AND data->'financial_effect' IS NOT DISTINCT FROM 'false'::jsonb
   AND NOT (data ?| ARRAY['number','archive_number','pdf','acceptance','dokument_spec','fassungen','abschluss','source_order','booking_id','booking_confirmation'])),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(tenant_id,company_id,id,revision), UNIQUE(tenant_id,company_id,id,revision,actor_id),
 FOREIGN KEY(tenant_id,company_id,customer_kind,customer_id) REFERENCES resource_records(tenant_id,company_id,kind,id)
);
CREATE TABLE IF NOT EXISTS travel_draft_commands(
 tenant_id uuid NOT NULL,company_id uuid NOT NULL,operation_id uuid NOT NULL,
 actor_id uuid NOT NULL REFERENCES server_users(id),draft_id uuid NOT NULL,draft_revision bigint NOT NULL,
 request_sha256 char(64) NOT NULL CHECK(request_sha256 ~ '^[0-9a-f]{64}$'),
 PRIMARY KEY(tenant_id,company_id,operation_id),
 FOREIGN KEY(tenant_id,company_id,draft_id,draft_revision,actor_id) REFERENCES travel_draft_versions(tenant_id,company_id,id,revision,actor_id)
);
DO $$ DECLARE tab text; BEGIN
 FOREACH tab IN ARRAY ARRAY['travel_draft_versions','travel_draft_commands'] LOOP
  EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY',tab);
  EXECUTE format('DROP POLICY IF EXISTS sortware_scope ON %I',tab);
  EXECUTE format('CREATE POLICY sortware_scope ON %I FOR ALL USING (tenant_id::text=current_setting(''sortware.tenant_id'',true) AND company_id::text=current_setting(''sortware.company_id'',true)) WITH CHECK (tenant_id::text=current_setting(''sortware.tenant_id'',true) AND company_id::text=current_setting(''sortware.company_id'',true))',tab);
  EXECUTE format('REVOKE ALL ON %I FROM PUBLIC',tab);
  EXECUTE format('DROP TRIGGER IF EXISTS immutable_travel_draft ON %I',tab);
  EXECUTE format('CREATE TRIGGER immutable_travel_draft BEFORE UPDATE OR DELETE ON %I FOR EACH ROW EXECUTE FUNCTION reject_confirmed_order_mutation()',tab);
 END LOOP;
END $$;
CREATE OR REPLACE FUNCTION guard_travel_draft_revision() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE previous travel_draft_versions%ROWTYPE;
BEGIN
 INSERT INTO resource_scope_cursor(tenant_id,company_id) VALUES(NEW.tenant_id,NEW.company_id) ON CONFLICT DO NOTHING;
 PERFORM cursor FROM resource_scope_cursor WHERE tenant_id=NEW.tenant_id AND company_id=NEW.company_id FOR UPDATE;
 SELECT * INTO previous FROM travel_draft_versions WHERE tenant_id=NEW.tenant_id AND company_id=NEW.company_id AND id=NEW.id ORDER BY revision DESC LIMIT 1;
 IF FOUND THEN
   IF NEW.revision<>previous.revision+1 OR NEW.data->>'issuer' IS DISTINCT FROM previous.data->>'issuer' THEN
       RAISE EXCEPTION 'Invalid travel draft revision or immutable provenance' USING ERRCODE='23514';
   END IF;
 ELSE
   IF NEW.revision<>1 THEN RAISE EXCEPTION 'Invalid initial travel draft revision' USING ERRCODE='23514'; END IF;
 END IF;
 UPDATE resource_scope_cursor SET cursor=cursor WHERE tenant_id=NEW.tenant_id AND company_id=NEW.company_id;
 RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS guard_travel_draft ON travel_draft_versions;
CREATE TRIGGER guard_travel_draft BEFORE INSERT ON travel_draft_versions FOR EACH ROW EXECUTE FUNCTION guard_travel_draft_revision();

-- Separate, unbound contract preparation from exactly one native planning
-- revision. Ordinary contract and planning DTOs remain unchanged.
CREATE TABLE IF NOT EXISTS travel_contract_draft_links(
 tenant_id uuid NOT NULL,company_id uuid NOT NULL,id uuid NOT NULL,
 revision bigint NOT NULL CHECK(revision=1),source_travel_id uuid NOT NULL,source_travel_revision bigint NOT NULL CHECK(source_travel_revision>=1),
 actor_id uuid NOT NULL REFERENCES server_users(id),operation_id uuid NOT NULL,
 request_sha256 char(64) NOT NULL CHECK(request_sha256 ~ '^[0-9a-f]{64}$'),
 data jsonb NOT NULL CHECK(jsonb_typeof(data)='object' AND data->>'status' IS NOT DISTINCT FROM 'travel_contract_draft'
  AND data->>'kind' IS NOT DISTINCT FROM 'Vertrag' AND data->>'typ' IS NOT DISTINCT FROM 'Reisevertrag'
  AND COALESCE(length(data->>'issuer') BETWEEN 1 AND 160,false)
  AND data->'source_travel'->>'id' IS NOT DISTINCT FROM source_travel_id::text
  AND data->'source_travel'->>'revision' IS NOT DISTINCT FROM source_travel_revision::text
  AND jsonb_typeof(data->'plan_snapshot') IS NOT DISTINCT FROM 'object'
  AND jsonb_typeof(data->'selected_scenario') IS NOT DISTINCT FROM 'object'
  AND COALESCE(data->>'plan_sha256' ~ '^[0-9a-f]{64}$',false)
  AND data->'booking_effect' IS NOT DISTINCT FROM 'false'::jsonb AND data->'binding_effect' IS NOT DISTINCT FROM 'false'::jsonb
  AND data->'external_issuance' IS NOT DISTINCT FROM 'false'::jsonb AND data->'stock_effect' IS NOT DISTINCT FROM 'false'::jsonb
  AND data->'financial_effect' IS NOT DISTINCT FROM 'false'::jsonb
  AND NOT(data ?| ARRAY['number','archive_number','pdf','acceptance','dokument_spec','fassungen','abschluss','source_order','booking_id','booking_confirmation'])),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(tenant_id,company_id,id), UNIQUE(tenant_id,company_id,operation_id),
 UNIQUE(tenant_id,company_id,source_travel_id,source_travel_revision),
 FOREIGN KEY(tenant_id,company_id,source_travel_id,source_travel_revision) REFERENCES travel_draft_versions(tenant_id,company_id,id,revision)
);
ALTER TABLE travel_contract_draft_links ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS sortware_scope ON travel_contract_draft_links;
CREATE POLICY sortware_scope ON travel_contract_draft_links FOR ALL USING(tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true))
 WITH CHECK(tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true));
REVOKE ALL ON travel_contract_draft_links FROM PUBLIC;
DROP TRIGGER IF EXISTS immutable_travel_contract_draft ON travel_contract_draft_links;
CREATE TRIGGER immutable_travel_contract_draft BEFORE UPDATE OR DELETE ON travel_contract_draft_links FOR EACH ROW EXECUTE FUNCTION reject_confirmed_order_mutation();
CREATE OR REPLACE FUNCTION guard_travel_contract_draft() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE source travel_draft_versions%ROWTYPE;
BEGIN
 INSERT INTO resource_scope_cursor(tenant_id,company_id) VALUES(NEW.tenant_id,NEW.company_id) ON CONFLICT DO NOTHING;
 PERFORM cursor FROM resource_scope_cursor WHERE tenant_id=NEW.tenant_id AND company_id=NEW.company_id FOR UPDATE;
 SELECT * INTO source FROM travel_draft_versions WHERE tenant_id=NEW.tenant_id AND company_id=NEW.company_id AND id=NEW.source_travel_id ORDER BY revision DESC LIMIT 1;
 IF NOT FOUND OR source.revision IS DISTINCT FROM NEW.source_travel_revision OR source.data IS DISTINCT FROM NEW.data->'plan_snapshot' OR source.data->>'customer_id' IS DISTINCT FROM NEW.data->>'customer_id' OR source.data->>'customer_revision' IS DISTINCT FROM NEW.data->>'customer_revision' OR source.data->>'company_profile_revision' IS DISTINCT FROM NEW.data->>'company_profile_revision' THEN RAISE EXCEPTION 'Travel planning snapshot changed or unavailable' USING ERRCODE='23514'; END IF;
 RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS guard_travel_contract_draft_insert ON travel_contract_draft_links;
CREATE TRIGGER guard_travel_contract_draft_insert BEFORE INSERT ON travel_contract_draft_links FOR EACH ROW EXECUTE FUNCTION guard_travel_contract_draft();

-- Separate unissued Rechnung drafts attached to one immutable linked contract.
-- No entry in the ordinary invoice/number/financial/archive tables.
CREATE UNIQUE INDEX IF NOT EXISTS travel_contract_link_revision_unique ON travel_contract_draft_links(tenant_id,company_id,id,revision);
CREATE TABLE IF NOT EXISTS travel_contract_invoice_draft_versions(
 tenant_id uuid NOT NULL,company_id uuid NOT NULL,id uuid NOT NULL,
 revision bigint NOT NULL CHECK(revision>=1),source_contract_id uuid NOT NULL,source_contract_revision bigint NOT NULL CHECK(source_contract_revision=1),
 customer_id uuid NOT NULL, customer_kind text GENERATED ALWAYS AS ('customers'::text) STORED,
 actor_id uuid NOT NULL REFERENCES server_users(id),
 data jsonb NOT NULL CHECK(jsonb_typeof(data)='object' AND data->>'status' IS NOT DISTINCT FROM 'travel_contract_invoice_draft'
  AND data->>'kind' IS NOT DISTINCT FROM 'Rechnung' AND data->>'beleg_richtung' IS NOT DISTINCT FROM 'ausgang'
  AND data->>'customer_id' IS NOT DISTINCT FROM customer_id::text
  AND data->'source_contract'->>'id' IS NOT DISTINCT FROM source_contract_id::text
  AND data->'source_contract'->>'revision' IS NOT DISTINCT FROM source_contract_revision::text
  AND jsonb_typeof(data->'source_contract_snapshot') IS NOT DISTINCT FROM 'object'
  AND COALESCE(data->>'source_contract_sha256' ~ '^[0-9a-f]{64}$',false)
  AND jsonb_typeof(data->'lines') IS NOT DISTINCT FROM 'array' AND jsonb_array_length(data->'lines') BETWEEN 1 AND 100
  AND jsonb_typeof(data->'totals') IS NOT DISTINCT FROM 'object' AND COALESCE(length(data->>'issuer') BETWEEN 1 AND 160,false)
  AND data->'booking_effect' IS NOT DISTINCT FROM 'false'::jsonb AND data->'binding_effect' IS NOT DISTINCT FROM 'false'::jsonb
  AND data->'external_issuance' IS NOT DISTINCT FROM 'false'::jsonb AND data->'stock_effect' IS NOT DISTINCT FROM 'false'::jsonb
  AND data->'financial_effect' IS NOT DISTINCT FROM 'false'::jsonb
  AND NOT(data ?| ARRAY['number','archive_number','pdf','acceptance','dokument_spec','fassungen','abschluss','parent_number','parent_id','parent_revision','payment_status','paid_cents','payment_qr','booking_id','booking_confirmation'])),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(tenant_id,company_id,id,revision), UNIQUE(tenant_id,company_id,id,revision,actor_id),
 FOREIGN KEY(tenant_id,company_id,source_contract_id,source_contract_revision) REFERENCES travel_contract_draft_links(tenant_id,company_id,id,revision),
 FOREIGN KEY(tenant_id,company_id,customer_kind,customer_id) REFERENCES resource_records(tenant_id,company_id,kind,id)
);
-- One initial draft per source until installment/partial-invoice semantics exist.
CREATE UNIQUE INDEX IF NOT EXISTS travel_contract_invoice_once ON travel_contract_invoice_draft_versions(tenant_id,company_id,source_contract_id) WHERE revision=1;
CREATE TABLE IF NOT EXISTS travel_contract_invoice_draft_commands(
 tenant_id uuid NOT NULL,company_id uuid NOT NULL,operation_id uuid NOT NULL,
 actor_id uuid NOT NULL REFERENCES server_users(id),draft_id uuid NOT NULL,draft_revision bigint NOT NULL,
 request_sha256 char(64) NOT NULL CHECK(request_sha256 ~ '^[0-9a-f]{64}$'),
 PRIMARY KEY(tenant_id,company_id,operation_id),
 FOREIGN KEY(tenant_id,company_id,draft_id,draft_revision,actor_id) REFERENCES travel_contract_invoice_draft_versions(tenant_id,company_id,id,revision,actor_id)
);
DO $$ DECLARE tab text; BEGIN
 FOREACH tab IN ARRAY ARRAY['travel_contract_invoice_draft_versions','travel_contract_invoice_draft_commands'] LOOP
  EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY',tab);
  EXECUTE format('DROP POLICY IF EXISTS sortware_scope ON %I',tab);
  EXECUTE format('CREATE POLICY sortware_scope ON %I FOR ALL USING (tenant_id::text=current_setting(''sortware.tenant_id'',true) AND company_id::text=current_setting(''sortware.company_id'',true)) WITH CHECK (tenant_id::text=current_setting(''sortware.tenant_id'',true) AND company_id::text=current_setting(''sortware.company_id'',true))',tab);
  EXECUTE format('REVOKE ALL ON %I FROM PUBLIC',tab);
  EXECUTE format('DROP TRIGGER IF EXISTS immutable_linked_invoice_draft ON %I',tab);
  EXECUTE format('CREATE TRIGGER immutable_linked_invoice_draft BEFORE UPDATE OR DELETE ON %I FOR EACH ROW EXECUTE FUNCTION reject_confirmed_order_mutation()',tab);
 END LOOP;
END $$;
CREATE OR REPLACE FUNCTION guard_travel_contract_invoice_draft() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE source travel_contract_draft_links%ROWTYPE; previous travel_contract_invoice_draft_versions%ROWTYPE; current_plan bigint;
BEGIN
 INSERT INTO resource_scope_cursor(tenant_id,company_id) VALUES(NEW.tenant_id,NEW.company_id) ON CONFLICT DO NOTHING;
 PERFORM cursor FROM resource_scope_cursor WHERE tenant_id=NEW.tenant_id AND company_id=NEW.company_id FOR UPDATE;
 SELECT * INTO source FROM travel_contract_draft_links WHERE tenant_id=NEW.tenant_id AND company_id=NEW.company_id AND id=NEW.source_contract_id AND revision=NEW.source_contract_revision;
 IF NOT FOUND OR source.data IS DISTINCT FROM NEW.data->'source_contract_snapshot' OR source.data->>'customer_id' IS DISTINCT FROM NEW.customer_id::text OR source.data->>'customer_revision' IS DISTINCT FROM NEW.data->>'customer_revision' OR source.data->>'company_profile_revision' IS DISTINCT FROM NEW.data->>'company_profile_revision' THEN RAISE EXCEPTION 'Linked contract invoice provenance invalid' USING ERRCODE='23514'; END IF;
 SELECT max(revision) INTO current_plan FROM travel_draft_versions WHERE tenant_id=NEW.tenant_id AND company_id=NEW.company_id AND id=source.source_travel_id;
 IF current_plan IS DISTINCT FROM source.source_travel_revision THEN RAISE EXCEPTION 'Linked contract invoice planning revision changed' USING ERRCODE='23514'; END IF;
 SELECT * INTO previous FROM travel_contract_invoice_draft_versions WHERE tenant_id=NEW.tenant_id AND company_id=NEW.company_id AND id=NEW.id ORDER BY revision DESC LIMIT 1;
 IF FOUND THEN
  IF NEW.revision<>previous.revision+1 OR NEW.source_contract_id IS DISTINCT FROM previous.source_contract_id OR NEW.source_contract_revision IS DISTINCT FROM previous.source_contract_revision OR NEW.customer_id IS DISTINCT FROM previous.customer_id OR NEW.data->>'issuer' IS DISTINCT FROM previous.data->>'issuer' THEN RAISE EXCEPTION 'Linked contract invoice revision or origin changed' USING ERRCODE='23514'; END IF;
 ELSE
  IF NEW.revision<>1 THEN RAISE EXCEPTION 'Invalid initial linked invoice revision' USING ERRCODE='23514'; END IF;
 END IF;
 RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS guard_travel_contract_invoice_draft_insert ON travel_contract_invoice_draft_versions;
CREATE TRIGGER guard_travel_contract_invoice_draft_insert BEFORE INSERT ON travel_contract_invoice_draft_versions FOR EACH ROW EXECUTE FUNCTION guard_travel_contract_invoice_draft();
