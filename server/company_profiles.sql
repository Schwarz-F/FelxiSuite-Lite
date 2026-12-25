-- Current company legal/profile masterdata, separate from the scope label.
-- No import, activation or runtime access to administrative full_* tables.
CREATE TABLE IF NOT EXISTS company_profiles (
 tenant_id uuid NOT NULL, company_id uuid NOT NULL,
 revision bigint NOT NULL CHECK(revision>0),
 data jsonb NOT NULL CHECK(jsonb_typeof(data)='object'),
 updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(tenant_id,company_id),
 FOREIGN KEY(tenant_id,company_id) REFERENCES companies(tenant_id,id)
);
CREATE TABLE IF NOT EXISTS company_profile_commands (
 tenant_id uuid NOT NULL,company_id uuid NOT NULL,actor_id uuid NOT NULL REFERENCES server_users(id),
 command_key text NOT NULL,request_hash text NOT NULL CHECK(request_hash ~ '^[0-9a-f]{64}$'),
 response jsonb NOT NULL CHECK(jsonb_typeof(response)='object'),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(tenant_id,company_id,actor_id,command_key),
 FOREIGN KEY(tenant_id,company_id) REFERENCES companies(tenant_id,id)
);
ALTER TABLE company_profiles ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS sortware_scope ON company_profiles;
CREATE POLICY sortware_scope ON company_profiles FOR ALL USING (tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true)) WITH CHECK (tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true));
ALTER TABLE company_profile_commands ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS sortware_scope ON company_profile_commands;
CREATE POLICY sortware_scope ON company_profile_commands FOR ALL USING (tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true)) WITH CHECK (tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true));
