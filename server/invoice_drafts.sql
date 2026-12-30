-- Standalone invoice drafts; never in order, number or accounting tables.
CREATE TABLE IF NOT EXISTS invoice_drafts (
 tenant_id uuid NOT NULL, company_id uuid NOT NULL, id uuid NOT NULL,
 customer_id uuid NOT NULL, customer_kind text GENERATED ALWAYS AS ('customers'::text) STORED,
 revision bigint NOT NULL CHECK(revision>0), data jsonb NOT NULL CHECK(jsonb_typeof(data)='object'
   AND data->>'status' IS NOT DISTINCT FROM 'invoice_draft' AND data->>'kind' IS NOT DISTINCT FROM 'Rechnung'
   AND data->>'customer_id' IS NOT DISTINCT FROM customer_id::text
   AND data->'external_issuance' IS NOT DISTINCT FROM 'false'::jsonb AND data->'stock_effect' IS NOT DISTINCT FROM 'false'::jsonb
   AND NOT (data ?| ARRAY['number','archive_number','parent_id','parent_number','parent_revision'])),
 updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(tenant_id,company_id,id),
 FOREIGN KEY(tenant_id,company_id,customer_kind,customer_id) REFERENCES resource_records(tenant_id,company_id,kind,id)
);
CREATE TABLE IF NOT EXISTS invoice_draft_products (
 tenant_id uuid NOT NULL,company_id uuid NOT NULL,invoice_id uuid NOT NULL,
 line_no integer NOT NULL CHECK(line_no BETWEEN 1 AND 100), product_id uuid NOT NULL,
 product_kind text GENERATED ALWAYS AS ('products'::text) STORED,
 PRIMARY KEY(tenant_id,company_id,invoice_id,line_no),
 FOREIGN KEY(tenant_id,company_id,invoice_id) REFERENCES invoice_drafts(tenant_id,company_id,id),
 FOREIGN KEY(tenant_id,company_id,product_kind,product_id) REFERENCES resource_records(tenant_id,company_id,kind,id)
);
CREATE TABLE IF NOT EXISTS invoice_draft_events (
 tenant_id uuid NOT NULL,company_id uuid NOT NULL,cursor bigint NOT NULL CHECK(cursor>0),
 actor_id uuid NOT NULL REFERENCES server_users(id), record_id uuid NOT NULL,
 revision bigint NOT NULL CHECK(revision>0), action text NOT NULL CHECK(action IN ('create','update')),
 occurred_at timestamptz NOT NULL DEFAULT clock_timestamp(), PRIMARY KEY(tenant_id,company_id,cursor),
 FOREIGN KEY(tenant_id,company_id,record_id) REFERENCES invoice_drafts(tenant_id,company_id,id)
);
CREATE TABLE IF NOT EXISTS invoice_draft_commands (
 tenant_id uuid NOT NULL,company_id uuid NOT NULL,actor_id uuid NOT NULL REFERENCES server_users(id),
 command_key uuid NOT NULL, request_hash char(64) NOT NULL, response jsonb NOT NULL,
 status integer NOT NULL CHECK(status IN(200,201)), PRIMARY KEY(tenant_id,company_id,actor_id,command_key),
 FOREIGN KEY(tenant_id,company_id) REFERENCES companies(tenant_id,id)
);
DO $$ DECLARE tab text; BEGIN
 FOREACH tab IN ARRAY ARRAY['invoice_drafts','invoice_draft_products','invoice_draft_events','invoice_draft_commands'] LOOP
  EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY',tab);
  EXECUTE format('DROP POLICY IF EXISTS sortware_scope ON %I',tab);
  EXECUTE format('CREATE POLICY sortware_scope ON %I FOR ALL USING (tenant_id::text=current_setting(''sortware.tenant_id'',true) AND company_id::text=current_setting(''sortware.company_id'',true)) WITH CHECK (tenant_id::text=current_setting(''sortware.tenant_id'',true) AND company_id::text=current_setting(''sortware.company_id'',true))',tab);
 END LOOP;
END $$;
CREATE OR REPLACE FUNCTION guard_standalone_invoice_revision() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN
 IF TG_OP='DELETE' THEN RAISE EXCEPTION 'Cannot remove invoice draft' USING ERRCODE='23514'; END IF;
 IF TG_OP='INSERT' THEN
  IF NEW.revision<>1 THEN RAISE EXCEPTION 'Invalid initial invoice version' USING ERRCODE='23514'; END IF;
 ELSIF NEW.id<>OLD.id OR NEW.tenant_id<>OLD.tenant_id OR NEW.company_id<>OLD.company_id OR NEW.revision<>OLD.revision+1 OR NEW.data->>'issuer' IS DISTINCT FROM OLD.data->>'issuer' THEN
  RAISE EXCEPTION 'Invalid invoice draft revision' USING ERRCODE='23514';
 END IF;
 RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS guard_standalone_invoice ON invoice_drafts;
CREATE TRIGGER guard_standalone_invoice BEFORE INSERT OR UPDATE OR DELETE ON invoice_drafts FOR EACH ROW EXECUTE FUNCTION guard_standalone_invoice_revision();
DROP TRIGGER IF EXISTS immutable_invoice_draft_command ON invoice_draft_commands;
CREATE TRIGGER immutable_invoice_draft_command BEFORE UPDATE OR DELETE ON invoice_draft_commands FOR EACH ROW EXECUTE FUNCTION reject_confirmed_order_mutation();
