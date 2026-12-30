-- Incoming invoice draft history. No outgoing identity, booking or liability.
CREATE TABLE IF NOT EXISTS creditor_invoice_draft_versions(
 tenant_id uuid NOT NULL, company_id uuid NOT NULL, id uuid NOT NULL,
 revision bigint NOT NULL CHECK(revision>=1), supplier_id uuid NOT NULL,
 supplier_kind text GENERATED ALWAYS AS ('suppliers'::text) STORED,
 actor_id uuid NOT NULL REFERENCES server_users(id),
 original_number text GENERATED ALWAYS AS (data->'details'->>'originalbelegnummer') STORED,
 data jsonb NOT NULL CHECK(jsonb_typeof(data)='object' AND data->>'status' IS NOT DISTINCT FROM 'creditor_invoice_draft'
  AND data->>'kind' IS NOT DISTINCT FROM 'Rechnung' AND data->>'beleg_richtung' IS NOT DISTINCT FROM 'eingang'
  AND jsonb_typeof(data->'supplier_source') IS NOT DISTINCT FROM 'object'
  AND jsonb_typeof(data->'supplier_source'->'source_revision') IS NOT DISTINCT FROM 'number'
  AND COALESCE(data->'supplier_source'->>'source_revision' ~ '^[1-9][0-9]{0,18}$',false)
  AND data->'supplier_source'->>'source_kind' IS NOT DISTINCT FROM 'suppliers'
  AND data->'supplier_source'->>'source_id' IS NOT DISTINCT FROM supplier_id::text
  AND jsonb_typeof(data->'details') IS NOT DISTINCT FROM 'object'
  AND jsonb_typeof(data->'details'->'originalbelegnummer') IS NOT DISTINCT FROM 'string'
  AND jsonb_typeof(data->'lines') IS NOT DISTINCT FROM 'array'
  AND data ? 'totals' AND COALESCE(jsonb_typeof(data->'totals') IN ('object','null'),false)
  AND COALESCE(length(data->>'recorded_by') BETWEEN 1 AND 160,false)
  AND data->'erfassung_fremdrechnung' IS NOT DISTINCT FROM 'true'::jsonb
  AND data->'external_issuance' IS NOT DISTINCT FROM 'false'::jsonb
  AND data->'stock_effect' IS NOT DISTINCT FROM 'false'::jsonb
  AND data->'financial_effect' IS NOT DISTINCT FROM 'false'::jsonb
  AND data->'liability_effect' IS NOT DISTINCT FROM 'false'::jsonb
  AND NOT (data ?| ARRAY['number','archive_number','parent_id','parent_number','customer_id','customer_snapshot','issuer','payment_status','paid_cents','paid_amount','payment_qr','pdf','buchungsart','bezahlter_betrag'])),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(tenant_id,company_id,id,revision), UNIQUE(tenant_id,company_id,id,revision,actor_id),
 FOREIGN KEY(tenant_id,company_id,supplier_kind,supplier_id) REFERENCES resource_records(tenant_id,company_id,kind,id),
 CHECK(original_number IS NOT NULL AND length(original_number)<=160)
);
-- Add typed virtual origins without rewriting or updating immutable draft rows.
ALTER TABLE creditor_invoice_draft_versions ALTER COLUMN supplier_id DROP NOT NULL;
ALTER TABLE creditor_invoice_draft_versions ADD COLUMN IF NOT EXISTS source_kind text
 GENERATED ALWAYS AS (data->'supplier_source'->>'source_kind') STORED;
ALTER TABLE creditor_invoice_draft_versions ADD COLUMN IF NOT EXISTS source_id uuid
 GENERATED ALWAYS AS ((data->'supplier_source'->>'source_id')::uuid) STORED;
ALTER TABLE creditor_invoice_draft_versions ADD COLUMN IF NOT EXISTS customer_kind text
 GENERATED ALWAYS AS ('customers'::text) STORED;
ALTER TABLE creditor_invoice_draft_versions ADD COLUMN IF NOT EXISTS customer_source_id uuid
 GENERATED ALWAYS AS (CASE WHEN data->'supplier_source'->>'source_kind'='customers'
  THEN (data->'supplier_source'->>'source_id')::uuid END) STORED;
ALTER TABLE creditor_invoice_draft_versions ADD COLUMN IF NOT EXISTS company_source_id uuid
 GENERATED ALWAYS AS (CASE WHEN data->'supplier_source'->>'source_kind'='company-profile'
  THEN (data->'supplier_source'->>'source_id')::uuid END) STORED;
ALTER TABLE creditor_invoice_draft_versions DROP CONSTRAINT IF EXISTS creditor_invoice_draft_versions_data_check;
ALTER TABLE creditor_invoice_draft_versions DROP CONSTRAINT IF EXISTS creditor_invoice_draft_versions_check;
ALTER TABLE creditor_invoice_draft_versions DROP CONSTRAINT IF EXISTS creditor_invoice_payload_v2;
ALTER TABLE creditor_invoice_draft_versions ADD CONSTRAINT creditor_invoice_payload_v2 CHECK(
 jsonb_typeof(data)='object' AND data->>'status' IS NOT DISTINCT FROM 'creditor_invoice_draft'
 AND data->>'kind' IS NOT DISTINCT FROM 'Rechnung' AND data->>'beleg_richtung' IS NOT DISTINCT FROM 'eingang'
 AND jsonb_typeof(data->'supplier_source') IS NOT DISTINCT FROM 'object'
 AND jsonb_typeof(data->'supplier_source'->'source_revision') IS NOT DISTINCT FROM 'number'
 AND COALESCE(data->'supplier_source'->>'source_revision' ~ '^[1-9][0-9]{0,18}$',false)
 AND COALESCE(source_kind IN ('suppliers','customers','company-profile'),false) AND source_id IS NOT NULL
 AND data->'supplier_source'->>'source_id' IS NOT DISTINCT FROM source_id::text
 AND supplier_id IS NOT DISTINCT FROM (CASE WHEN source_kind='suppliers' THEN source_id ELSE NULL END)
 AND (source_kind<>'company-profile' OR source_id=company_id)
 AND jsonb_typeof(data->'details') IS NOT DISTINCT FROM 'object'
 AND jsonb_typeof(data->'details'->'originalbelegnummer') IS NOT DISTINCT FROM 'string'
 AND jsonb_typeof(data->'lines') IS NOT DISTINCT FROM 'array'
 AND data ? 'totals' AND COALESCE(jsonb_typeof(data->'totals') IN ('object','null'),false)
 AND COALESCE(length(data->>'recorded_by') BETWEEN 1 AND 160,false)
 AND data->'erfassung_fremdrechnung' IS NOT DISTINCT FROM 'true'::jsonb
 AND data->'external_issuance' IS NOT DISTINCT FROM 'false'::jsonb
 AND data->'stock_effect' IS NOT DISTINCT FROM 'false'::jsonb
 AND data->'financial_effect' IS NOT DISTINCT FROM 'false'::jsonb
 AND data->'liability_effect' IS NOT DISTINCT FROM 'false'::jsonb
 AND NOT (data ?| ARRAY['number','archive_number','parent_id','parent_number','customer_id','customer_snapshot','issuer','payment_status','paid_cents','paid_amount','payment_qr','pdf','buchungsart','bezahlter_betrag'])
);
ALTER TABLE creditor_invoice_draft_versions DROP CONSTRAINT IF EXISTS creditor_invoice_customer_origin_fk;
ALTER TABLE creditor_invoice_draft_versions ADD CONSTRAINT creditor_invoice_customer_origin_fk FOREIGN KEY(tenant_id,company_id,customer_kind,customer_source_id)
 REFERENCES resource_records(tenant_id,company_id,kind,id);
ALTER TABLE creditor_invoice_draft_versions DROP CONSTRAINT IF EXISTS creditor_invoice_company_origin_fk;
ALTER TABLE creditor_invoice_draft_versions ADD CONSTRAINT creditor_invoice_company_origin_fk FOREIGN KEY(tenant_id,company_source_id)
 REFERENCES company_profiles(tenant_id,company_id);
CREATE INDEX IF NOT EXISTS creditor_invoice_typed_original_lookup ON creditor_invoice_draft_versions
 (tenant_id,company_id,source_kind,source_id,original_number,id,revision DESC);
CREATE INDEX IF NOT EXISTS creditor_invoice_original_lookup ON creditor_invoice_draft_versions
 (tenant_id,company_id,supplier_id,original_number,id,revision DESC);
CREATE TABLE IF NOT EXISTS creditor_invoice_draft_commands(
 tenant_id uuid NOT NULL,company_id uuid NOT NULL,operation_id uuid NOT NULL,
 actor_id uuid NOT NULL REFERENCES server_users(id),draft_id uuid NOT NULL,draft_revision bigint NOT NULL,
 request_sha256 char(64) NOT NULL CHECK(request_sha256 ~ '^[0-9a-f]{64}$'),
 PRIMARY KEY(tenant_id,company_id,operation_id),
 FOREIGN KEY(tenant_id,company_id,draft_id,draft_revision,actor_id) REFERENCES creditor_invoice_draft_versions(tenant_id,company_id,id,revision,actor_id)
);
DO $$ DECLARE tab text; BEGIN
 FOREACH tab IN ARRAY ARRAY['creditor_invoice_draft_versions','creditor_invoice_draft_commands'] LOOP
  EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY',tab);
  EXECUTE format('DROP POLICY IF EXISTS sortware_scope ON %I',tab);
  EXECUTE format('CREATE POLICY sortware_scope ON %I FOR ALL USING (tenant_id::text=current_setting(''sortware.tenant_id'',true) AND company_id::text=current_setting(''sortware.company_id'',true)) WITH CHECK (tenant_id::text=current_setting(''sortware.tenant_id'',true) AND company_id::text=current_setting(''sortware.company_id'',true))',tab);
  EXECUTE format('REVOKE ALL ON %I FROM PUBLIC',tab);
  EXECUTE format('DROP TRIGGER IF EXISTS immutable_creditor_invoice_draft ON %I',tab);
  EXECUTE format('CREATE TRIGGER immutable_creditor_invoice_draft BEFORE UPDATE OR DELETE ON %I FOR EACH ROW EXECUTE FUNCTION reject_confirmed_order_mutation()',tab);
 END LOOP;
END $$;
CREATE OR REPLACE FUNCTION guard_creditor_invoice_draft_revision() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE previous creditor_invoice_draft_versions%ROWTYPE; original text;
 origin_kind text; origin_id uuid; origin_rev bigint; source_revision bigint; source_data jsonb;
BEGIN
 INSERT INTO resource_scope_cursor(tenant_id,company_id) VALUES(NEW.tenant_id,NEW.company_id) ON CONFLICT DO NOTHING;
 PERFORM cursor FROM resource_scope_cursor WHERE tenant_id=NEW.tenant_id AND company_id=NEW.company_id FOR UPDATE;
 origin_kind:=NEW.data->'supplier_source'->>'source_kind';
 origin_id:=(NEW.data->'supplier_source'->>'source_id')::uuid;
 origin_rev:=(NEW.data->'supplier_source'->>'source_revision')::bigint;
 IF origin_kind='company-profile' AND origin_id=NEW.company_id THEN
  SELECT data,revision INTO source_data,source_revision FROM company_profiles WHERE tenant_id=NEW.tenant_id AND company_id=origin_id;
  IF source_data->'kann_als_lieferant' IS DISTINCT FROM 'true'::jsonb THEN
    RAISE EXCEPTION 'Creditor virtual company not enabled' USING ERRCODE='23514';
  END IF;
 ELSIF origin_kind IN ('suppliers','customers') THEN
  SELECT data,revision INTO source_data,source_revision FROM resource_records WHERE tenant_id=NEW.tenant_id AND company_id=NEW.company_id AND kind=origin_kind AND id=origin_id;
  IF (origin_kind='suppliers' AND lower(COALESCE(source_data->>'status','Aktiv'))<>'aktiv') OR
     (origin_kind='customers' AND (source_data->'kann_als_lieferant' IS DISTINCT FROM 'true'::jsonb OR source_data->'archiviert'='true'::jsonb)) THEN
    RAISE EXCEPTION 'Creditor supplier origin not active' USING ERRCODE='23514';
  END IF;
 ELSE RAISE EXCEPTION 'Invalid creditor supplier origin' USING ERRCODE='23514';
 END IF;
 IF source_data IS NULL OR source_revision IS DISTINCT FROM origin_rev THEN
  RAISE EXCEPTION 'Creditor supplier source revision changed' USING ERRCODE='23514';
 END IF;
 SELECT * INTO previous FROM creditor_invoice_draft_versions WHERE tenant_id=NEW.tenant_id AND company_id=NEW.company_id AND id=NEW.id ORDER BY revision DESC LIMIT 1;
 IF FOUND THEN
   IF NEW.revision<>previous.revision+1 OR NEW.data->>'recorded_by' IS DISTINCT FROM previous.data->>'recorded_by' THEN
      RAISE EXCEPTION 'Invalid creditor invoice revision or recorder' USING ERRCODE='23514';
   END IF;
 ELSE
   IF NEW.revision<>1 THEN RAISE EXCEPTION 'Invalid initial creditor invoice revision' USING ERRCODE='23514'; END IF;
 END IF;
 original:=NEW.data->'details'->>'originalbelegnummer';
 IF original<>'' AND EXISTS(
   SELECT 1 FROM creditor_invoice_draft_versions c WHERE c.tenant_id=NEW.tenant_id AND c.company_id=NEW.company_id AND c.source_kind=origin_kind AND c.source_id=origin_id
     AND c.original_number=original AND c.id<>NEW.id AND NOT EXISTS (
       SELECT 1 FROM creditor_invoice_draft_versions latest WHERE (latest.tenant_id,latest.company_id,latest.id)=(c.tenant_id,c.company_id,c.id) AND latest.revision>c.revision
     )
 ) THEN RAISE EXCEPTION 'Duplicate current original invoice reference' USING ERRCODE='23514'; END IF;
 UPDATE resource_scope_cursor SET cursor=cursor WHERE tenant_id=NEW.tenant_id AND company_id=NEW.company_id;
 RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS guard_creditor_invoice_draft ON creditor_invoice_draft_versions;
CREATE TRIGGER guard_creditor_invoice_draft BEFORE INSERT ON creditor_invoice_draft_versions FOR EACH ROW EXECUTE FUNCTION guard_creditor_invoice_draft_revision();

-- Original source evidence only: immutable, exact historical draft revision.
-- The PDF is never merged into an issued document and does not change totals.
CREATE TABLE IF NOT EXISTS creditor_invoice_original_proofs(
 tenant_id uuid NOT NULL,company_id uuid NOT NULL,draft_id uuid NOT NULL,
 draft_revision bigint NOT NULL CHECK(draft_revision>=1),id uuid NOT NULL,
 operation_id uuid NOT NULL, actor_id uuid NOT NULL REFERENCES server_users(id),
 request_sha256 char(64) NOT NULL CHECK(request_sha256 ~ '^[0-9a-f]{64}$'),
 filename text NOT NULL CHECK(length(filename) BETWEEN 1 AND 180 AND octet_length(filename)<=240 AND lower(right(filename,4))='.pdf'),
 sha256 text NOT NULL CHECK(sha256 ~ '^[0-9a-f]{64}$'),
 size integer NOT NULL CHECK(size BETWEEN 1 AND 4194304),
 content bytea NOT NULL CHECK(octet_length(content)=size AND encode(sha256(content),'hex')=sha256 AND substring(content FROM 1 FOR 5)=decode('255044462d','hex')),
 attached_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(tenant_id,company_id,id), UNIQUE(tenant_id,company_id,operation_id),
 UNIQUE(tenant_id,company_id,draft_id,draft_revision,sha256),
 FOREIGN KEY(tenant_id,company_id,draft_id,draft_revision) REFERENCES creditor_invoice_draft_versions(tenant_id,company_id,id,revision)
);
CREATE INDEX IF NOT EXISTS creditor_original_proof_draft ON creditor_invoice_original_proofs(tenant_id,company_id,draft_id,attached_at);
ALTER TABLE creditor_invoice_original_proofs ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS sortware_scope ON creditor_invoice_original_proofs;
CREATE POLICY sortware_scope ON creditor_invoice_original_proofs FOR ALL
 USING(tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true))
 WITH CHECK(tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true));
REVOKE ALL ON creditor_invoice_original_proofs FROM PUBLIC;
DROP TRIGGER IF EXISTS immutable_creditor_original_proof ON creditor_invoice_original_proofs;
CREATE TRIGGER immutable_creditor_original_proof BEFORE UPDATE OR DELETE ON creditor_invoice_original_proofs FOR EACH ROW EXECUTE FUNCTION reject_confirmed_order_mutation();
CREATE OR REPLACE FUNCTION guard_creditor_original_proof() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE latest bigint; files bigint; draft_bytes bigint; company_bytes bigint;
BEGIN
 INSERT INTO resource_scope_cursor(tenant_id,company_id) VALUES(NEW.tenant_id,NEW.company_id) ON CONFLICT DO NOTHING;
 PERFORM cursor FROM resource_scope_cursor WHERE tenant_id=NEW.tenant_id AND company_id=NEW.company_id FOR UPDATE;
 SELECT max(revision) INTO latest FROM creditor_invoice_draft_versions WHERE tenant_id=NEW.tenant_id AND company_id=NEW.company_id AND id=NEW.draft_id;
 IF NEW.draft_revision IS DISTINCT FROM latest THEN RAISE EXCEPTION 'Creditor original proof draft revision changed' USING ERRCODE='23514'; END IF;
 SELECT count(*),coalesce(sum(size),0) INTO files,draft_bytes FROM creditor_invoice_original_proofs WHERE tenant_id=NEW.tenant_id AND company_id=NEW.company_id AND draft_id=NEW.draft_id;
 SELECT coalesce(sum(size),0) INTO company_bytes FROM creditor_invoice_original_proofs WHERE tenant_id=NEW.tenant_id AND company_id=NEW.company_id;
 IF files>=20 OR draft_bytes+NEW.size>16777216 OR company_bytes+NEW.size>268435456 THEN RAISE EXCEPTION 'Creditor original proof quota exceeded' USING ERRCODE='23514'; END IF;
 RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS guard_creditor_original_proof_insert ON creditor_invoice_original_proofs;
CREATE TRIGGER guard_creditor_original_proof_insert BEFORE INSERT ON creditor_invoice_original_proofs FOR EACH ROW EXECUTE FUNCTION guard_creditor_original_proof();
