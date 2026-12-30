CREATE TABLE IF NOT EXISTS customer_property_config (
 tenant_id uuid NOT NULL, company_id uuid NOT NULL,
 revision bigint NOT NULL CHECK(revision>0), data jsonb NOT NULL CHECK(jsonb_typeof(data)='object'),
 PRIMARY KEY(tenant_id,company_id),
 FOREIGN KEY(tenant_id,company_id) REFERENCES companies(tenant_id,id)
);
CREATE TABLE IF NOT EXISTS customer_property_commands (
 tenant_id uuid NOT NULL, company_id uuid NOT NULL, actor_id uuid NOT NULL REFERENCES server_users(id),
 operation_id uuid NOT NULL, request_hash char(64) NOT NULL, response jsonb NOT NULL,
 PRIMARY KEY(tenant_id,company_id,actor_id,operation_id),
 FOREIGN KEY(tenant_id,company_id) REFERENCES companies(tenant_id,id)
);
ALTER TABLE customer_property_config ENABLE ROW LEVEL SECURITY;
ALTER TABLE customer_property_commands ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS sortware_scope ON customer_property_config;
DROP POLICY IF EXISTS sortware_scope ON customer_property_commands;
CREATE POLICY sortware_scope ON customer_property_config FOR ALL USING (tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true)) WITH CHECK (tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true));
CREATE POLICY sortware_scope ON customer_property_commands FOR ALL USING (tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true)) WITH CHECK (tenant_id::text=current_setting('sortware.tenant_id',true) AND company_id::text=current_setting('sortware.company_id',true));
REVOKE ALL ON customer_property_config,customer_property_commands FROM PUBLIC;
