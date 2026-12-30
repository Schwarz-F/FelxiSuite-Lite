-- Opt-in minimal central employee register; no payroll, login, home data.
CREATE TABLE IF NOT EXISTS personal_master (
 tenant_id uuid NOT NULL, company_id uuid NOT NULL, id uuid NOT NULL,
 persnr text NOT NULL CHECK(persnr='MA-S-'||id::text), revision bigint NOT NULL CHECK(revision>0),
 data jsonb NOT NULL CHECK(jsonb_typeof(data)='object'),
 PRIMARY KEY(tenant_id,company_id,id), UNIQUE(tenant_id,company_id,persnr),
 FOREIGN KEY(tenant_id,company_id) REFERENCES companies(tenant_id,id)
);
CREATE TABLE IF NOT EXISTS personal_master_commands (
 tenant_id uuid NOT NULL, company_id uuid NOT NULL, operation_id uuid NOT NULL,
 actor_id uuid NOT NULL REFERENCES server_users(id), employee_id uuid NOT NULL,
 fingerprint char(64) NOT NULL, response jsonb NOT NULL CHECK(jsonb_typeof(response)='object'),
 PRIMARY KEY(tenant_id,company_id,operation_id),
 FOREIGN KEY(tenant_id,company_id,employee_id) REFERENCES personal_master(tenant_id,company_id,id)
);
ALTER TABLE personal_master ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS sortware_scope ON personal_master;
CREATE POLICY sortware_scope ON personal_master FOR ALL USING (tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true)) WITH CHECK (tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true));
ALTER TABLE personal_master_commands ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS sortware_scope ON personal_master_commands;
CREATE POLICY sortware_scope ON personal_master_commands FOR ALL USING (tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true)) WITH CHECK (tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true));
REVOKE ALL ON personal_master,personal_master_commands FROM PUBLIC;
