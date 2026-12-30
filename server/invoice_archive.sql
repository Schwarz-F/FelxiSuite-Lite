-- Closed technical preparation. No normal runtime access or route.
CREATE TABLE IF NOT EXISTS invoice_archive_candidates(
 tenant_id uuid NOT NULL, company_id uuid NOT NULL, id uuid NOT NULL,
 operation_id uuid NOT NULL, actor_id uuid NOT NULL REFERENCES server_users(id),
 draft_revision bigint NOT NULL CHECK(draft_revision>=1), number text NOT NULL,
 code text NOT NULL DEFAULT 'invoice' CHECK(code='invoice'),
 binding_revision bigint NOT NULL CHECK(binding_revision>=1),
 template_sha256 char(64) NOT NULL CHECK(template_sha256 ~ '^[0-9a-f]{64}$'),
 output_sha256 char(64) NOT NULL CHECK(output_sha256 ~ '^[0-9a-f]{64}$'),
 snapshot jsonb NOT NULL CHECK(jsonb_typeof(snapshot)='object'),
 snapshot_sha256 char(64) NOT NULL CHECK(snapshot_sha256 ~ '^[0-9a-f]{64}$'),
 request_sha256 char(64) NOT NULL CHECK(request_sha256 ~ '^[0-9a-f]{64}$'),
 pdf bytea NOT NULL CHECK(octet_length(pdf) BETWEEN 10 AND 4194304 AND substring(pdf from 1 for 5)=decode('255044462d','hex')),
 pdf_sha256 char(64) NOT NULL CHECK(pdf_sha256 ~ '^[0-9a-f]{64}$'),
 archived_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(tenant_id,company_id,id), UNIQUE(tenant_id,company_id,operation_id),
 FOREIGN KEY(tenant_id,company_id,id) REFERENCES invoice_drafts(tenant_id,company_id,id),
 FOREIGN KEY(tenant_id,company_id,id,operation_id,number)
   REFERENCES document_number_allocations(tenant_id,company_id,record_id,operation_id,number),
 FOREIGN KEY(tenant_id,company_id,code,binding_revision)
   REFERENCES document_type_design_versions(tenant_id,company_id,code,revision)
);
ALTER TABLE invoice_archive_candidates ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS sortware_scope ON invoice_archive_candidates;
CREATE POLICY sortware_scope ON invoice_archive_candidates FOR ALL
 USING(tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true))
 WITH CHECK(tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true));
REVOKE ALL ON invoice_archive_candidates FROM PUBLIC;
DROP TRIGGER IF EXISTS immutable_invoice_archive_candidate ON invoice_archive_candidates;
CREATE TRIGGER immutable_invoice_archive_candidate BEFORE UPDATE OR DELETE ON invoice_archive_candidates
 FOR EACH ROW EXECUTE FUNCTION reject_confirmed_order_mutation();
-- Protect both the snapshot and catalog references against late/direct writers.
CREATE OR REPLACE FUNCTION guard_numbered_invoice_draft() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE t uuid; c uuid; i uuid;
BEGIN
 IF TG_TABLE_NAME='invoice_drafts' THEN
   IF TG_OP='DELETE' THEN RAISE EXCEPTION 'Cannot remove invoice draft' USING ERRCODE='23514'; END IF;
   t:=NEW.tenant_id; c:=NEW.company_id; i:=NEW.id;
 ELSE
   IF TG_OP='UPDATE' THEN RAISE EXCEPTION 'Cannot update invoice product reference' USING ERRCODE='23514'; END IF;
   IF TG_OP='DELETE' THEN t:=OLD.tenant_id; c:=OLD.company_id; i:=OLD.invoice_id;
   ELSE t:=NEW.tenant_id; c:=NEW.company_id; i:=NEW.invoice_id; END IF;
 END IF;
 INSERT INTO resource_scope_cursor(tenant_id,company_id) VALUES(t,c) ON CONFLICT DO NOTHING;
 PERFORM cursor FROM resource_scope_cursor WHERE tenant_id=t AND company_id=c FOR UPDATE;
 IF EXISTS(SELECT 1 FROM document_number_allocations WHERE tenant_id=t AND company_id=c AND record_id=i) THEN
   RAISE EXCEPTION 'Numbered invoice snapshot is immutable' USING ERRCODE='23514';
 END IF;
 IF TG_OP='DELETE' THEN RETURN OLD; END IF;
 RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS guard_numbered_invoice ON invoice_drafts;
CREATE TRIGGER guard_numbered_invoice BEFORE INSERT OR UPDATE OR DELETE ON invoice_drafts FOR EACH ROW EXECUTE FUNCTION guard_numbered_invoice_draft();
DROP TRIGGER IF EXISTS guard_numbered_invoice_product ON invoice_draft_products;
CREATE TRIGGER guard_numbered_invoice_product BEFORE INSERT OR UPDATE OR DELETE ON invoice_draft_products FOR EACH ROW EXECUTE FUNCTION guard_numbered_invoice_draft();

-- Separate source identity, same scoped invoice numbering series.
CREATE UNIQUE INDEX IF NOT EXISTS followup_draft_invoice_archive_kind_fk ON followup_drafts(tenant_id,company_id,id,kind);
CREATE TABLE IF NOT EXISTS followup_invoice_archive_candidates(
 tenant_id uuid NOT NULL, company_id uuid NOT NULL, id uuid NOT NULL,
 operation_id uuid NOT NULL, actor_id uuid NOT NULL REFERENCES server_users(id),
 draft_revision bigint NOT NULL CHECK(draft_revision>=1), number text NOT NULL,
 code text NOT NULL DEFAULT 'invoice' CHECK(code='invoice'),
 draft_kind text NOT NULL DEFAULT 'Rechnung' CHECK(draft_kind='Rechnung'),
 binding_revision bigint NOT NULL CHECK(binding_revision>=1),
 template_sha256 char(64) NOT NULL CHECK(template_sha256 ~ '^[0-9a-f]{64}$'),
 output_sha256 char(64) NOT NULL CHECK(output_sha256 ~ '^[0-9a-f]{64}$'),
 snapshot jsonb NOT NULL CHECK(jsonb_typeof(snapshot)='object'),
 snapshot_sha256 char(64) NOT NULL CHECK(snapshot_sha256 ~ '^[0-9a-f]{64}$'),
 request_sha256 char(64) NOT NULL CHECK(request_sha256 ~ '^[0-9a-f]{64}$'),
 pdf bytea NOT NULL CHECK(octet_length(pdf) BETWEEN 10 AND 4194304 AND substring(pdf from 1 for 5)=decode('255044462d','hex')),
 pdf_sha256 char(64) NOT NULL CHECK(pdf_sha256 ~ '^[0-9a-f]{64}$'),
 archived_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(tenant_id,company_id,id), UNIQUE(tenant_id,company_id,operation_id),
 FOREIGN KEY(tenant_id,company_id,id,draft_kind) REFERENCES followup_drafts(tenant_id,company_id,id,kind),
 FOREIGN KEY(tenant_id,company_id,id,operation_id,number)
   REFERENCES document_number_allocations(tenant_id,company_id,record_id,operation_id,number),
 FOREIGN KEY(tenant_id,company_id,code,binding_revision)
   REFERENCES document_type_design_versions(tenant_id,company_id,code,revision)
);
ALTER TABLE followup_invoice_archive_candidates ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS sortware_scope ON followup_invoice_archive_candidates;
CREATE POLICY sortware_scope ON followup_invoice_archive_candidates FOR ALL
 USING(tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true))
 WITH CHECK(tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true));
REVOKE ALL ON followup_invoice_archive_candidates FROM PUBLIC;
DROP TRIGGER IF EXISTS immutable_followup_invoice_archive_candidate ON followup_invoice_archive_candidates;
CREATE TRIGGER immutable_followup_invoice_archive_candidate BEFORE UPDATE OR DELETE ON followup_invoice_archive_candidates
 FOR EACH ROW EXECUTE FUNCTION reject_confirmed_order_mutation();
