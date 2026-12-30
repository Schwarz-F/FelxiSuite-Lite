-- Synthetic issuance rehearsal only; never promote technical archives.
CREATE TABLE IF NOT EXISTS invoice_issuance_rehearsal_archives(
 tenant_id uuid NOT NULL, company_id uuid NOT NULL, id uuid NOT NULL,
 source_kind text NOT NULL CHECK(source_kind IN ('standalone','followup')),
 standalone_id uuid, followup_id uuid, followup_kind text DEFAULT 'Rechnung' CHECK(followup_kind='Rechnung'),
 operation_id uuid NOT NULL, actor_id uuid NOT NULL REFERENCES server_users(id),
 draft_revision bigint NOT NULL CHECK(draft_revision>=1),
 cursor bigint NOT NULL CHECK(cursor>=1),
 number text NOT NULL CHECK(number ~ '^TESTINV-[0-9]{4}(-[0-9]{2})?-[0-9]{2,12}$'),
 code text NOT NULL DEFAULT 'invoice' CHECK(code='invoice'),
 binding_revision bigint NOT NULL CHECK(binding_revision>=1),
 snapshot jsonb NOT NULL CHECK(jsonb_typeof(snapshot)='object'),
 snapshot_sha256 char(64) NOT NULL CHECK(snapshot_sha256 ~ '^[0-9a-f]{64}$'),
 request_sha256 char(64) NOT NULL CHECK(request_sha256 ~ '^[0-9a-f]{64}$'),
 evidence_sha256 char(64) NOT NULL CHECK(evidence_sha256 ~ '^[0-9a-f]{64}$'),
 template_sha256 char(64) NOT NULL CHECK(template_sha256 ~ '^[0-9a-f]{64}$'),
 output_sha256 char(64) NOT NULL CHECK(output_sha256 ~ '^[0-9a-f]{64}$'),
 pdf bytea NOT NULL CHECK(octet_length(pdf) BETWEEN 10 AND 4194304 AND substring(pdf from 1 for 5)=decode('255044462d','hex')),
 pdf_sha256 char(64) NOT NULL CHECK(pdf_sha256 ~ '^[0-9a-f]{64}$'),
 archived_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(tenant_id,company_id,id), UNIQUE(tenant_id,company_id,operation_id), UNIQUE(tenant_id,company_id,cursor),
 CHECK((source_kind='standalone' AND standalone_id IS NOT NULL AND standalone_id=id AND followup_id IS NULL)
    OR (source_kind='followup' AND followup_id IS NOT NULL AND followup_id=id AND standalone_id IS NULL AND followup_kind IS NOT NULL)),
 FOREIGN KEY(tenant_id,company_id,standalone_id) REFERENCES invoice_drafts(tenant_id,company_id,id),
 FOREIGN KEY(tenant_id,company_id,followup_id,followup_kind) REFERENCES followup_drafts(tenant_id,company_id,id,kind),
 FOREIGN KEY(tenant_id,company_id,id,operation_id,number) REFERENCES document_number_allocations(tenant_id,company_id,record_id,operation_id,number),
 FOREIGN KEY(tenant_id,company_id,code,binding_revision) REFERENCES document_type_design_versions(tenant_id,company_id,code,revision)
);
ALTER TABLE invoice_issuance_rehearsal_archives ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS sortware_scope ON invoice_issuance_rehearsal_archives;
CREATE POLICY sortware_scope ON invoice_issuance_rehearsal_archives FOR ALL
 USING(tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true))
 WITH CHECK(tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true));
REVOKE ALL ON invoice_issuance_rehearsal_archives FROM PUBLIC;
DROP TRIGGER IF EXISTS immutable_invoice_issuance_rehearsal ON invoice_issuance_rehearsal_archives;
CREATE TRIGGER immutable_invoice_issuance_rehearsal BEFORE UPDATE OR DELETE ON invoice_issuance_rehearsal_archives
 FOR EACH ROW EXECUTE FUNCTION reject_confirmed_order_mutation();
CREATE OR REPLACE FUNCTION guard_invoice_rehearsal_scope() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF current_database()<>'felxisuite_test' OR current_schema() !~ '^pilot_smoke_[0-9a-f]{32}$' THEN
   RAISE EXCEPTION 'Issuance rehearsal requires isolated synthetic database' USING ERRCODE='23514';
 END IF;
 IF NOT EXISTS (SELECT 1 FROM document_number_allocations WHERE tenant_id=NEW.tenant_id AND company_id=NEW.company_id
  AND record_id=NEW.id AND operation_id=NEW.operation_id AND number=NEW.number AND series='TEST_INVOICE_REHEARSAL' AND actor_id=NEW.actor_id) THEN
   RAISE EXCEPTION 'Issuance rehearsal allocation mismatch' USING ERRCODE='23514';
 END IF;
 RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS guard_invoice_rehearsal_insert ON invoice_issuance_rehearsal_archives;
CREATE TRIGGER guard_invoice_rehearsal_insert BEFORE INSERT ON invoice_issuance_rehearsal_archives
 FOR EACH ROW EXECUTE FUNCTION guard_invoice_rehearsal_scope();
