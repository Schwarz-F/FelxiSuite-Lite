CREATE TABLE IF NOT EXISTS document_design_versions(
 tenant_id uuid NOT NULL, company_id uuid NOT NULL, id uuid NOT NULL, revision bigint NOT NULL CHECK(revision>=1 AND revision<=1000),
 kind text NOT NULL CHECK(kind IN ('template','output')), name text NOT NULL, spec jsonb NOT NULL CHECK(jsonb_typeof(spec)='object'),
 sha256 char(64) NOT NULL, actor_id uuid NOT NULL REFERENCES server_users(id),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(tenant_id,company_id,id,revision),
 FOREIGN KEY(tenant_id,company_id) REFERENCES companies(tenant_id,id)
);
CREATE TABLE IF NOT EXISTS document_type_design_versions(
 tenant_id uuid NOT NULL,company_id uuid NOT NULL,code text NOT NULL CHECK(code IN ('confirmation','delivery','service','invoice','contract_service','contract_custom','travel_planning','creditor_invoice')),
 revision bigint NOT NULL CHECK(revision>=1 AND revision<=1000),
 template_id uuid NOT NULL,template_revision bigint NOT NULL,output_id uuid NOT NULL,output_revision bigint NOT NULL,
 prefix text NOT NULL,width integer NOT NULL CHECK(width BETWEEN 3 AND 8),period text NOT NULL CHECK(period IN ('year','month')),
 actor_id uuid NOT NULL REFERENCES server_users(id),created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(tenant_id,company_id,code,revision),
 FOREIGN KEY(tenant_id,company_id,template_id,template_revision) REFERENCES document_design_versions(tenant_id,company_id,id,revision),
 FOREIGN KEY(tenant_id,company_id,output_id,output_revision) REFERENCES document_design_versions(tenant_id,company_id,id,revision)
);
CREATE TABLE IF NOT EXISTS document_design_commands(
 tenant_id uuid NOT NULL,company_id uuid NOT NULL,operation_id uuid NOT NULL,actor_id uuid NOT NULL REFERENCES server_users(id),
 fingerprint char(64) NOT NULL,response jsonb NOT NULL CHECK(jsonb_typeof(response)='object'),
 PRIMARY KEY(tenant_id,company_id,operation_id), FOREIGN KEY(tenant_id,company_id) REFERENCES companies(tenant_id,id)
);
DO $$
DECLARE tab text;
BEGIN
 FOREACH tab IN ARRAY ARRAY['document_design_versions','document_type_design_versions','document_design_commands'] LOOP
  EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY',tab);
  EXECUTE format('DROP POLICY IF EXISTS sortware_scope ON %I',tab);
  EXECUTE format('CREATE POLICY sortware_scope ON %I FOR ALL USING (tenant_id::text=current_setting(''sortware.tenant_id'',true) AND company_id::text=current_setting(''sortware.company_id'',true)) WITH CHECK (tenant_id::text=current_setting(''sortware.tenant_id'',true) AND company_id::text=current_setting(''sortware.company_id'',true))',tab);
  EXECUTE format('DROP TRIGGER IF EXISTS immutable_document_design ON %I',tab);
  EXECUTE format('CREATE TRIGGER immutable_document_design BEFORE UPDATE OR DELETE ON %I FOR EACH ROW EXECUTE FUNCTION reject_confirmed_order_mutation()',tab);
 END LOOP;
END $$;

-- Additive conversion for previous installations; rows and histories remain intact.
ALTER TABLE document_type_design_versions DROP CONSTRAINT IF EXISTS document_type_design_versions_code_check;
ALTER TABLE document_type_design_versions ADD CONSTRAINT document_type_design_versions_code_check CHECK(code IN ('confirmation','delivery','service','invoice','contract_service','contract_custom','travel_planning','creditor_invoice'));
